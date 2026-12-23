# KotOR under Wine with libTAS
See [movie evidence and recovery](movie-evidence.md) for the patched frontend, file tracking and two-boot comparison. See the [Stasis live controller](live.md) for local or HTTPS editing, branch recovery, optional slot receipts, reviewed event timings and overlay transcription.

Telos stages a game copy, starts [libTAS 1.4.8](https://github.com/clementgallet/libTAS/releases/tag/v1.4.8) with the Windows executable, and supplies a Lua script to its frontend. libTAS controls Wine, inputs, the virtual clock, frame advance and savestates. The frontend keeps the frame log and correction progress across a game restore. This path leaves the game's code and RNG alone.

## Set up a native session

Install this repository with `python -m pip install -e .` in a Python 3.11+ environment. Use Linux with an X display, Mesa GLX, libTAS with Lua and the appropriate injection libraries, Wine with 32-bit game support and a matching wineserver. Set `LIBTAS_BIN` if the launcher is outside PATH. Capture needs FFmpeg. Browser review also needs its libx264 encoder.

Copy [libtas.toml](../examples/libtas.toml) to `telos.toml` and set `game.dir` to a complete, directly runnable installation. Use `game = "k2"` under `[run]` and `exe = "swkotor2.exe"` under `[game]` for K2. Keep the game and any Wine prefix template stopped, free of proxy DLLs and outside the output directory. Use a clean offline installation with stable graphics settings, saves and bindings. Only run trusted executables and movies.

Each output directory must be new. Budget space for a full game copy, prefix, states and optional capture. Sessions use separate home and XDG directories, the Wine X11 driver and Mesa software rendering. They keep Wine's Z drive for access to the staged game. This is filesystem separation for ordinary game writes, not a security sandbox. Keep all session contents private.

## Record and replay

```sh
telos libtas run --out take.tas --checkpoint-every 120
telos libtas run take.tas --out replay.tas --pause-at 300
telos run KPTASInterface/examples/libtas.score --backend libtas --out example.tas
```

Without a source the first command opens a new recording. Choose **Start**, then unpause or use frame advance. Use **Movie → Save Movie** before closing. Leave the destination at `movie.ltm`. The HUD shows the frame, last submitted keys and mouse, rewind count and latest rolling slot. To record a key that collides with a desktop or libTAS shortcut, remap the shortcut or place the input in the editor. Keep separate taps apart with a released frame.

Pass a session directory, a score or a native movie to replay from boot. Use `--non-interactive` for automatic playback through movie end. It still needs a display. The shorter `telos libtas play take.ltm --exe /path/to/swkotor.exe` and `record` commands use the supplied game and current environment directly, without staging or session bookkeeping.

Frame 0 is the startup interval. Start a native score with a blank input such as `1 .`. Movie frame 1 is the first controllable row. The browser uses tick 0 for its own boot state, so roll tick N corresponds to movie frame N minus one. A presentation frame can contain multiple simulation steps or none.

## Rewind and correct a missed Enter

Use native save and load controls within the same game process. Interactive `--checkpoint-every N` cycles through slots 1–10 and eventually overwrites each slot. To make a single automatic return, use `--rewind AT TO SLOT`. This requests a save at TO and a load at AT. The driver requires a subsequent return to TO or the following frame. For a one-frame key correction, add `--retime KEY OLD NEW`.

```sh
telos libtas run take.tas --out fixed.tas --non-interactive \
  --rewind 420 300 3 --retime enter 355 352
telos libtas run fixed.tas --out clean.tas --non-interactive --capture
```

This example assumes a movie longer than 420 frames with Enter held at frame 355 and not held at frame 352. It plays the original first, then applies the key change through libTAS on the second pass. Both taps must be at least two frames after TO and strictly before AT. The original is staged as `before.ltm`. The corrected movie is `movie.ltm`. The driver requires both corrected key values to be observed by the input callback. The second command replays the corrected movie from the initial files.

For offline edits use either of the following. `move` shifts one key, preserving other keys and pointer data. `correct` replaces the entire held set over a range. The wheel fires on the first frame only. Both retain the original movie clock, markers and other archive members.

```sh
telos libtas move take.tas --key enter --at 355 --to 352 --out edited.ltm
telos libtas correct take.tas --at 352 --count 2 --inputs 'w md3,-2 lmb' --out drag.ltm
telos libtas run edited.ltm --from take.tas@352 --out branch.tas --pause-at 352
```

The branch command checks the input prefix before frame 352, clock settings, template and tool hashes, then starts a fresh process. Use this route when an edit crosses game saves, module loads or process restarts. A process checkpoint cannot be assumed to rewind wineserver, external files or graphics driver state. In-game F4 and F5 are ordinary game inputs, independent of libTAS slots.

## Inspect a capture in the piano roll

```sh
telos libtas review clean.tas --out clean.tasview
telos libtas run fixed.tas --out second.tas --non-interactive --capture
telos libtas compare clean.tas second.tas
```

Open **Import** in the browser build from this branch. Select the private `.tasview` to open a new branch with a silent, seekable H.264 copy of the capture, an elapsed-time index and the native movie. Scrub with the roll or transport. Right-click a held key and choose **Move** to change its timing in one undoable edit. The preview hides the original footage from the first changed input onward. Export the new `.ltm` and replay it for updated footage. Video seeking approximates presentation time. The browser's watches, state hashes and verification controls still describe the stand-in scene. Importing just a movie uses the stand-in preview.

`run.json` records the mode, hashes and completion status. `frames.tsv` records frame number, monotonic seconds, nanoseconds, draw flag and movie mode. `compare` requires two uninterrupted non-interactive captures with matching movie and environment hashes. It reports the first differing journal or decoded audio/video hash row. Matching output alone cannot establish identical engine state. Runs stay unverified and do not generate HOLO ticks or judge receipts.

## Movie conversion

```sh
telos libtas export KPTASInterface/examples/libtas.score --out edit.ltm
telos libtas import edit.ltm --game k1 --out edit.score
```

The CLI projects explicit inputs, aliases, repeats, chords, absolute and relative pointer moves, three buttons, wheel impulses, clock origins and integer rates from 1 to 1000 Hz. It maps `!altf4` to an in-game Alt+F4 chord. An unconditional `@relaunch` consumes one native restart frame. Conditional process events, unresolved engine waits, save timing overrides and hands-off playback cannot be projected safely. The browser supports 10–240 integer fps, up to 30,000 frames and 8 MiB expanded movies. Its sample waits resolve against the stand-in. Use explicit timings for KotOR.

Score conversion retains supported inputs, integer rates, clock origins and unique score-safe marker names. Keep the original archive for annotations, editor layout, rerecord counts and native settings. Controller, event-stream and fractional-rate inputs are outside the roll importer. Native timing during loads, restored game state, audio/video sync and repeatability across hardware remain game-specific open issues.
