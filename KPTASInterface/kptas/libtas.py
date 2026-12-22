"""libTAS 1.4.8 keyboard/mouse movies. No game memory or shim protocol."""

import configparser
import gzip
import io
import os
import re
import subprocess
import tarfile
import tempfile
import zlib
from collections import Counter
from dataclasses import replace
from datetime import datetime
from fractions import Fraction
from pathlib import Path

from .score import compile_score
from .score.ast import Mark, Note, Relaunch, Segment
from .score.keys import token_keys
from .supervisor import TelosError, merge_oneshots

# X11 keysyms, not Windows VKs. Preserve the distinction between Return and KP_Enter.
KEYS = {c: ord(c) for c in "abcdefghijklmnopqrstuvwxyz0123456789"}
KEYS.update(zip("space minus equals lbracket rbracket backslash semicolon apostrophe grave comma period slash".split(),
                map(ord, " -=[]\\;'`,./")))
KEYS.update({f"f{i}": 0xffbd + i for i in range(1, 13)})
KEYS.update({f"num{i}": 0xffb0 + i for i in range(10)})
KEYS.update({
    "backspace": 0xff08, "tab": 0xff09, "enter": 0xff0d, "pause": 0xff13,
    "scrolllock": 0xff14, "esc": 0xff1b, "home": 0xff50, "left": 0xff51,
    "up": 0xff52, "right": 0xff53, "down": 0xff54, "pgup": 0xff55, "pgdn": 0xff56,
    "end": 0xff57, "prtsc": 0xff61, "ins": 0xff63, "del": 0xffff,
    "numlock": 0xff7f, "numenter": 0xff8d, "nummul": 0xffaa, "numadd": 0xffab,
    "numsub": 0xffad, "numdec": 0xffae, "numdiv": 0xffaf, "lshift": 0xffe1,
    "rshift": 0xffe2, "lctrl": 0xffe3, "rctrl": 0xffe4, "capslock": 0xffe5,
    "lalt": 0xffe9, "ralt": 0xffea,
})
NAMES = {v: k for k, v in KEYS.items()}
BUTTONS = ("lmb", "mmb", "rmb")
MAX_FRAMES = 5_000_000
MAX_BYTES = 128 * 1024 * 1024
MAX_ARCHIVE = MAX_BYTES + 8 * 1024 * 1024


def frame(note, hz, base, wheel):
    keys = dict.fromkeys(k for chord in note.held for k in token_keys(chord))
    if note.mouse_abs and note.mouse_rel:
        raise TelosError(f"line {note.line}: choose absolute or relative movement on a frame")
    if len(keys) > 16:
        raise TelosError(f"line {note.line}: libTAS supports 16 simultaneous keys")
    keyboard = "|K" + ":".join(f"{KEYS[k]:x}" for k in keys) if keys else ""
    x, y = note.mouse_abs or note.mouse_rel or (0, 0)
    if any(not -2**31 <= n < 2**31 for n in (x, y, wheel)):
        raise TelosError(f"line {note.line}: mouse value outside signed 32-bit range")
    mode = "A" if note.mouse_abs else "R"
    mask = "".join(str(i) if b in note.buttons else "." for i, b in enumerate(BUTTONS, 1))
    rate = f"|T{hz}:1" if hz != base else ""
    return f"{keyboard}|M{x}:{y}:{mode}:{mask}..:{wheel}{rate}|\n".encode()


CLOCK_ARGS = {"initial_time_sec": "-t", "initial_time_nsec": "-T",
              "initial_monotonic_time_sec": "-e", "initial_monotonic_time_nsec": "-E"}


def clock_values(clock, overrides):
    epoch = datetime.fromisoformat(clock.get("initial_realtime", "2004-02-12T00:00:00Z"))
    uptime, ms = divmod(clock.get("uptime0_ms", 3600000), 1000)
    values = dict(zip(CLOCK_ARGS, (int(epoch.timestamp()), epoch.microsecond * 1000, uptime, ms * 1000000)))
    for key, default in values.items():
        text = str(overrides.get(key, default))
        if not re.fullmatch(r"[0-9]{1,19}", text) or int(text) >= (10**9 if key.endswith("nsec") else 2**63):
            raise TelosError(f"invalid libTAS clock value for {key}")
        values[key] = int(text)
    return values


def movie_settings(files):
    ini = configparser.ConfigParser(interpolation=None)
    ini.read_string(files["config.ini"].decode("utf-8-sig"))
    return ini


def movie_markers(files, count):
    # Convert safe score identifiers only. Never interpolate free-form ini text into a score.
    ini = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        ini.read_string(files.get("editor.ini", b"").decode("utf-8-sig"))
    except (ValueError, configparser.Error):
        return {}
    fields = ini["markers"] if "markers" in ini else {}
    marks, seen = {}, set()
    for key, value in fields.items():
        if not key.endswith("\\frame") or not re.fullmatch(r"[0-9]{1,9}", value) or int(value) > count:
            continue
        for label in fields.get(key[:-5] + "text", "").split(" / "):
            if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", label) and label not in seen:
                marks.setdefault(int(value), []).append("@mark " + label)
                seen.add(label)
    return marks


def export_movie(score, path, default_hz=60, *, clock=None):
    header = score.header
    if header["start"] not in (None, "boot") or header["save_ms"] is not None:
        raise TelosError("libTAS requires a boot score without save timing overrides")
    if header["tier"] == "hands-off":
        raise TelosError("libTAS controls virtual time and cannot provide hands-off playback")
    base = hz = header["hz"] or default_hz
    if not 1 <= base <= 1000:
        raise TelosError("libTAS export requires 1..1000 Hz")
    inputs = io.BytesIO()
    counts = Counter()
    marks = {}
    focused = True
    total = 0
    pending = None
    for item in score.items:
        if isinstance(item, (Mark, Segment)):
            marks.setdefault(total, []).append(item.name)
            if isinstance(item, Segment):
                hz = item.hz or base
                if item.scale != 100 or item.pace != "gate" or not 1 <= hz <= 1000:
                    raise TelosError(f"line {item.line}: unsupported segment clock or pace")
            continue
        if isinstance(item, Relaunch) and item.cond == "always":
            if not total or pending is not None:
                raise TelosError("a restart needs a previous frame and no pending impulses")
            # libTAS consumes one input row to request a fresh process.
            focused = True
            inputs.write(b"|FR" + (f"|T{hz}:1".encode() if hz != base else b"") + b"|\n")
            total += 1
            counts[hz] += 1
            if total > MAX_FRAMES or inputs.tell() > MAX_BYTES:
                raise TelosError("movie exceeds the frame or input size limit")
            continue
        if isinstance(item, Note):
            item = merge_oneshots(pending, item)
            pending = None
            if not item.count:
                pending = item
                continue
        if not isinstance(item, Note) or item.osev not in (None, "altf4", "focus", "blur"):
            raise TelosError(f"line {item.line}: movie needs explicit held frames, "
                             "resolve waits and process events before export")
        total += item.count
        counts[hz] += item.count
        row = frame(item, hz, base, 0)
        if total > MAX_FRAMES or inputs.tell() + item.count * len(row) + 12 > MAX_BYTES:
            raise TelosError("movie exceeds the frame or input size limit")
        first = bool(item.wheel or item.osev)
        if first:
            impulse = replace(item, held=(*item.held, "lalt+f4")) if item.osev=="altf4" else item
            first_row = frame(impulse,hz,base,item.wheel)
            if item.osev in ("focus","blur"):
                if focused == (item.osev == "focus"):
                    raise TelosError(f"line {item.line}: focus changes must alternate starting with !blur")
                focused = not focused
                first_row = b"|FF"+first_row
            inputs.write(first_row)
        inputs.write(row * (item.count - first))
    if pending is not None:
        raise TelosError("a zero-length note must be followed by a held frame")
    if not total:
        raise TelosError("empty movie")
    ns = int(sum(Fraction(n, rate) for rate, n in counts.items()) * 10**9)
    game = "swkotor2.exe" if header["game"] == "k2" else "swkotor.exe"
    times = clock_values(clock or {}, header)
    config = (f"[General]\ngame_name={game}\nframe_count={total}\nsavestate_frame_count={total}\n"
              f"framerate_num={base}\nframerate_den=1\nvariable_framerate={str(any(r != base for r in counts)).lower()}\n"
              f"length_sec={ns // 10**9}\nlength_nsec={ns % 10**9}\n"
              "mouse_support=true\nnb_controllers=0\n"
              + "".join(f"{key}={value}\n" for key, value in times.items()))
    editor = [f"[markers]\nsize={len(marks)}\n"]
    for i, (pos, names) in enumerate(marks.items(), 1):
        editor.append(f"{i}\\frame={pos}\n{i}\\text={' / '.join(names)}\n")
    files = {"inputs": inputs.getvalue(), "config.ini": config.encode(),
             "editor.ini": "".join(editor).encode(),
             "annotations.txt": f"Telos input projection {score.sha256}\n".encode()}
    write_movie(path, files)
    return total


def write_movie(path, files):
    with path.open("xb") as dest, gzip.GzipFile(filename="", mode="wb", fileobj=dest, mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w|") as movie:
            for name, data in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                movie.addfile(info, io.BytesIO(data))


def read_frame(line, base):
    if len(line) > 1024:
        raise ValueError("oversized frame")
    if not (line.startswith("|") and line.endswith("|")):
        raise ValueError("invalid frame delimiters")
    tokens = []
    hz = base
    seen = set()
    for field in line[1:-1].split("|") if len(line) > 1 else ():
        if not field or field[0] in seen:
            raise ValueError("empty or duplicate field")
        seen.add(field[0])
        if re.fullmatch(r"K[0-9a-fA-F]+(:[0-9a-fA-F]+){0,15}", field):
            for key in field[1:].split(":"):
                if int(key, 16) not in NAMES:
                    raise ValueError(f"unsupported keysym {key}")
                tokens.append(NAMES[int(key, 16)])
        elif m := re.fullmatch(r"M(-?\d+):(-?\d+):([AR]):([1.][2.][3.]\.\.)(?::(-?\d+))?", field):
            x, y, mode, mask, wheel = m.groups()
            if mode == "A" or int(x) or int(y):
                tokens.append(("m@" if mode == "A" else "md") + x + "," + y)
            tokens.extend(b for b, c in zip(BUTTONS, mask) if c != ".")
            if int(wheel or 0):
                tokens.append(f"wh{int(wheel):+d}")
        elif field == "FF":
            tokens.append("!toggle")
        elif re.fullmatch(r"T[1-9]\d{0,3}:1", field) and int(field[1:-2]) <= 1000:
            hz = int(field[1:-2])
        else:
            raise ValueError(f"unsupported field {field[:40]}")
    return hz, " ".join(tokens) or "."


def movie_data(path):
    # Never extract a supplied archive to disk or evaluate movie metadata.
    try:
        with gzip.open(path) as src:
            raw = src.read(MAX_ARCHIVE + 1)
        if len(raw) > MAX_ARCHIVE:
            raise ValueError("archive too large")
        files = {}
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as movie:
            for i, entry in enumerate(movie):
                if i >= 32 or not entry.isfile() or entry.name in files or entry.size < 0:
                    raise ValueError("invalid movie member")
                if entry.name not in ("config.ini", "inputs", "annotations.txt", "editor.ini"):
                    raise ValueError("unexpected member in movie")
                if entry.issparse() or entry.size > MAX_BYTES:
                    raise ValueError("invalid movie member size")
                files[entry.name] = movie.extractfile(entry).read()
        cfg = movie_settings(files)["General"]
        base = int(cfg["framerate_num"])
        if not 1 <= base <= 1000 or int(cfg["framerate_den"]) != 1:
            raise ValueError("expected integer frame rate in 1..1000")
        count = int(cfg["frame_count"])
        data = files["inputs"]
        if not 1 <= count <= MAX_FRAMES or data.count(b"\n") + int(not data.endswith(b"\n")) != count:
            raise ValueError("empty movie or frame count mismatch")
        return files, base, count
    except (ValueError, KeyError, configparser.Error, tarfile.TarError, zlib.error, EOFError) as exc:
        raise TelosError(f"invalid or unsupported libTAS movie: {exc}") from exc


def import_movie(path, dest, game):
    files, base, expected = movie_data(path)
    try:
        cfg = movie_settings(files)["General"]
        times = clock_values({}, {k: cfg.get(k, "0") for k in CLOCK_ARGS})
        origin = " ".join(f"{key}={value}" for key, value in times.items())
        lines = [f"#!score v1 game={game} hz={base} start=boot {origin}"]
        marks = movie_markers(files, expected)
        focused = True
        last, count, rate, n = None, 0, base, 0
        for n, line in enumerate(io.StringIO(files["inputs"].decode("ascii")), 1):
            if n > MAX_FRAMES:
                raise ValueError("too many frames")
            raw = line.rstrip("\r\n")
            restart = raw.startswith("|FR|")
            hz, note = read_frame(raw[3:] if restart else raw, base)
            if restart:
                focused = True
            if "!toggle" in note:
                focused = not focused
                note = note.replace("!toggle","!focus" if focused else "!blur")
            if restart and note != ".":
                raise ValueError("cannot combine a restart and held inputs")
            if not restart and n - 1 not in marks and hz == rate and note == last and not re.search(r"wh[+-]", note):
                count += 1
                continue
            if count:
                lines.append(f"{count} {last}")
            lines.extend(marks.get(n - 1, ()))
            if hz != rate:
                lines.append(f"@segment frame_{n} hz={hz}")
            if restart:
                lines.append("@relaunch if=always")
                rate, last, count = hz, None, 0
            else:
                rate, last, count = hz, note, 1
        if n != expected:
            raise ValueError("empty movie or frame count mismatch")
        if count:
            lines.append(f"{count} {last}")
        lines.extend(marks.get(expected, ()))
        text = "\n".join(lines) + "\n"
        compile_score(text)
    except (ValueError, KeyError, configparser.Error, tarfile.TarError, zlib.error, EOFError) as exc:
        raise TelosError(f"invalid or unsupported libTAS movie: {exc}") from exc
    with dest.open("x", encoding="utf-8") as f:
        f.write(text)
    return n


def correct_movie(path, dest, at, length, inputs):
    """Replace held inputs without changing the movie clock or unrelated file members."""
    files, base, count = movie_data(path)
    if at < 1 or length < 1 or at + length > count:
        raise TelosError(f"correction must fit in frames 1..{count - 1}")
    if any(c in inputs for c in ("\r", "\n", '"', "#")):
        raise TelosError("supply a single held input set, or . to release everything")
    score = compile_score(f"#!score v1\n1 {inputs}\n")
    if len(score.items) != 1 or not isinstance(score.items[0], Note) or score.items[0].osev:
        raise TelosError("expected one keyboard and mouse input set")
    note = score.items[0]
    rows = io.BytesIO()
    for i, old in enumerate(io.BytesIO(files["inputs"])):
        if at <= i < at + length:
            try:
                hz, _ = read_frame(old.decode("ascii").rstrip("\r\n"), base)
            except ValueError as exc:
                raise TelosError(f"cannot replace frame {i}: {exc}") from exc
            old = (b"|FF" if b"|FF|" in old else b"")+frame(note, hz, base, note.wheel if i == at else 0)
        if rows.tell() + len(old) > MAX_BYTES:
            raise TelosError("corrected movie exceeds the size limit")
        rows.write(old)
    files["inputs"] = rows.getvalue()
    write_movie(dest, files)
    return count


def move_key(path, dest, key, at, to, length):
    """Shift one key's range in the native input stream without rebuilding pointer or clock fields."""
    files, base, count = movie_data(path)
    if (key not in KEYS and key not in BUTTONS) or at == to or length < 1 or min(at, to) < 1 or max(at, to) + length > count:
        raise TelosError(f"choose a key or mouse button and two different ranges within frames 1..{count - 1}")
    rows = io.BytesIO()
    for i, row in enumerate(io.BytesIO(files["inputs"])):
        remove, add = at <= i < at + length, to <= i < to + length
        if remove or add:
            try:
                text = row.decode("ascii").rstrip("\r\n")
                read_frame(text, base)
            except ValueError as exc:
                raise TelosError(f"cannot edit frame {i}: {exc}") from exc
            fields = text.split("|")[1:-1]
            if key in BUTTONS:
                m = next((j for j, f in enumerate(fields) if f.startswith("M")), None)
                if m is None:
                    fields.append("M0:0:R:.....:0")
                    m = len(fields)-1
                parts = fields[m].split(":")
                mask = list(parts[3])
                button = BUTTONS.index(key)
                if remove != (mask[button] != "."):
                    raise TelosError(f"{key} is missing at source or already down at destination frame {i}")
                mask[button] = str(button+1) if add else "."
                parts[3] = "".join(mask)
                fields[m] = ":".join(parts)
                rows.write(("|"+"|".join(fields)+"|\n").encode())
                continue
            index = next((j for j, f in enumerate(fields) if f.startswith("K")), None)
            keys = [] if index is None else fields.pop(index)[1:].split(":")
            present = next((v for v in keys if int(v, 16) == KEYS[key]), None)
            if remove != bool(present):
                raise TelosError(f"{key} is missing in the source or already held at destination frame {i}")
            if remove:
                keys.remove(present)
            if add:
                keys.append(f"{KEYS[key]:x}")
            if len(keys) > 16:
                raise TelosError(f"too many keys at frame {i}")
            if keys:
                fields.insert(index or 0, "K" + ":".join(keys))
            row = ("|" + "".join(f + "|" for f in fields) + "\n").encode()
        rows.write(row)
    if rows.tell() > MAX_BYTES:
        raise TelosError("corrected movie exceeds the size limit")
    files["inputs"] = rows.getvalue()
    write_movie(dest, files)
    return count


def rewind_script(at, target, slot, receipt):
    """One load per playback. The frontend Lua state survives game restoration."""
    if not 1 <= target < at <= MAX_FRAMES or not 1 <= slot <= 10:
        raise TelosError(f"expected 1 <= TO < AT <= {MAX_FRAMES} and a slot from 1 to 10")
    # Quote the private path as Lua bytes, including non-ASCII or quotes in TMPDIR.
    encoded = "".join(f"\\{b:03}" for b in os.fsencode(receipt))
    return f"""local phase = 'before'
local before,version,loads = 0,nil,nil
callback.onFrame(function()
    local n = movie.currentFrame()
    if phase == 'saved' and runtime.stateReceipt then
        local id,frame,count = runtime.stateReceipt({slot})
        if id <= before or frame ~= {target} or
           (version and (id ~= version or count ~= loads)) then
            phase = 'failed'
            return
        end
        version,loads = id,count
    end
    if phase == 'before' and n == {target} and movie.frameCount() > {at} then
        phase = 'saved'
        if runtime.stateReceipt then before = runtime.stateReceipt({slot}) end
        runtime.saveState({slot})
    elseif phase == 'saved' and n == {at} then
        phase = 'loading'
        runtime.loadState({slot})
    elseif phase == 'loading' and n < {at} then
        if runtime.stateReceipt then
            local id,frame,count = runtime.stateReceipt({slot})
            if id ~= version or frame ~= {target} or count ~= loads+1 then
                phase = 'failed'
                return
            end
        end
        if n == {target} or n == {target + 1} then
            phase = 'done'
            local result = assert(io.open("{encoded}", "w"))
            result:write(tostring(n))
            result:close()
        end
    end
end)
"""


def launch(binary, game, mode, movie, rewind=None, non_interactive=False):
    ui = "--non-interactive" if non_interactive else "--input-editor"
    argv = [binary, ui, mode, str(movie)]
    if not rewind:
        return subprocess.run([*argv, str(game)], cwd=game.parent).returncode

    with tempfile.TemporaryDirectory(prefix="telos-") as directory:
        receipt = Path(directory) / "frame"
        script = Path(directory) / "rewind.lua"
        if "," in str(script):
            raise TelosError("choose a TMPDIR without commas for libTAS Lua scripts")
        script.write_text(rewind_script(*rewind, receipt), encoding="ascii")
        result = subprocess.run([*argv, "--lua", str(script), str(game)], cwd=game.parent)
        if not result.returncode:
            if not receipt.is_file():
                raise TelosError("rewind unconfirmed. Play through AT and resume after the load, "
                                 "then check the slot and movie length")
            print(f"libTAS returned to frame {receipt.read_text()} after load (frame counter only)")
        return result.returncode


def command(ctx, args):
    if args.action == "machine":
        from .machine import command as machine_command
        return machine_command(ctx,args)
    if args.action in ("run", "compare", "review"):
        from .libtas_session import session_command
        return session_command(ctx, args)
    if args.action in ("move", "correct", "import") and args.source.is_dir():
        from .libtas_session import selected_session, source_movie
        args.source = source_movie(selected_session(args.source))
    if args.action == "move":
        n = move_key(args.source, args.out, args.key, args.at, args.to, args.count)
    elif args.action == "correct":
        n = correct_movie(args.source, args.out, args.at, args.count, args.inputs)
    elif args.action == "export":
        score = ctx.compile(args.source)
        clock = ctx.cfg(score.header)["clock"]
        n = export_movie(score, args.out, clock["hz"], clock=clock)
    elif args.action == "import":
        n = import_movie(args.source, args.out, args.game)
    else:
        movie = args.movie.resolve()
        # libTAS hands quoted movie paths to external gzip and tar commands.
        if any(c in str(movie) for c in ('$', '`', '\n', '\r')):
            raise TelosError("choose a plain movie path without shell expansions")
        game = args.exe.resolve(strict=True)
        if not game.is_file() or (args.action == "play" and not movie.is_file()):
            raise TelosError("expected an executable file and an existing playback movie")
        if args.action == "record" and movie.exists():
            raise TelosError("choose a new recording path")
        mode = "--read" if args.action == "play" else "--write"
        binary = args.libtas
        if os.path.dirname(binary):
            binary = os.path.abspath(binary)
        status = launch(binary, game, mode, movie, getattr(args, "rewind", None),
                        getattr(args, "non_interactive", False))
        if args.action == "record" and not status and not movie.is_file():
            raise TelosError("no movie saved. Use Movie > Save Movie during recording")
        return status
    print(f"{args.out}: {n} frames (input conversion only)")
    return 0
