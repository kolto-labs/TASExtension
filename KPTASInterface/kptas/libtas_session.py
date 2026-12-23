"""Private Wine sessions. A libTAS frame is a presentation boundary, never a HOLO TICK."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import tempfile
from itertools import zip_longest
from pathlib import Path

from .libtas import (CLOCK_ARGS, KEYS, clock_values, export_movie, movie_data, movie_settings,
                     move_key, read_frame, rewind_script)
from .supervisor import TelosError

FORMAT = "telos-libtas/1"


def digest(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def tree_digest(folder):
    """Include paths and link targets, without traversing Wine drive mappings."""
    h = hashlib.sha256()
    for root, dirs, files in os.walk(folder, onerror=_raise):
        dirs.sort()
        for name in sorted(dirs + files):
            p = Path(root) / name
            if p.is_symlink():
                link = Path(os.readlink(p))
                value = ("internal:" + str(link.relative_to(folder)) if link.is_relative_to(folder)
                         else "link:" + str(link))
            elif p.is_file():
                value = digest(p)
            elif p.is_dir():
                value = "directory"
            else:
                raise TelosError(f"unsupported filesystem entry in template: {p}")
            h.update(os.fsencode(p.relative_to(folder)) + b"\0" + os.fsencode(value) + b"\0")
    return h.hexdigest()


def _raise(error):
    raise error


def tool(name):
    found = shutil.which(os.path.expanduser(name))
    if not found:
        raise TelosError(f"cannot find {name} on PATH")
    return Path(found).absolute()


def tool_in_path(name, env):
    found = shutil.which(name, path=env["PATH"])
    if not found:
        raise TelosError(f"missing {name} alongside Wine")
    return Path(found)


def game_path(ctx, cfg, exe=None):
    if exe is not None:
        path = Path(exe).expanduser()
        # Resolve only after checking the final component; resolve() otherwise
        # hides a symlink from the session's executable admission check.
        if path.is_symlink():
            raise TelosError("expected the Windows game executable, not a symlink")
        return path.resolve(strict=True)
    game = cfg["game"]
    if not game["dir"]:
        raise TelosError("set game.dir in telos.toml or pass --exe")
    folder = (ctx.base / Path(game["dir"]).expanduser()).resolve(strict=True)
    name = game["exe"]
    if cfg["run"]["game"] == "k2" and name.lower() == "swkotor.exe":
        name = "swkotor2.exe"
    matches = [p for p in folder.iterdir() if p.name.lower() == name.lower() and p.is_file()]
    if len(matches) != 1:
        raise TelosError(f"expected one {name} in {folder}")
    return matches[0]


def check_path(path):
    # libTAS uses external tools to unpack movies and create encodes.
    if any(c in str(path) for c in ('$', '`', '\n', '\r', ',')):
        raise TelosError(f"use a plain path without shell expansions or commas: {path}")


def runtime_env(ctx, cfg, wine, work=None):
    env = os.environ.copy()
    if wine.name != "wine":
        raise TelosError("libTAS looks up wine by name. Configure game.wine with a path ending in /wine")
    env["PATH"] = str(wine.parent) + os.pathsep + env.get("PATH", "")
    env.update(TZ="UTC0", LC_ALL="C", LIBGL_ALWAYS_SOFTWARE="1", __GLX_VENDOR_LIBRARY_NAME="mesa",
               LP_NUM_THREADS="1", WINEDLLOVERRIDES="dinput8=b;mscoree,mshtml=")
    if cfg["game"]["display"] != "auto":
        env["DISPLAY"] = cfg["game"]["display"]
    for key in ("KPTAS_RESTART_FD","KPTAS_JOIN_WORKERS","KPTAS_MOVIE_TRACE","KPTAS_PORT", "KPTAS_SESSION", "KPTAS_CLOCK", "KPTAS_EPOCH_LOG","LD_PRELOAD","LD_AUDIT"):
        env.pop(key, None)
    prefix = cfg["game"]["wineprefix"]
    if prefix:
        env["WINEPREFIX"] = str((ctx.base / Path(prefix).expanduser()).resolve(strict=True))
    if work:
        # Preserve display authentication when Wine creates profile links in the private HOME.
        env.setdefault("XAUTHORITY", str(Path.home() / ".Xauthority"))
        env.pop("WAYLAND_DISPLAY", None)
        env.update(HOME=str(work / "home"), QT_QPA_PLATFORM="xcb", GDK_BACKEND="x11",
                   WINEPREFIX=str(work / "prefix"), XDG_CONFIG_HOME=str(work / "config"),
                   XDG_DATA_HOME=str(work / "data"), XDG_CACHE_HOME=str(work / "cache"))
    return env


def stage_prefix(template, work, wine, env):
    for name in ("home", "data", "cache"):
        (work / name).mkdir()
    prefix = work / "prefix"
    if template:
        shutil.copytree(template, prefix, symlinks=True)
        # Rebase absolute links pointing back at the template. Do not keep user profile
        # links to the real Documents, Desktop or save directory.
        for root, dirs, files in os.walk(prefix, onerror=_raise):
            for name in dirs + files:
                path = Path(root) / name
                if not path.is_symlink():
                    continue
                original = template / path.relative_to(prefix)
                target = original.resolve()
                if target.is_relative_to(template):
                    path.unlink()
                    path.symlink_to(prefix / target.relative_to(template))
                elif path.parent == prefix / "dosdevices" and name == "z:" and target == Path("/"):
                    continue
                elif path.is_relative_to(prefix / "drive_c" / "users") and (target.is_dir() or not target.exists()):
                    path.unlink()
                    path.mkdir()
                else:
                    raise TelosError(f"remove external drive or file mapping from the Wine template: {original}")
    else:
        subprocess.run([str(wine), "wineboot.exe", "--init"], env=env, cwd=work, check=True)
    # Force Wine's X11 driver for GLX, including builds with Wayland enabled by default.
    subprocess.run([str(wine), "reg.exe", "add", r"HKCU\Software\Wine\Drivers", "/v", "Graphics",
                    "/t", "REG_SZ", "/d", "x11", "/f"], env=env, cwd=work, check=True)
    subprocess.run(["wineserver", "-w"], env=env, cwd=work, check=True, timeout=90)


def settings(work, exe, hz):
    # QSettings groups and FFV1 / FLAC codec IDs from libTAS 1.4.8.
    folder = work / "config" / "libTAS"
    folder.mkdir(parents=True)
    (folder / "libTAS.ini").write_text("[General]\nallow_downloads=0\n", encoding="ascii")
    (folder / (exe.name + ".ini")).write_text(
        "[General]\nautosave=false\n[shared]\nopengl_soft=true\nvirtual_steam=false\n"
        "mouse_support=true\nprevent_savefiles=true\nnb_controllers=0\nframerate_den=1\n"
        f"framerate_num={hz}\nvideo_codec=2\naudio_codec=2\nosd=true\nosd_encode=true\n",
        encoding="ascii")


def lua_path(path):
    return "".join(f"\\{b:03}" for b in os.fsencode(path))


def retime_plan(args, count):
    if not args.retime:
        return None
    if not args.rewind or not args.non_interactive or not count:
        raise TelosError("--retime needs --rewind and --non-interactive playback")
    key, old, new = args.retime
    if key not in KEYS or not old.isdecimal() or not new.isdecimal() or max(len(old), len(new)) > 8:
        raise TelosError("--retime expects a keyboard key and two frame numbers")
    old, new = int(old), int(new)
    at, target, _ = args.rewind
    if target + 1 >= min(old, new) or max(old, new) >= at or old == new:
        raise TelosError("place both taps at least two frames after TO and before AT")
    return key, old, new


def session_script(work, args, count, plan):
    """Only native libTAS owns checkpoints. Never cross a process restart with one."""
    rewind = getattr(args, "rewind", None)
    pause = getattr(args, "pause_at", None)
    interval = getattr(args, "checkpoint_every", None)
    if rewind and interval is not None:
        raise TelosError("choose a specific rewind or rolling checkpoints")
    if rewind and (not count or rewind[0] >= count):
        raise TelosError("rewind needs a movie extending beyond AT")
    if pause is not None and (pause < 1 or (count and pause >= count) or args.non_interactive):
        raise TelosError("--pause-at needs an interactive frame inside the movie")
    if interval is not None and (interval <= 0 or args.non_interactive):
        raise TelosError("choose a positive checkpoint interval in interactive mode")
    script = rewind_script(*rewind, work / "restored") if rewind else ""
    log = lua_path(work / "frames.tsv")
    correction = ""
    if plan:
        key, old, new = plan
        # The frontend keeps local Lua variables when the game is restored. Submit
        # changes only after the saved frame is observed again, before drawing the HUD.
        correction = f"""
    local n = movie.currentFrame()
    if phase == 'done' and (n == {old} or n == {new}) then
        local desired = n == {new} and 1 or 0
        input.setKey({KEYS[key]}, desired)
        if input.getKey({KEYS[key]}) == desired then
            local f = assert(io.open("{lua_path(work / 'correction.tsv')}", "a"))
            f:write(string.format("%d\\t%d\\n", n, desired))
            f:close()
        end
    end"""
    symbols = ",".join(f'{{{code},"{name}"}}' for name, code in KEYS.items())
    script += f"""
local journal = assert(io.open("{log}", "w"))
journal:setvbuf("line")
local every, pauseAt = {interval or 0}, {pause or -1}
local previous, slot, visits = -1, 0, 0
local keys, buttons = {{{symbols}}}, {{"lmb","mmb","rmb"}}
local lastInput = ""
local frontend = assert(io.open("{lua_path(work / 'frontend.tsv')}","w"))
frontend:setvbuf("line")
local visit,processEpoch = 0,-1
local processVisits = assert(io.open("{lua_path(work / 'process-visits.tsv')}","w"))
processVisits:setvbuf("line")
callback.onStartup(function() processEpoch = processEpoch+1 end)
callback.onInput(function(){correction}
    if movie.currentFrame() >= {count if count else 2**53} then return end
    local held = {{}}
    for _, key in ipairs(keys) do
        if input.getKey(key[1]) ~= 0 then table.insert(held, key[2]) end
    end
    for index, name in ipairs(buttons) do
        if input.getMouseButtons(index-1) ~= 0 then table.insert(held, name) end
    end
    local x, y, mode = input.getMouseCoords()
    if mode == 0 or x ~= 0 or y ~= 0 then
        table.insert(held, string.format("%s%d,%d", mode == 0 and "m@" or "md", x, y))
    end
    local wheel = input.wheel and input.wheel() or "?"
    if wheel ~= "?" and wheel ~= 0 then table.insert(held,string.format("wh%+d",wheel)) end
    local note = #held > 0 and table.concat(held," ") or "."
    frontend:write(visit,"\\t",movie.currentFrame(),"\\t",activeBranch or 0,"\\t",
        runtime.gamePid and runtime.gamePid() or "?","\\t",input.getFlag(5),"\\t",
        input.getFlag(0),"\\t",wheel,"\\t",note,"\\n")
    lastInput = string.format("B%d F%d  %s", activeBranch or 0, movie.currentFrame(), note)
end)
callback.onFrame(function()
    local n = movie.currentFrame()
    -- The quit request can cause another boundary after the last input.
    if n >= {count if count else 2**53} then return end
    visit = visit + 1
    processVisits:write(visit,"\\t",n,"\\t",processEpoch,"\\t",runtime.gamePid and runtime.gamePid() or "?","\\n")
    local sec, ns = movie.time()
    journal:write(string.format("%d\\t%d\\t%d\\t%d\\t%d\\n",
        n, sec, ns, movie.isDraw(), movie.status()))
    if n < previous then visits = visits + 1; lastInput = "" end
    if n == pauseAt then
        pauseAt = -1
        runtime.playPause()
    end
    if every > 0 and n > 0 and n % every == 0 and n > previous then
        slot = slot % 10 + 1
        runtime.saveState(slot)
    end
    previous = n
end)
callback.onPaint(function()
    local mode = movie.status() == 1 and "REC" or "PLAY"
    gui.text(12, 16, string.format("TAS UNVERIFIED  %s  F%d  rewind %d  slot %d", mode, movie.currentFrame(), visits, slot))
    gui.text(12, 36, lastInput)
end)
"""
    return script


def save_manifest(work, info):
    tmp = work / "run.json.tmp"
    tmp.write_text(json.dumps(info, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(work / "run.json")


def read_manifest(work):
    try:
        info = json.loads((work / "run.json").read_text(encoding="utf-8"))
    except ValueError as exc:
        raise TelosError(f"invalid run manifest at {work}") from exc
    if not isinstance(info, dict) or info.get("format") != FORMAT:
        raise TelosError(f"{work} is not a {FORMAT} session")
    return info


def selected_session(path):
    pointer=path/"latest-boot.json"
    if not pointer.is_file():
        return path
    latest=json.loads(pointer.read_text())
    number=latest["number"]
    if type(number)!=int or number<1 or (path/"boots").is_symlink():
        raise TelosError("invalid fallback session pointer")
    child=path/"boots"/str(number)
    if child.is_symlink() or digest(child/"run.json")!=latest["manifest"]:
        raise TelosError("boot fallback manifest changed")
    return child


def source_movie(path):
    if path.is_dir():
        info = read_manifest(path)
        if info.get("mode") == "machine":
            from .libtas_live import recover_branch
            if info.get("status") not in ("stopped","frontend_exited"):
                raise TelosError("select a sealed machine session or a specific branch movie")
            branch,selected = recover_branch(path,"head")
            if selected["movie_sha256"] != info.get("movie_sha256"):
                raise TelosError("machine branch differs from exported movie")
            return branch
        if info.get("status") not in ("finished","stopped"):
            raise TelosError("incomplete session. Supply its saved .ltm directly to recover inputs")
        movie = path / "movie.ltm"
        if digest(movie) != info.get("movie_sha256"):
            raise TelosError("saved session movie changed. Supply the edited .ltm as a new branch")
        return movie
    return path


def check_parent(spec, files, base, pin):
    folder, sep, position = spec.rpartition("@")
    if not sep or not position.isdecimal() or len(position) > 8:
        raise TelosError("--from needs a session directory followed by @FRAME")
    parent = Path(folder).resolve(strict=True)
    if read_manifest(parent).get("pin") != pin:
        raise TelosError("a branch needs the same game, tools, prefix and settings as its parent")
    previous = source_movie(parent)
    original, old_base, frames = movie_data(previous)
    pos = int(position)
    if base != old_base or pos > frames:
        raise TelosError("branch point exceeds parent length or base frame rates differ")
    a, b = movie_settings(original), movie_settings(files)
    for key in (*CLOCK_ARGS, "auto_restart", "mouse_support", "nb_controllers"):
        fallback = "false" if key == "auto_restart" else "0"
        if a["General"].get(key, fallback) != b["General"].get(key, fallback):
            raise TelosError(f"branch changes movie setting {key}")
    if dict(a["mainthread_timetrack"] if "mainthread_timetrack" in a else {}) != dict(
            b["mainthread_timetrack"] if "mainthread_timetrack" in b else {}):
        raise TelosError("branch changes main thread clock settings")
    left, right = io.BytesIO(original["inputs"]), io.BytesIO(files["inputs"])
    for i in range(pos):
        x, y = left.readline(), right.readline()
        if x != y:
            try:
                xhz, xin = read_frame(x.decode("ascii").strip(), base)
                yhz, yin = read_frame(y.decode("ascii").strip(), base)
                if xhz == yhz and xin == yin:
                    continue
            except ValueError:
                pass
            raise TelosError(f"branch changes an earlier input at frame {i}")
    return {"movie_sha256": digest(previous), "frame": pos, "run_sha256": digest(parent / "run.json")}


def frame_summary(path):
    last, rows, returns, linear = -1, 0, 0, True
    with path.open(encoding="ascii") as f:
        for line in f:
            fields = line.split()
            if len(fields) != 5 or not all(s.isdecimal() for s in fields):
                raise TelosError("incomplete libTAS frame journal")
            n = int(fields[0])
            returns += int(n < last)
            if (rows and n != last + 1) or (not rows and n > 1) or fields[4] != "2":
                linear = False
            rows += 1
            last = n
    return {"rows": rows, "last": last, "returns": returns, "linear_playback": linear}


def capture_hashes(work):
    capture = work / "capture.mkv"
    if not capture.is_file():
        raise TelosError("libTAS did not produce the requested capture")
    target = work / "media.framehash"
    with target.open("xb") as dest:
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(capture),
                        "-map", "0:v:0", "-map", "0:a:0?", "-fps_mode", "passthrough",
                        "-f", "framehash", "-hash", "sha256", "-"], stdout=dest, check=True)
    with target.open("rb") as f:
        if not any(line.lstrip().startswith(b"0,") for line in f):
            raise TelosError("capture contained no video frames")
    return digest(target)


def checked_capture(path):
    info = read_manifest(path)
    if info.get("status") != "finished" or not info.get("complete_linear_playback"):
        raise TelosError(f"{path} needs uninterrupted playback through movie end")
    source_movie(path)
    for key, name in (("journal_sha256", "frames.tsv"), ("media_sha256", "media.framehash"),
                      ("capture_sha256", "capture.mkv")):
        if not info.get(key) or digest(path / name) != info[key]:
            raise TelosError(f"{path} needs an unchanged --capture run ({name})")
    return info


def review(path, dest):
    """Bundle the input movie with a local seekable video proxy. Never include the Wine prefix."""
    info = checked_capture(path)
    movie = path / "movie.ltm"
    count = info["frames"]
    route = dest.suffix.casefold()==".tasroute"
    if not route and (count > 30000 or movie.stat().st_size > 8 * 1024 * 1024):
        raise TelosError("use a .tasroute destination for movies above 30000 frames or 8 MiB")
    times = [0] * (0 if route else count)
    origin = None
    with (path / "frames.tsv").open(encoding="ascii") as src:
        for line in src:
            if route:
                break
            n, sec, ns, _, _ = map(int, line.split())
            now = sec * 10**9 + ns
            if origin is None:
                origin = now
            times[n] = (now - origin) // 1000
            if n and times[n] < times[n - 1]:
                raise TelosError("capture clock went backwards")
    header = json.dumps({"movieBytes": movie.stat().st_size, "us": times},
                        separators=(",", ":")).encode("ascii")
    with tempfile.TemporaryDirectory(dir=path) as tmp:
        video = Path(tmp) / "proxy.mp4"
        try:
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path / "capture.mkv"),
                            "-map", "0:v:0", "-map", "0:a:0?", "-c:a", "aac", "-map_metadata","-1", "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                            "-c:v", "libx264", "-g", "12", "-pix_fmt", "yuv420p", "-fps_mode", "passthrough",
                            "-movflags", "+faststart", str(video)], check=True)
        except subprocess.CalledProcessError as exc:
            raise TelosError("could not prepare H.264 review video") from exc
        with dest.open("xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as bundle:
            if route:
                from .movie_trace import route_index
                with tempfile.TemporaryFile(dir=tmp) as chunks:
                    header = route_index(path,info,chunks)
                    bundle.write(b"TASROUT1"+len(header).to_bytes(4,"little")+header)
                    chunks.seek(0)
                    shutil.copyfileobj(chunks,bundle)
                with video.open("rb") as f:
                    shutil.copyfileobj(f,bundle)
                return 0
            bundle.write(b"TASVIEW1" + len(header).to_bytes(4, "little") + header)
            for source in (movie, video):
                with source.open("rb") as f:
                    shutil.copyfileobj(f, bundle)
    print(f"{dest}: import in the piano roll for local capture review")
    return 0


def compare_runs(left, right):
    if left.samefile(right):
        raise TelosError("select two distinct sessions")
    a, b = checked_capture(left), checked_capture(right)
    for key in ("pin", "movie_sha256", "initialized_prefix_sha256"):
        if not a.get(key) or a.get(key) != b.get(key):
            raise TelosError(f"cannot compare sessions with different {key}")
    from .libtas_evidence import compare_observations
    compare_observations(left, right, a, b)
    evidence = ["frames.tsv","media.framehash"]
    if a["pin"].get("game_trace"):
        for root,run in ((left,a),(right,b)):
            if any(digest(root/name) != run["engine"][key] for name,key in
                   (("engine.tsv","counters"),("polls.tsv","reads"))):
                raise TelosError("game telemetry changed")
        evidence += ["engine.tsv","polls.tsv"]
    if a["pin"].get("media_trace"):
        for root,run in ((left,a),(right,b)):
            if digest(root/"mixed.tsv") != run["mixed"]["sha256"]:
                raise TelosError("mixed media trace changed")
        evidence.append("mixed.tsv")
    for name in evidence:
        with (left / name).open("rb") as x, (right / name).open("rb") as y:
            for i, (before, after) in enumerate(zip_longest(x, y), 1):
                if before != after:
                    print(f"{name} first difference at row {i}: {before!r} vs {after!r}")
                    return 1
    print("Frame timing and decoded capture match. Engine state and tier remain unverified.")
    return 0


MOVIE_OPTIONS = {
    "run": {"backend", "game", "tier", "out_dir"},
    "game": {"dir", "exe", "wine", "wineprefix", "display"},
    "clock": {"mode", "scale", "hz", "uptime0_ms", "initial_realtime"},
    "score": {"include_dirs"},
}


def movie_options(ctx, cfg):
    raw, source = ctx.raw()
    unsupported = [f"{section}.{key}" for section, values in raw.items() for key in values
                   if key not in MOVIE_OPTIONS.get(section, ())]
    if unsupported:
        raise TelosError(f"{source}: unsupported libTAS options {', '.join(unsupported)}. "
                         "Use a dedicated movie configuration.")
    return {section: {key: cfg[section][key] for key in sorted(keys)}
            for section, keys in MOVIE_OPTIONS.items()}


def session_command(ctx, args):
    if args.action == "review":
        return review(args.source, args.out)
    if args.action == "compare":
        return compare_runs(args.left, args.right)
    from copy import copy
    from .libtas_live import atomic
    resume = None
    while True:
        launch = copy(args)
        if resume:
            launch.source = resume["previous"]
            launch.out = resume["control"].parent/"boots"/str(resume["number"])
            launch.recover = "head"
            launch.pause_at = resume["target"]
        try:
            from contextlib import ExitStack
            with ExitStack() as resources:
                result = _session(ctx,launch,resume,resources)
        except BaseException:
            if resume:
                atomic(resume["control"]/"status.json",json.dumps(dict(state="closed")))
            raise
        if resume:
            atomic(resume["control"].parent/"latest-boot.json", json.dumps(
                dict(number=resume["number"],manifest=digest(launch.out/"run.json"))))
        if not isinstance(result,dict):
            return result
        resume = result


def _session(ctx,args,resume,resources):
    from .movie_trace import score_map, load_map, seal_trace, media_index
    source = args.source
    frozen = None
    if source and source.is_dir() and not resume and not args.recover:
        source=selected_session(source)
    if source and source.is_dir() and not args.recover and not (source/"run.json").exists():
        frozen = source
        source = frozen/"movie.ltm"
        load_map(frozen,digest(source))
    recovery = None
    if args.recover is not None:
        if args.start or args.retime:
            raise TelosError("recover the committed movie before creating an additional branch")
        from .libtas_live import recover_branch
        source, recovery = recover_branch(source, args.recover)
    recording = source is None
    live = args.live
    guest = getattr(args,"machine_guest",False)
    if guest:
        if (live or args.capture or args.recover or args.rewind or args.retime or args.start or
                args.pause_at is not None or args.checkpoint_every is not None or not source
                or source.suffix.lower() != ".ltm"):
            raise TelosError("--machine-guest requires an unmodified playback .ltm")
        args.non_interactive = True
    if args.capture and (live or args.rewind or args.checkpoint_every is not None):
        raise TelosError("libTAS disables savestates while encoding. Capture the finished movie in a fresh run")
    if live and (recording or args.non_interactive or args.start or args.rewind or args.retime):
        raise TelosError("--live needs a playback source without other positioning options")
    if recording and (args.non_interactive or args.start):
        raise TelosError("a new recording needs an interactive session without a parent")
    score = None
    if source is not None and not source.is_dir() and source.suffix.lower() != ".ltm":
        score = ctx.compile(str(source))
    cfg = ctx.cfg(score.header if score else None, run__backend="libtas")
    if cfg["run"]["tier"] == "hands-off" or cfg["clock"]["mode"] != "virtual" or cfg["clock"]["scale"] != 100:
        raise TelosError("libTAS sessions need virtual time at scale 100 and cannot be hands-off")
    options = movie_options(ctx, cfg)
    exe = game_path(ctx, cfg, args.exe)
    if not exe.is_file() or exe.is_symlink():
        raise TelosError("expected the Windows game executable")
    names = {p.name.lower() for p in exe.parent.iterdir()}
    if "dinput8.dll" in names:
        raise TelosError("use a clean game directory without a dinput8 proxy")
    if exe.name.lower() in ("swkotor.exe", "swkotor2.exe"):
        if not {"chitin.key", "dialog.tlk"}.issubset(names):
            raise TelosError("point game.dir at the complete KotOR installation")
        if score and (exe.name.lower() == "swkotor2.exe") != (score.header["game"] == "k2"):
            raise TelosError("score and KotOR executable refer to different games")
    binary = tool(args.libtas)
    wine = tool(cfg["game"]["wine"])
    work = args.out.expanduser().resolve()
    prefix = cfg["game"]["wineprefix"]
    template = (ctx.base / Path(prefix).expanduser()).resolve(strict=True) if prefix else None
    check_path(work)
    if work.is_relative_to(exe.parent) or (template and work.is_relative_to(template)):
        raise TelosError("keep sessions outside the game and Wine template")
    if template and (not template.is_dir() or not (template / "system.reg").is_file()):
        raise TelosError("game.wineprefix needs an initialized, stopped Wine prefix")
    if args.capture:
        tool("ffmpeg")
    if args.retime and args.start:
        raise TelosError("choose a retimed rewind or an explicit branch parent")
    work.mkdir(mode=0o700, parents=True, exist_ok=False)
    (work / ".gitignore").write_text("*\n", encoding="ascii")
    movie = work / "movie.ltm"
    info = {"configuration":options, "format": FORMAT, "status": "preparing", "tier": "unverified",
            "mode": "record" if recording else "play", "clock": "libTAS frame"}
    save_manifest(work, info)
    try:
        clock = cfg["clock"]
        base, count = clock["hz"], 0
        if score:
            export_movie(score, movie, base, clock=clock)
            (work / "input.score").write_text(score.text(), encoding="utf-8")
            info["score_sha256"] = score.sha256
            provenance=source.parent/"review.json"
            if source.name=="reviewed.score" and provenance.is_file():
                review_record=json.loads(provenance.read_text())
                if review_record.get("score")!=score.sha256:
                    raise TelosError("reviewed transcription changed")
                info["inference"]=review_record
            score_map(work, score, score.header["hz"] or base)
        elif not recording:
            shutil.copyfile(source_movie(source), movie)
            if frozen:
                for name in ("timeline.json","input.score"):
                    shutil.copyfile(frozen/name,work/name)
                info["score_sha256"] = load_map(work,digest(movie))["source"]
        if not recording:
            files, base, count = movie_data(movie)
            title = movie_settings(files)["General"].get("game_name", "").lower()
            if title in ("swkotor.exe", "swkotor2.exe") and title != exe.name.lower():
                raise TelosError("movie and executable refer to different KotOR games")
            first = io.BytesIO(files["inputs"]).readline(1025)
            try:
                blank = read_frame(first.decode("ascii").strip(), base) == (base, ".")
            except ValueError:
                blank = False
            if count < 2 or not blank:
                raise TelosError("libTAS reserves frame 0 for startup. Begin with '1 .' before playable inputs")
            if (args.rewind or live) and (b"|FR" in files["inputs"] or
                                movie_settings(files)["General"].get("auto_restart", "false") == "true"):
                raise TelosError("use a single process movie for automated rewind")
            info["source_sha256"] = digest(movie)
        plan = retime_plan(args, count)
        playback = movie
        if plan:
            key, old, new = plan
            playback = work / "before.ltm"
            movie.rename(playback)
            move_key(playback, movie, key, old, new, 1)
            info["retime"] = {"key": key, "old": old, "new": new}
            files, _, _ = movie_data(movie)
        if args.rewind:
            info["rewind"] = dict(zip(("at", "to", "slot"), args.rewind))
        script = work / "session.lua"
        extra = ""
        if live:
            from .libtas_live import Editor, controller_script
            interval = args.checkpoint_every if args.checkpoint_every is not None else 120
            if interval < 1:
                raise TelosError("checkpoint interval must be positive")
            args.checkpoint_every = None
            if args.pause_at is not None and not 1 <= args.pause_at < count:
                raise TelosError("replay target must be a playable movie frame")
            info["replay_target"] = args.pause_at
            extra = controller_script(work, interval, count, args.pause_at)
            args.pause_at = None
            info["live"] = True
        from .libtas_evidence import identify, observer, seal_observations
        from . import movie_signals, movie_world
        profile = identify(exe)
        signals = movie_signals.load_profile(exe,args.signals)
        if guest:
            from .machine_guest import gate,PORT
            extra = gate(profile,signals,count,work)
            info["machine_guest"] = True
        if signals:
            (work/"signals.json").write_text(json.dumps(signals))
        trace = getattr(args,"game_trace",None)
        join = getattr(args,"join_workers",False)
        if join and (not trace or not args.non_interactive or args.live or args.rewind or args.checkpoint_every is not None):
            raise TelosError("worker joins need --game-trace and whole-guest or linear playback")
        if trace:
            from . import movie_engine
            if not profile or trace.is_symlink() or not trace.is_file():
                raise TelosError("--game-trace requires K1 GOG 1.03 and a trusted telemetry DLL")
            extra = movie_engine.script(work,count,join)+extra
        media = guest or getattr(args,"media_trace",False)
        if media:
            from . import movie_media
            if not count:
                raise TelosError("media tracing needs an existing movie")
            extra = movie_media.script(work,count,guest and PORT.exists())+extra
        extra = (movie_world.module_script(work) + movie_signals.script(work,signals,count)
                 + observer(work, profile, count) + extra)
        script.write_text(extra + session_script(work, args, count, plan), encoding="ascii")
        env = runtime_env(ctx, cfg, wine, work)
        settings(work, exe, base)
        pin = {"signals":digest(work/"signals.json") if signals else None,
               "observer": profile, "wineserver": digest(tool_in_path("wineserver", env)),
               "platform": list(os.uname()[i] for i in (0,2,4)),
               "exe": digest(exe), "wine": digest(wine), "libtas": digest(binary),
               "game_tree": tree_digest(exe.parent), "prefix": tree_digest(template) if template else "new",
               "fps": base, "game": exe.name, "settings": tree_digest(work / "config")}
        if media:
            pin["media_trace"] = 1
        if trace:
            pin["game_trace"] = digest(trace)
            pin["workers"] = "join" if join else "free"
        if not recording:
            if recovery:
                if pin != recovery.pop("pin") or info["source_sha256"] != recovery["movie_sha256"]:
                    raise TelosError("recovery needs the original movie and matching game, tools and template")
                info["recovered_from"] = recovery
            if source.is_dir() and read_manifest(source).get("pin") != pin:
                raise TelosError("session environment changed. Supply the .ltm directly to start a separate run")
            if args.start:
                info["parent"] = check_parent(args.start, files, base, pin)
            del files
        raw, origin = ctx.raw()
        info["options"] = {
            f"{section}.{key}": dict(backend="libtas",requested=raw.get(section,{}).get(key),
                source=str(origin) if key in raw.get(section,{}) else "default",
                resolved=value, applied=None)
            for section,values in options.items() for key,value in values.items()}
        for field,value in {"run.backend":"libtas","game.exe":exe.name,
                "game.dir":str(exe.parent),"game.wine":str(wine),"game.display":env.get("DISPLAY"),
                "clock.hz":base,"run.out_dir":str(work),"game.wineprefix":str(work/"prefix")}.items():
            info["options"][field]["applied"] = value
        info["options"]["run.game"]["applied"] = "k2" if exe.name.lower()=="swkotor2.exe" else "k1"
        info["options"]["run.tier"]["applied"] = "unverified"
        info["options"]["clock.mode"]["applied"] = "virtual"
        info["options"]["clock.scale"]["applied"] = 100
        if score:
            info["options"]["score.include_dirs"]["applied"] = options["score"]["include_dirs"]
            for field in ("run.game","run.tier","clock.hz"):
                if score.header.get(field.split(".")[1]) is not None:
                    info["options"][field]["source"]="score"
        info["pin"] = pin
        info["status"] = "staging"
        save_manifest(work, info)
        stage_prefix(template, work, wine, env)
        from .movie_world import profile as host_profile, save_world
        if trace:
            env["WINEDLLOVERRIDES"] = "dinput8=n,b;mscoree,mshtml="
        info["host_sha256"] = host_profile(work,env)
        info["initialized_prefix_sha256"] = tree_digest(work / "prefix")
        info["settings"] = {"executable":exe.name, "time_owner":"libtas", "input_owner":"libtas",
                            "rate":base, "frame_zero":"startup", "engine_gate":False,
                            "observer":profile, "prefix_isolation":"private_copy",
                            "osd_capture":True, "portable":False}
        # Wine delegates file writes to wineserver, outside libTAS file interception.
        # A separate copy keeps quicksaves and edits out of the source install.
        for root, dirs, files in os.walk(exe.parent, onerror=_raise):
            if any((Path(root) / n).is_symlink() for n in dirs + files):
                raise TelosError("use a game template without symlinks")
        shutil.copytree(exe.parent, work / "game")
        game = work / "game" / exe.name
        if tree_digest(game.parent) != pin["game_tree"]:
            raise TelosError("game template changed during staging")
        if trace:
            proxy = game.parent/"dinput8.dll"
            shutil.copyfile(trace,proxy)
            if digest(proxy) != pin["game_trace"]:
                raise TelosError("game trace changed during staging")
            env["KPTAS_MOVIE_TRACE"] = "1"
            if join:
                env["KPTAS_JOIN_WORKERS"] = "1"
            info["settings"]["instrumented"] = "K1 game telemetry"
        info["initial_files_sha256"] = save_world(work,"initial")
        if resume:
            parent = read_manifest(resume["previous"])
            for key in ("host_sha256","initial_files_sha256"):
                if parent.get(key)!=info[key]:
                    raise TelosError(f"boot fallback environment changed at {key}")
        env["KPTAS_EPOCH_LOG"] = str(work/"epochs.tsv")
        info["status"] = "running"
        save_manifest(work, info)
        argv = [str(binary), "--non-interactive" if args.non_interactive or live else "--input-editor",
                "--write" if recording else "--read", str(playback), "--lua", str(script)]
        if recording:
            for key, value in clock_values(clock, {}).items():
                argv.extend([CLOCK_ARGS[key], str(value)])
        if args.capture:
            argv.extend(["--dump", str(work / "capture.mkv")])
        argv.append(str(game))
        if live:
            editor = Editor(work, pin, resume)
            if resume:
                info["boot"] = dict(number=resume["number"],target=resume["target"],
                                    reason=resume["reason"],previous=digest(resume["previous"]/"run.json"))
            info["origin_movie_sha256"] = editor.history[0]["sha256"]
            print(f"Connect Stasis to {editor.control} to control playback", flush=True)
            result = editor.run(argv, env, game.parent)
            info["slots_sha256"] = digest(work/"slots.jsonl")
            info["file_events_sha256"] = digest(work/"file-events.jsonl")
            info["selected_branch"] = editor.head
            info["history_sha256"] = digest(editor.branches / "history.json")
            info["actions_sha256"] = digest(work / "actions.tsv")
        elif guest:
            from .machine_guest import start
            result = resources.enter_context(start(info,work,argv,env,game.parent))
        else:
            result = subprocess.run(argv, env=env, cwd=game.parent)
        info["exit_code"] = result.returncode
        if result.returncode:
            raise TelosError(f"libTAS exited with status {result.returncode}")
        if not movie.is_file():
            raise TelosError("no movie was saved. Use Movie > Save Movie during recording")
        _, _, count = movie_data(movie)
        info.update(movie_sha256=digest(movie), frames=count)
        if not (work / "frames.tsv").is_file():
            raise TelosError("no frame journal was produced by libTAS")
        summary = frame_summary(work / "frames.tsv")
        if not summary["rows"]:
            raise TelosError("no libTAS frame was observed")
        info["observations"] = summary
        info["journal_sha256"] = digest(work / "frames.tsv")
        info["complete_linear_playback"] = bool(
            not guest and not recording and args.non_interactive and summary["linear_playback"]
            and summary["last"] == count - 1 and summary["rows"] >= count - 1
            and info["source_sha256"] == info["movie_sha256"])
        if args.start:
            # The native editor can change a branch after the initial prefix check.
            final_files, final_base, _ = movie_data(movie)
            if check_parent(args.start, final_files, final_base, pin) != info["parent"]:
                raise TelosError("the branch parent changed during playback")
        if args.rewind and (not summary["returns"] or not (work / "restored").is_file()):
            raise TelosError("libTAS did not report the requested return to an earlier frame")
        if plan:
            receipt = work / "correction.tsv"
            expected = "".join(f"{n}\t{int(n == new)}\n" for n in sorted((old, new)))
            if not receipt.is_file() or receipt.read_text(encoding="ascii") != expected:
                raise TelosError("libTAS did not confirm both corrected input frames after rewind")
        if guest and (summary["last"] != count-1 or not summary["linear_playback"]):
            raise TelosError("machine guest ended before the last input boundary")
        if args.non_interactive and not guest and (summary["last"] != count - 1 or
                                     (not args.rewind and not info["complete_linear_playback"])):
            raise TelosError("playback ended early or diverged from the movie frame sequence")
        if live:
            if (work/"live-failed").exists():
                cause = (work/"live-failed").read_text().splitlines()[0]
                raise TelosError(f"live session incomplete ({cause}), see actions.tsv")
            if (work/"stopped").is_file():
                info["stopped_at"] = int((work/"stopped").read_text())
            elif summary["last"] != count - 1:
                raise TelosError("live playback exited early, recover the committed branch")
        if args.capture:
            info["media_sha256"] = capture_hashes(work)
            info["capture_sha256"] = digest(work / "capture.mkv")
        subprocess.run(["wineserver","-w"], env=env, cwd=work, check=True, timeout=90)
        info["final_files_sha256"] = save_world(work,"final")
        seal_observations(work, info)
        if trace:
            movie_engine.seal(work,info)
        if media:
            movie_media.seal(work,info)
        movie_world.modules(work,info)
        movie_signals.seal(work,info,signals)
        if guest and (not info.get("process_starts") or info["process_problems"] or info["unobserved_processes"]):
            raise TelosError("incomplete guest process history")
        seal_trace(work,info)
        if args.capture:
            info["presentation"] = media_index(work)
        if live and editor.reboot and "stopped_at" not in info:
            raise TelosError("frontend did not stop at the fallback boundary")
        info["status"] = "stopped" if "stopped_at" in info else "finished"
        if live and editor.reboot:
            info["reboot_target"] = editor.reboot["target"]
            return editor.reboot
        print(f"{work}: {summary['rows']} frame observations, {summary['returns']} rewinds")
        return 0
    except (shutil.Error, subprocess.SubprocessError) as exc:
        raise TelosError(f"session failed: {exc}") from exc
    finally:
        if info["status"] not in ("finished","stopped"):
            info["status"] = "incomplete"
            if live and (work/"control").is_dir():
                from .libtas_live import atomic
                atomic(work/"control/status.json",json.dumps(dict(state="closed")))
        if (work/"epochs.tsv").is_file():
            info["epochs_sha256"] = digest(work/"epochs.tsv")
        save_manifest(work, info)
