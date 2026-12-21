# Authoring KotOR input movies with libTAS

Use the browser piano roll for editing or the Telos CLI for longer keyboard and mouse movies. Use [libTAS 1.4.8](https://github.com/clementgallet/libTAS/releases/tag/v1.4.8) on Linux for native capture, frame advance, savestate controls and playback. The game runs under libTAS separately from the browser. Only open trusted movies with native libTAS.

## Edit a missed input

1. In the browser demo, choose **Import** and select a supported `.ltm` file. This opens a new branch and leaves the original score intact. You can also open the example [libtas.score](../examples/libtas.score).
2. Find the Enter press in the roll. Click an earlier tick to rewind the stand-in, fork a branch, clear the old Enter cell and paint the intended row. F4 and F5 are the default K1 quicksave and quickload inputs. Keep a released frame between separate taps.
3. Choose **Export .ltm** or type `export ltm`. Export uses the entire current score, including frames after the playhead. Keep the score or holorecord for branch history and editable directives.
4. Open the new movie in libTAS. Check the inputs against actual gameplay from boot. Only reuse a native checkpoint if its preceding movie inputs and game environment match.

The browser uses tick 0 for boot. Tick 1 maps to libTAS movie frame 0. The browser simulates its own scene, so its rewind and event timing describe that scene only. Its export resolves each wait into a fixed number of idle frames, reports the count and stops on timeout. Use explicit frames when authoring for a real game.

## CLI

From the repository root, install the Python package in a Python 3.11+ virtual environment. Movie conversion needs only the standard library. The following commands use an activated environment.

```sh
telos libtas export KPTASInterface/examples/libtas.score --out edit.ltm
telos libtas import edit.ltm --game k1 --out edit.score
```

For interactive use, install libTAS and Wine with support for the game's architecture and use an X display. Set `LIBTAS_BIN` to the launcher path if `libTAS` is outside PATH. Use a private game installation with a consistent Wine prefix, game build, save directory, resolution, mods and key bindings. Keep the Telos shim out of this installation. For K2 use the corresponding executable and `--game k2` when importing.

```sh
telos libtas record take.ltm --exe "/path/to/swkotor.exe"
telos libtas play edit.ltm --exe "/path/to/swkotor.exe"
```

Both commands open libTAS with its input editor. Confirm the displayed movie path and mode, choose **Start**, then unpause or frame advance. During capture, pause and use **Movie → Save Movie** (Ctrl+S) before closing. The CLI waits for libTAS to exit. Record and conversion commands require new destination files. Never commit private saves, memory, recordings containing game data or game binaries.

## Conversion boundaries

- The CLI projects one score tick to one movie frame. It supports aliases, repeats, held keys and chords, absolute and relative mouse positions, three buttons, wheel impulses and integer frame rates from 1 to 1000 Hz. It exports marks and segments to editor markers. It rejects unresolved syncs, OS events, process directives, explicit hands-off scores and unsupported clock settings.
- The browser supports its roll keys, absolute mouse positions, left and right buttons, 10–240 integer fps and up to 30,000 frames. Use the CLI for relative movement, wheel or additional keys. Controller, event and fractional-rate movies are outside both importers.
- Import reconstructs frame inputs and rates. It discards marker labels, annotations, environment settings, timestamps and rerecord counts. Archive the original movie separately. No conversion produces a judge receipt or certifies a tier.
- A libTAS frame boundary can differ from a KotOR engine tick. Game saves and loads remain game inputs. No game rules or RNG are patched. Verify native replay, stability across loads, savestate restoration and audio/video synchronization separately for each game and environment.

Run the conversion checks with `python -m unittest discover -s tests` and `node --test tests/libtas.test.mjs` (Node 24).
