"""libTAS 1.4.8 keyboard/mouse movies. No game memory or shim protocol."""

import configparser
import gzip
import io
import os
import re
import subprocess
import tarfile
import zlib
from collections import Counter
from fractions import Fraction

from .score import compile_score
from .score.ast import Mark, Note, Segment
from .score.keys import token_keys
from .supervisor import TelosError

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


def export_movie(score, path, default_hz=60):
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
    total = 0
    for item in score.items:
        if isinstance(item, (Mark, Segment)):
            marks.setdefault(total, []).append(item.name)
            if isinstance(item, Segment):
                hz = item.hz or base
                if item.scale != 100 or item.pace != "gate" or not 1 <= hz <= 1000:
                    raise TelosError(f"line {item.line}: unsupported segment clock or pace")
            continue
        if not isinstance(item, Note) or item.osev or not item.count:
            raise TelosError(f"line {item.line}: movie needs explicit held frames, "
                             "resolve waits and process events before export")
        total += item.count
        counts[hz] += item.count
        row = frame(item, hz, base, 0)
        if total > MAX_FRAMES or inputs.tell() + item.count * len(row) + 12 > MAX_BYTES:
            raise TelosError("movie exceeds the frame or input size limit")
        if item.wheel:
            inputs.write(frame(item, hz, base, item.wheel))
        inputs.write(row * (item.count - bool(item.wheel)))
    if not total:
        raise TelosError("empty movie")
    ns = int(sum(Fraction(n, rate) for rate, n in counts.items()) * 10**9)
    game = "swkotor2.exe" if header["game"] == "k2" else "swkotor.exe"
    config = (f"[General]\ngame_name={game}\nframe_count={total}\nsavestate_frame_count={total}\n"
              f"framerate_num={base}\nframerate_den=1\nvariable_framerate={str(any(r != base for r in counts)).lower()}\n"
              f"length_sec={ns // 10**9}\nlength_nsec={ns % 10**9}\n"
              "mouse_support=true\nnb_controllers=0\ninitial_time_sec=1\ninitial_monotonic_time_sec=3600\n")
    editor = [f"[markers]\nsize={len(marks)}\n"]
    for i, (pos, names) in enumerate(marks.items(), 1):
        editor.append(f"{i}\\frame={pos}\n{i}\\text={' / '.join(names)}\n")
    files = {"inputs": inputs.getvalue(), "config.ini": config.encode(),
             "editor.ini": "".join(editor).encode(),
             "annotations.txt": f"Telos input projection {score.sha256}\n".encode()}
    with path.open("xb") as dest, gzip.GzipFile(filename="", mode="wb", fileobj=dest, mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w|") as movie:
            for name, data in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                movie.addfile(info, io.BytesIO(data))
    return total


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
        elif re.fullmatch(r"T[1-9]\d{0,3}:1", field) and int(field[1:-2]) <= 1000:
            hz = int(field[1:-2])
        else:
            raise ValueError(f"unsupported field {field[:40]}")
    return hz, " ".join(tokens) or "."


def import_movie(path, dest, game):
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
                if entry.name in ("config.ini", "inputs"):
                    files[entry.name] = movie.extractfile(entry).read().decode("utf-8")
        ini = configparser.ConfigParser(interpolation=None)
        ini.read_string(files["config.ini"])
        cfg = ini["General"]
        base = int(cfg["framerate_num"])
        if not 1 <= base <= 1000 or int(cfg["framerate_den"]) != 1:
            raise ValueError("expected integer frame rate in 1..1000")
        lines = [f"#!score v1 game={game} hz={base} start=boot"]
        last, count, rate, n = None, 0, base, 0
        for n, line in enumerate(io.StringIO(files["inputs"]), 1):
            if n > MAX_FRAMES:
                raise ValueError("too many frames")
            hz, note = read_frame(line.rstrip("\r\n"), base)
            if hz == rate and note == last and not re.search(r"wh[+-]", note):
                count += 1
                continue
            if count:
                lines.append(f"{count} {last}")
            if hz != rate:
                lines.append(f"@segment frame_{n} hz={hz}")
            rate, last, count = hz, note, 1
        if not n or n != int(cfg["frame_count"]):
            raise ValueError("empty movie or frame count mismatch")
        lines.append(f"{count} {last}")
        text = "\n".join(lines) + "\n"
        compile_score(text)
    except (ValueError, KeyError, configparser.Error, tarfile.TarError, zlib.error, EOFError) as exc:
        raise TelosError(f"invalid or unsupported libTAS movie: {exc}") from exc
    with dest.open("x", encoding="utf-8") as f:
        f.write(text)
    return n


def command(ctx, args):
    if args.action == "export":
        score = ctx.compile(args.source)
        n = export_movie(score, args.out, ctx.cfg(score.header)["clock"]["hz"])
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
        result = subprocess.run([binary, "--input-editor", mode, str(movie), str(game)], cwd=game.parent)
        if args.action == "record" and not result.returncode and not movie.is_file():
            raise TelosError("no movie saved. Use Movie > Save Movie during recording")
        return result.returncode
    print(f"{args.out}: {n} frames (input conversion only)")
    return 0
