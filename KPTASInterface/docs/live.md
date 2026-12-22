# Stasis live movie editing

This is an experimental source implementation. No build, gameplay or determinism result accompanies it. [Installation and staging](libtas.md) describes Linux, 32-bit Wine support, libTAS 1.4.8 with Lua, GLX and FFmpeg. The Python package includes the browser files under `share/stasis`. It does not redistribute Wine, libTAS, game data or a private native checkout.

See [movie evidence and recovery](movie-evidence.md) for the timeline, automatic boot fallback, process receipts, wheel and tap controls, long-route viewer and comparison commands.

See [whole-guest rewind](machine.md) for the optional machine controller, held recording, event waits, screen previews, K1 tracing and reopening a saved guest. The instructions below refer to ordinary process slots.

## Edit a routine

Use a dedicated [movie configuration](../examples/libtas.toml). Begin the movie with an idle frame. Choose a trusted browser deployment and game installation. For local control, use a browser with File System Access on the host. For another device, use the optional HTTPS controller below.

```sh
telos libtas run routine.score --live --checkpoint-every 120 --out take.tas
```

1. The command launches libTAS in non-interactive mode and holds playback in Lua. Give **Connect libTAS** permission to **take.tas/control** only. The browser can read the displayed input rows and observer fields, and issue playback commands. Keep the parent session directory private. Use one controller at a time.
2. Choose **Play** and leave the native frontend running. The controller holds a frontend callback during intentional pauses. A five-minute controller timeout releases that hold and marks the take incomplete. If the native frontend is separately paused it must also resume. The native window and editor remain separate.
3. After a missed Enter, press **Pause**. Choose a frame earlier than both the incorrect and intended press, after a requested slot. Select **Seek**. The controller issues a load and runs forward to the requested frame. Wait for the held position. A returned frame counter is provisional evidence only.
4. Enter the key name, old frame, new frame and held length. **Move input** preserves other keys, pointer movement, wheel and timing. The three supported mouse button names are lmb, mmb and rmb. The source must be held and newly occupied frames must be free for that control. Moves are limited to 36,000 frames each. Rewind again before undoing an already played edit. Redo selects a direct child. Press and Release set a single key or button on one frame. Set pointer writes absolute coordinates or relative motion. Leave Edit frame blank to edit the held frame.
5. Advance one frame or continue playing. Use the browser as the only editor for this take. When the session closes, the selected branch becomes movie.ltm. Native editor changes are outside the branch history. The control panel displays input rows and observations. Watch the actual Wine window for gameplay.

The rotating slot requests cover one process only. Slots are invalidated after relevant edits. Slot generation, frame return and input readback are logged in actions.tsv. A readback describes frontend input. It does not guarantee consumption by KotOR. External mutation of slots can invalidate these assumptions. Use a fresh replay after file changes, module transitions or restarts. Do not rely on a slot to recover wineserver or graphics resources.

If interrupted, branches/history.json names the last acknowledged head and its movie hash. branches/proposed.json can describe an in-flight edit. Keep the original branch 0. A selected branch file can be opened directly in a new session. The controller does not restore a previous process's memory.

## Recover a committed edit

```sh
telos libtas run take.tas --recover head --live --pause-at 352 --out recovered.tas
```

Use the same configuration, template and tools. Replace head with a committed branch number to recover an earlier edit. Recovery checks movie identity and environment pins, boots from the beginning and holds at the requested frame. This is the manual recovery path. The extended frontend patch can also start a new boot automatically when a backward seek has no compatible slot. An unacknowledged proposal is excluded. Keep the original directory for its other branches. To encode video, launch a separate capture of the chosen movie. libTAS disables savestates during encoding.

## Control from another browser

While the live command runs, start the controller in another terminal with a trusted certificate, matching key and a new token path outside the session.

```sh
telos libtas serve take.tas --cert chain.pem --key key.pem --token-file private.token --bind 127.0.0.1 --port 8443
```

Loopback is the default. For a trusted private network, bind to the host's private address and use its certificate hostname over HTTPS. Enter the generated token in the page. Anyone with the token can read session status and edit the movie. Use one controller, keep the token private and remove its file after shutdown. Each server start requires a fresh file. In ordinary mode gameplay stays on the Wine display. Machine mode can explicitly share guest desktop images with the controller.

## Acknowledge slot operations

Stock libTAS slot requests are provisional. For explicit frontend receipts, apply `git apply /absolute/path/to/KPTASInterface/native/libtas/slot-receipts.patch` in a clean upstream libTAS v1.4.8 tree, rebuild the frontend with Lua and all matching injected libraries, and point LIBTAS_BIN to that build. Installed packages include the patch in share/stasis/patches. The script detects runtime.stateReceipt and checks generation, saved frame and load counter. These receipts cover the frontend's save and restore operations. They cannot establish that Wine and KotOR restored all external state.

Live rewind uses a disk-backed observation record for the active input history. Reserve 5120 bytes per movie boundary for continuation.bin. Where observations are available it compares the replayed prefix through the pre-input boundary of the first edit. A mismatch holds playback, records the first differing field in actions.tsv and marks the take incomplete. Matched counts cover only the sampled boundaries and fields.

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

The optional K1 observer is enabled by the known GOG executable layout and text hash. It samples the mapped image sentinel, reinitialization, VSync, rate fields and two words of ambient state, client and server presence, the mm and cmod flags, player ID, pause byte and mtm field through the libTAS Lua memory API. A missing mapping is recorded. Individual reads can return zero on failure. These are samples at movie boundaries. They do not reconstruct the game RNG history, engine gates, party state, events or a full root. Other builds receive movie-only functionality. No observer writes memory.

## Paired native tools

`telos native-product /trusted/product/root ...` delegates to that checkout's Python package in a separate interpreter. Only use trusted source. It requires the matching separately built DLL and its runtime dependencies. This is a distinct native path. The local C client requires a rebuilt wire revision 3 proxy with poll schema 1. Old proxies are rejected. It defaults to capture, serial slots and fiber context, limits sub-ticks to the HOLO representation, and does not mark ordinary page captures as restore points. Native page restore is restricted to lab. The default libTAS session uses builtin DirectInput. The explicit --game-trace option enables diagnostic forwarding through the matching DLL without starting its wire server.
