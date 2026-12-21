# Stasis live movie editing

This is an experimental source implementation. No build, gameplay or determinism result accompanies it. [Installation and staging](libtas.md) describes Linux, 32-bit Wine support, libTAS 1.4.8 with Lua, GLX and FFmpeg. The Python package includes the browser files under `share/stasis`. It does not redistribute Wine, libTAS, game data or a private native checkout.

## Edit a routine

Use a dedicated [movie configuration](../examples/libtas.toml). Begin the movie with an idle frame. Choose a trusted browser deployment and game installation. The game and browser must have access to the same control directory, with File System Access available in the browser. This does not provide remote streaming.

```sh
telos libtas run routine.score --live --checkpoint-every 120 --out take.tas
```

1. Start the game through libTAS. Give **Connect libTAS** permission to **take.tas/control** only. The browser can read the displayed input rows and observer fields, and issue playback commands. Keep the parent session directory private. Use one controller at a time.
2. Choose **Play** and leave the native frontend running. The controller holds a frontend callback during intentional pauses. A five-minute controller timeout releases that hold and marks the take incomplete. If the native frontend is separately paused it must also resume. The native window and editor remain separate.
3. After a missed Enter, press **Pause**. Choose a frame earlier than both the incorrect and intended press, after a requested slot. Select **Rewind**. The controller issues a load and runs forward to the requested frame. Wait for the held position. A returned frame counter is provisional evidence only.
4. Enter the key name, old frame, new frame and held length. **Move input** preserves other keys, pointer movement, wheel and timing. The three supported mouse button names are lmb, mmb and rmb. The source must be held and newly occupied frames must be free for that control. Moves are limited to 36,000 frames each. Rewind again before undoing an already played edit. Redo selects a direct child.
5. Advance one frame or continue playing. Use the browser as the only editor for this take. When the session closes, the selected branch becomes movie.ltm. Native editor changes are outside the branch history. The control panel displays input rows and observations. Watch the actual Wine window for gameplay.

The rotating slot requests cover one process only. Slots are invalidated after relevant edits. Slot generation, frame return and input readback are logged in actions.tsv. A readback describes frontend input. It does not guarantee consumption by KotOR. External mutation of slots can invalidate these assumptions. Use a fresh replay after file changes, module transitions or restarts. Do not rely on a slot to recover wineserver or graphics resources.

If interrupted, branches/history.json names the last acknowledged head and its movie hash. branches/proposed.json can describe an in-flight edit. Keep the original branch 0. A selected branch file can be opened directly in a new session. The controller does not restore a previous process's memory.

## Resolve event timings

```sh
telos libtas freeze route.score --events timings.json --out resolved
```

Supply a JSON array in score order with one entry per sync or expectation. For example, an observed load boundary could be recorded as follows.

```json
[{"epoch":0,"frame":358,"name":"load.done","source":"runner review, take 3"}]
```

Frames are zero-based movie boundaries and epochs start at zero. Supply arg when required. Expectations accept exit or alive. Use a resolved expectation before a conditional restart. The compiler fills each resolved delay with idle frames, checks the timeout, and writes the original score, resolved score, movie and timeline. This projects supplied timings. It cannot detect a blocking game load or control the instant when Wine next polls an input.

## Transcribe an overlay

```sh
telos libtas transcribe run.mp4 --game k1 --layout keys.json --out transcription
```

Use trusted unrotated 1920 × 1080 footage with regular 60 Hz timestamps. The JSON layout maps each visible key to x, y, width, height, released luminance and pressed luminance, for example `{"enter":[1650,984,12,8,34,220]}`. Calibrate using the actual recording. The tool crops the overlay, measures contrast, and records the source hash, timestamps, estimated changes and uncertain frames. Review draft.score and edges.jsonl manually. The confidence measure describes contrast, not statistical certainty. The adjacent-frame range is a review aid. Hidden motion, dropped input overlays and timing errors can cause larger discrepancies.

## Compare clean replays

Use the selected movie from boot and the existing [capture workflow](libtas.md). Comparison checks matching movie, tools, environment and initialized prefix hashes. Volatile prefix files can prevent comparison. The staged game copy is hashed before launch. Final save manifests cover files in the game directory's saves, gameinprogress, currentgame and temp folders. They exclude registry state and writes elsewhere. Wine drive mappings still allow host access. Staging is not a security sandbox.

The optional K1 observer is enabled by the known GOG executable layout and text hash. It samples the mapped image sentinel, reinitialization, VSync, rate fields and two words of ambient state through the libTAS Lua memory API. A missing mapping is recorded. Individual reads can return zero on failure. These are samples at movie boundaries. They do not reconstruct the game RNG history, engine gates, party state, events or a full root. Other builds receive movie-only functionality. No observer writes memory.

## Paired native tools

`telos native-product /trusted/product/root ...` delegates to that checkout's Python package in a separate interpreter. Only use trusted source. It requires the matching separately built DLL and its runtime dependencies. This is a distinct native path. The local C client requires a rebuilt wire revision 2 proxy. Old proxies are rejected. It defaults to capture, serial slots and fiber context, limits sub-ticks to the HOLO representation, and does not mark ordinary page captures as restore points. Native page restore is restricted to lab. No native proxy is loaded into the libTAS path.
