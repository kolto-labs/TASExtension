# Movie evidence and recovery

This describes source behavior intended for Linux, Wine and libTAS 1.4.8. The implementation has no gameplay qualification. It keeps three separate timelines.

* The score describes intended movie input. Frame zero is idle. Spans are half-open. An impulse belongs to the first frame of the next held note. A restart row belongs to the old process. The next row projects a new epoch.
* A visit is one libTAS onFrame callback. A pause inside that callback adds no visits. Repeated and backward frame numbers retain their own rows. The onInput callback can run zero or more times per visit. Its controls are read back after the editor applies its changes. Focus and restart are input flags. Neither proves that the window lost focus or the process exited.
* A native shim gate has its own counters. Never join the gate and movie tables by matching row numbers. The shim is a separate execution path. Loading the native virtual input proxy in a managed movie would give two components control of input and time.

## Follow a correction

Use [live control](live.md) to connect. **Record tap** adds one key or button on the frontend frame that receives the command during playback. It keeps the other inputs and the following frame intact. Browser and network delay affect that frame. For an exact correction pause and seek before both presses. Record tap does not continuously record physical input.

The optional [frontend patch](../native/libtas/slot-receipts.patch) adds wheel access, checked 32-bit reads, slot receipts, child status logging and Stop take. Stock libTAS exposes fewer observations. Rebuild the entire patched frontend when upgrading from the earlier receipt-only version.

The live ledger in `slots.jsonl` binds an observed slot to its input prefix through the saved row, request generation, branch, file generation and environment hash. Only the current process can use the slot. Patched libTAS additionally checks its internal slot generation and load counter. A local inotify monitor records changes to save and temporary trees in `file-events.jsonl`. A changed generation invalidates older entries. Events are observed asynchronously. The monitor does not freeze pending writes or cover arbitrary paths, the registry or wineserver. Even a confirmed slot is experimental.

A backward seek with no available slot requests a controlled stop on the patched frontend. The supervisor keeps the same browser control directory, stages a new private game and prefix under `boots/N`, links immutable branch movies, then resumes from boot to the requested frame. Each boot needs space for another game copy. The previous process and its slots cannot be resumed. A failed load, divergence or partial stop remains a failure. Stock libTAS requires manual recovery. A deliberate Stop take leaves the movie available for replay and records a stopped session. The unplayed tail stays in the movie.

The top-level `latest-boot.json` selects the most recent completed fallback for run, judge, move, correct and import. For recovery after interruption use the actual boot directory containing the committed history. A root session's own run.json describes that boot alone.

## Read evidence

| File | Meaning |
|---|---|
| timeline.json | Version 2 score map, locations, markers, segment rates, reviewed resolutions and original movie identity. A branch still uses its original source coordinates. |
| visits.tsv | Visit, frame, item, offset, projected epoch, backward transitions, draw flag, clock and observed epoch. A dash means no source coordinate. |
| frontend.tsv | Visit, frame, branch, game PID, focus toggle, restart, wheel and known control names. A question mark means unavailable. |
| observations.tsv | Known GOG K1 fields in libtas_evidence.FIELDS order, including the image mapping flag. |
| process-visits.tsv | Frame callback ordinal, movie frame, startup ordinal and observed game PID. |
| processes.json | Launcher and game identities, exit status, focus changes, Alt+F4 edges, restart requests and gaps or failures. |
| epochs.tsv | Patched frontend's start, restart or closing, and waitpid reports. Raw statuses and monotonic timestamps are private to a launch. Wine child status does not describe every helper. |
| host.json and modules.json | Selected host facts, link inventory and hashes of sampled executable mappings. Mapping samples can miss short-lived code. Hashes are computed from backing files after exit. |
| initial-files.json and final-files.json | Staged mutable file paths, permissions, modification times and contents by digest. No open file positions or transaction rollback. |
| presentation.tsv | Decoded stream index, PTS, duration, time base, repeated content and discontinuity relative to the previous duration. Equal pixels need not be dropped frames. |

Keep private sessions private. They can contain paths, identifiers, input logs, game saves, a complete game copy and Wine data. Wine's Z drive still exposes the host. This is not a sandbox.

## Read-only signal profiles

Pass a trusted local JSON file with `--signals PATH`. Only the frontend with checked reads can supply these observations. Missing samples stay unknown. Profiles are independent of movies. Never use an address table from a different executable. The schema requires all of the following.

| Field | Value |
|---|---|
| format | stasis-signals/1 |
| game | Lowercase executable basename |
| exe_sha256 | SHA-256 of the exact executable |
| sentinel | Two integers giving an aligned address and nonzero expected unsigned word |
| fields | Object mapping a name to one through eight aligned integers. Start at the first address. For each subsequent offset, read the current pointer and add the offset. Finally read the unsigned word there. |
| events | Ordered list of rules with name, field, equals, stable and optional arg. Stable counts consecutive matching frames, from 1 to 600. |

The rule names are main_menu, area.ready, load.done, save.begin, save.done, dialog.open, dialog.close and gui.open. Each rule fires on its first confirmed frame, rearms when false and resets after a timeline discontinuity. This detects sampled predicates only. No game-specific address for a dialog, menu or trigger is implied by its name. Steam K1 and K2 have no qualified tables. Process events come from the patched frontend.

Use `telos libtas freeze route.score --events first.tas --out frozen` to match a complete linear session's observations in order. The compiler checks arguments, epoch, ordering and timeout. A reviewed exit.cancelled predicate after an Alt+F4 edge in the same process can resolve an alive expectation. Continued callbacks or lost focus alone leave cancellation unknown. Supply reviewed timings if no predicate is available. Run the frozen directory directly with `telos libtas run frozen --live --out take.tas`. Retain the original observation source.

## Compare and review

These are future operator commands. They launch software or consume evidence. No run is implied by this document.

```sh
telos libtas judge take.tas --out comparison
telos libtas review comparison/first.tas --out route.tasroute
telos libtas clip comparison/first.tas --begin 10 --end 22 --out segment.mp4
telos libtas runner-review comparison --out worksheet.json
telos libtas runner-review comparison --observations worksheet.json --out reviewed.json
```

The judge requests two new non-interactive captures of the selected movie. Supply the original --signals profile if used. The comparison retains failure details and separate results for frontend input, timing, sampled words, event history, final save contents, sampled modules, decoded video and audio. Frame hashes include timing. Partial coverage returns a nonzero status. Volatile prefix registry bytes can prevent comparison. Full and masked roots, game input consumption and independent adjudication remain unavailable. A successful comparison establishes agreement of the listed observations only.

Import a .tasroute into Stasis for read-only local video and input review. The viewer reads blocks of 256 rows and caches up to four. It uses movie-clock alignment, which can be inexact. Keep .ltm for editing. The .tasview option remains for the short editable roll. MP4 clips omit session files and container metadata. Check what is visible and audible before sharing.

For runner review, keep only observed routes on the worksheet. Fill in the reviewer, inclusive frame bounds, expected and actual behavior and pass, fail or inconclusive. The second command binds those statements to the comparison and both captures. It cannot authenticate authorship.

For overlay inference, create one decision per edges.jsonl row, in order. For example, `{"original":1,"frame":1,"note":"."}` chooses idle at the first observed frame. Use only controls in the calibrated layout. Run `telos libtas review-draft transcription --decisions decisions.jsonl --reviewer NAME --out accepted`. Keep reviewed.score beside review.json. Human review cannot reconstruct hidden input.

## Native-only paths

The paired C proxy requires wire revision 3 with poll_schema 1. M1 uses the journal-only ring and M2 requests pages. The DirectInput poll tuple records sub-tick count, device, method, flags, record count, output bytes and BLAKE2s-128 of the returned bytes. Devices 1 and 2 are keyboard and mouse. Methods 0, 1 and 2 are immediate state, buffered data and a null-buffer call. Poll loss invalidates the recording. The native shim supports 32 gate watches of up to 64 bytes with change, eq:hex and ne:hex. Watch hits can end a step early. A registered watch enables watch.hit reporting. Other subscribable topics are tick, journal, event, log and desync. Only load.done is currently a native wait predicate.

The bundled SimGame has a separate file protocol. For example, `telos simgame-files --ticks 2000 --restore 600 300 --out sim` requests a simulator continuation. The adapter pairs roots with stats and preserves failure status. It has no game input channel and cannot qualify a game.

Hands-off runs use wall time, a separate loader trace and PNG snapshots at score markers. The bundle requires marker evidence, a Wine builtin dinput8 load and no recognized instrumentation modules. The log is incomplete until process exit and name filtering cannot establish module integrity. Manual review remains mandatory and the movie judge does not accept these bundles.

## Extended observation profiles

For profiles with reviewed object layouts, optional `object_tables` is an array of mappings. Each has a name, a base pointer chain, a byte stride, a count and a members mapping from member name to an offset chain. Slot i expands to the base chain followed by i times stride followed by the member offsets. The generated field name is `name.i.member` starting at zero. These fields count toward the limit of 128 fields and eight chain elements. Each slot holds a pointer. The optional `nullable` list names additional fields where a null intermediate pointer means absent (`-`). Failed reads still produce `?`. A final scalar zero remains a value.

The optional `digest_bytes` mapping selects named fields, including expanded names. At each final address the observer hashes that many bytes instead of reading a scalar word. Up to 32 ranges, 1 MiB per range and 4 MiB total are allowed. Digest fields cannot supply numeric event predicates. Use reviewed ranges, as padding, pointers and allocator content can vary between launches. Profile identity covers the normalized expansion. A profile supplies observations only and grants no hook or write permissions.

Use `--media-trace` on a managed movie run and its judge for the same guest-library frame observations used by [machine mode](machine.md). Rebuild the frontend and injected libraries together from the patched tree. mixed.tsv records draw status, dimensions, pixel digest and size, sample rate, channel count, bit depth, sample count, PCM digest and size. Capture hashes from the encoded media remain a separate comparison. K1 engine observations add raw player position and orientation bits, area, CRT and ambient random state and worker scheduling evidence. The first reported difference identifies a sampled field. No game input consumption or determinism tier follows automatically from a matching comparison.
