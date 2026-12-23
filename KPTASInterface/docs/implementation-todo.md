# KotOR TAS implementation TODO

[Audit and findings F1–F9](conformance.md) · [Configuration coverage](configuration-audit.md) · [Contract](design/contract.md)

This queue starts from f0b28e4. All boxes are open. A box means the complete outcome is outstanding even when parts exist. P0–P3 are recommended engineering order. M0–M5 are the original evidence gates. Keep separate status for **source integrated**, **observed on a pinned build**, and **independently reproduced**. No runtime work was performed for this audit.

## Source progress after the audit

See [live editing and limitations](live.md). The original audit describes f0b28e4. The following changes are source work only. Boxes below represent complete outcomes, including evidence where required.

See [movie evidence and recovery](movie-evidence.md) for the managed workflow. The table records source changes and the remaining limits for each item. All runtime, build and runner checks are deferred.


The active hands-off backend does not yet pair the preserved runtime/module attestation and focus checks with its input path. Its capability and the current tier assessor therefore cap hands-off recordings at lab, including older recordings assessed by this version. Their bytes and existing receipts are unchanged. Revisit the cap only after the evidence and its verification are integrated.

The active legacy shim client now requires an explicit lab tier before writing a native restore set or restoring a file tree. The corresponding legacy C source restricts the restore verb to lab because this path does not implement recorded-root admission. Existing DLLs have not been rebuilt and external clients are not protected by the Python guard. Before tier lock, the capability object describes the shim’s raw abilities. After lock, the active client and supervisor hide native restore, hybrid and semantic seeks outside lab. The current assessor caps historical shim bundles containing restore operations at lab because it cannot establish their root admission. Historical bundle bytes and receipts are unchanged.

| Item | Source in this branch | Remaining limit |
|---|---|---|
| 01 | Separate paired product launcher, wire v3 and poll schema identity, M1 and M2 clients. | Other product revisions require their own checkout and DLL. |
| 02 | libTAS owns movie, time and slots. Supervisor owns evidence and branch edits. Hands-off is separate. | No game tier qualification. |
| 03 | Versioned score spans, visit numbers, frontend observations, branch IDs, projected epochs and media index. | No exact gate, poll and PTS join. |
| 04 | Both milestone clients negotiate before start, M1 drains a journal ring. | Staged file admission added below. Capability parity remains open. |
| 05 | Shared M1 input conversion, tick and digest checks, bounded native poll sequence with loss rejection. | K1 diagnostic mode joins reads to observed visits. Exact consumption remains open. |
| 06 | Unknown input digest remains absent. Restore batches are separate and waits reject unsupported signals. | Batch summaries now have per-tick verb masks in the native side logs. Fault-path evidence is pending. |
| 07 | Movie requested, resolved and applied settings and source provenance. | Null means application unknown. Native settings coverage remains partial. |
| 08 | SimGame file adapter handles plan, root, stats and continuation identity. | Simulator only. No shim wire emulation. |
| 09 | CPU, environment, mappings, module samples, prefix, game and file manifests. | No complete dependency or driver census. |
| 10 | Local and HTTPS controller including Stop take, Record tap and boot fallback. | Machine mode adds sustained recording and sampled screen previews. Continuous high-rate video remains open. |
| 11 | Key and button state, pointer, wheel, input readback and focus flag journal. | No general transforms, live focus editing or full game-side consumption. |
| 12 | Frozen directories run directly, with source spans and ordered event resolution. | Save-start orchestration and arbitrary score verbs. |
| 13 | Frontend patch logs child start, restart and wait status. Scripted restart rows remain explicit. | No reliable cancellation classification or arbitrary Alt+F4 recovery. |
| 14 | Slot ledger, prefix checks, generation invalidation and fresh replay when no compatible slot exists. | File monitor races and external resources preclude full eligibility. |
| 15 | Single-frame, range, undo, redo and live tap workflow. | Real missed-Enter demonstration and sustained punch-in. |
| 16 | Committed immutable movies, prefix lineage comparison, recovery and linked history across boots. | Boot interruption and power loss qualification. |
| 17 | Chunked long-route import for review and indexed live windows. | Full movie recompression on edits remains. |
| 18 | Separate native ordered device reads and movie input visits. | K1 trace now links engine gates to visits. Blocking intervals still need characterization. |
| 19 | Profile-defined event predicates with debounce, ordered session resolution and process events. | Validated predicates for individual builds, blocking loads and event-relative UI. |
| 20 | Existing virtual clock and slot scheduling, feature refusals and wait diagnostics. | Complete clock-provider, timer, TLS and worker coverage. |
| 21 | Field-specific comparison, optional read-only chains, nearby milestones and score location. | Full party, RNG, animation and engine state. |
| 22 | Bounded native watches, hit holds, subscriptions, error pushes and unsupported replies. | Broader events, snapshots, HUD, file operations and semantic coverage. |
| 23 | Restore page preflight and full registered-region sweep at keyframes. | Excluded memory and external process state. |
| 24 | File generations, rename cookies, metadata snapshots and clean-boot boundary. | Open file and registry restoration and pending I/O. |
| 25 | Separate restore transaction flag, digest checks and audit before keyframe close. | Recovery and budget behavior under fault and pressure. |
| 26 | Two-pass page admission, rehash and halt on failed restore in lab. | Full resource admission and game continuation. |
| 27 | Encoded audio and video evidence with file boundaries. | GL, Miles and Bink state reconciliation remains open. |
| 28 | Two clean capture launches, lineage and environment checks, per-stream comparisons and retained failures. | Independent game roots, complete module proof and qualified masks. |
| 29 | Separate Wine loader trace, builtin selection and marker image hashes. | Complete clean module identity and manual review. |
| 30 | OSD, timing index, duplicate image and discontinuity counts, route viewer and MP4 clips. | Exact video alignment, correction take recording and review. |
| 31 | Runner worksheets and capture-bound review records for eight scenarios. | Real runner observations and reusable route inputs. |
| 32 | Host census and profile comparison. | Cross-machine qualification, Windows delivery and reference math. |
| 33 | Exact executable and sentinel admission for custom observer profiles. | Independent Steam and K2 layouts, bindings, hook tables and coexistence. |
| 34 | Overlay provenance, timing, candidate intervals and per-edge review decisions. | Actual footage review. Optional search remains deferred. |

### Whole-guest and game observation update

These updates extend the item-by-item record above. See [machine setup and restore semantics](machine.md). No builds, game sessions, comparative runs or runner reviews were performed in this pass.

| Items | Implemented in source | Still open |
|---|---|---|
| 01–08 | Both native clients admit staged file hashes and compare loaded runtime identities. The server advertises restore only in lab and emits a per-tick verb mask in each tick push. Optional K1 instrumentation joins poll serial, device, timing, engine gate and frontend visit. | Native fault-path evidence, capability and option parity, independent integration receipts and exact input-to-poll causality. |
| 09–13 | Host display, keyboard, GLX and pointer census. Optional authenticated guest screenshots, persistent key and button overrides, movie row acknowledgements. | Continuous pointer recording, focus and physical input transforms, launch from arbitrary save, Alt+F4 recovery and general cross-process editing. |
| 14–17 | Whole guest slots, pre-input prefix checks, challenge on restore, retained first checkpoint, disk-backed continuation data, SQLite visits, reopening sealed sessions and batched sustained edits. | Power-loss recovery of in-flight takes, chunked movie rewrites and 60 fps workflow demonstration. |
| 18–22 | Diagnostic loop, update, module, RNG and clock observations, real Wine device read digests, per-visit comparison and profiled game event waits with offsets. | Dynamic providers, deterministic worker and TLS behavior, validated per-game predicates, full semantic state and native operations. |
| 23–27 | QEMU internal checkpoints capture the private software machine around Wine. The host rejects missing receipts, incompatible inputs, incomplete observations and replay differences. | Full resource and continuation evidence, independent memory roots, graphics and audio fidelity, and native page and handle restoration outside the VM. |
| 28–30 | Two-run comparison includes optional game activity and ordered polls. Machine controller shows sampled guest output and retains visit history. | Independent qualification, complete hands-off census, aligned capture and correction video. |
| 31–34 | Machine mode admits hash-pinned image ranges and named signals for additional builds. Host census records more display and CPU facts. | Real fixtures, Steam and K2 tables, reference math and Windows portability, runner feedback and review of actual footage. |

### Protocol 2 source update

The entries below supersede earlier limits only for the paths named. No builds, tests, game sessions or independent reviews were run. [Machine setup](machine.md) covers guest migration and [profile details](movie-evidence.md) describe read coverage.

| Items | Added in source | Remaining work |
|---|---|---|
| 01–08 | Instrumented K1 worker mode is explicit and pinned. Separate machine protocol version, media replies, game trace layout and failed-install handling. | Native wire and configuration parity, actual poll causality, fault and tier evidence. |
| 09–17 | Focus edges, sustained pointer deltas or positions, per-row recording receipts and read-only recovery of an interrupted take. | Arbitrary save starts, restart decisions across processes, physical input transforms, long-movie storage scaling and demonstrated 60 fps correction. |
| 18–22 | Ordered grants and waits for imported worker APIs, park and CRT state digest, player area, position, orientation and random state. Optional object arrays and digest ranges. | Wine and other DLL scheduling, untracked waits and clocks, calibrated party, NPC, inventory, combat and GUI layouts, validated events and native verb parity. |
| 23–27 | Stopped-machine physical RAM, register and display audit. Fresh game and libTAS buffer reads on restore. Mixed PCM and pre-HUD image digests on subsequent frames. | Independent proof of device and file restoration, full native page and handle coverage, decoder and GL object lifetimes, HOLO parity. |
| 28–30 | Field-level comparisons and verified PCM transport to optional host playback. | Independent game runs, hands-off qualification and synchronized review footage of the corrected route. |
| 31–34 | Profile-specific object layouts and exact guest protocol admission. | Real runner fixtures, platform and build qualification, Steam K1 and K2 tables, reviewed transcriptions. |

### Process boundaries and correction

Source work for 03, 06, 12–16, 19, 24, 26 and 28 adds per-visit process attribution, positive cancellation predicates, scripted virtio restarts, an inter-process file manifest, early clean exit recovery and a completion receipt after the guest journal closes. See [process boundaries](machine.md#process-boundaries). The process log covers the launcher child. Wine helpers, unprompted crashes, title-specific cancellation predicates, arbitrary save starts and measured restart behavior remain open. No acceptance gates were run.

## P0 · Establish one execution path and remove misleading success signals

- [ ] **01 · Select the integration baseline.** Inventory available native revisions and pair each client with its actual wire server and build. Reuse compatible fixes before editing legacy C. Document which artifacts ship and resolve the language and directory differences from D7. Keep unsupported pairs from negotiating successfully.
- [ ] **02 · Define libTAS ownership (F1, R7).** Keep libTAS responsible for Wine movie input, time, frame advance and process slots. Give the external supervisor ownership of the score, process epochs, edits and evidence. Specify what a read-only game observer can see. Distinguish movie-only, instrumented, lab and hands-off guarantees. Publish any contract change required for libTAS instrumentation. Never silently upgrade a movie receipt to TAS.
- [ ] **03 · Define the timeline (R1–R4).** Version the mapping between score source, note offset, branch, process epoch, movie frame, engine gate, sub-tick, input poll, video frame and presentation timestamp. Specify blank frame zero, input sampling edge, variable Hz, repeated frames, pauses, restart and restore. Preserve missing and multiple observations explicitly.
- [ ] **04 · Fix negotiation and pre-start order (F3, F7).** Use one schema for capability names, binary identity, supported profile, clock fields and units, ring capacity, capture and errors. Require successful hello, tier lock, consistent early clock, pinned initial files, ring and requested capture before start on the shim path. Refuse incomplete startup and unsupported operations. Make CLI and milestone tools use that same path.
- [ ] **05 · Fix input and journal transport (F2, F4, F5).** Specify one device payload for step and wait, hold and impulse semantics, explicit release, events as typed objects, actual waited count, canonical journal fields, digest algorithms and widths. Preserve per-tick counts and actual staged device bytes through batch and ring. Reject malformed or missing observations. Never fill a missing game digest from a requested note.
- [ ] **06 · Stop overstating restore and tier (F6, F8, F9).** Default to ineligible with an explicit reason until all checks pass. Preserve every verb bit through the next committed tick, including restore, wait, read and write. Remove fabricated wait events and treat timeout, refusal, unknown and transport failure distinctly. Do not seal if required evidence cannot be committed.
- [ ] **07 · Make configuration truthful (§11).** For each [setting](configuration-audit.md), report requested, resolved and applied values with source and backend. Reject explicit settings the selected path cannot honor. Reconcile 8 vs 16 slots, arena placement, guard settings, mode defaults and the 100,000 sub-tick ceiling versus u16 storage. Never let an unapplied profile suppress host differences.
- [ ] **08 · Reconcile the development harness (D11).** Connect SimGame to the same protocol and state producers or supply an explicit adapter with accurate capabilities. Preserve distinct executable and simulation identities. Keep simulator receipts out of game judging.

**First integration dependency.** Complete 01–03 before tying game observations to movie input. Complete 04–08 before treating a native receipt as supporting evidence. A missing capability should still permit clearly labeled movie-only authoring where safe.

## P1 · Make the routine editable while KotOR is running

- [ ] **09 · Pin and isolate a reference launch.** Start with K1 GOG 1.03 under Linux/Wine. Record executable and text hashes, dependencies, data files, INI, keymap, display, driver, architecture, Wine and wineserver, initialized prefix, libTAS build, Lua and movie settings. Protect originals, audit mapped drives and links, constrain generated files and separate direct-launch guarantees. Record actual loaded modules and tool failures. (O1, O13)
- [ ] **10 · Connect the prototype controls to the managed session.** Provide an authenticated local controller with play, pause, frame advance, record, stop, seek, branch and edit. Use explicit state acknowledgements, operation IDs and reconnect handling. Reflect actual game progress in the editor. Distinguish live, recorded and simulated data in every pane.
- [ ] **11 · Preserve full controls (R1).** Support the game's bindings, multiple held keys, modifier chords, repeated taps, all used mouse buttons, wheel, absolute and relative movement, pointer transforms, focus and release. Show capacity errors. Keep hotkeys separate from gameplay. Store the requested, emitted and game-observed input when available.
- [ ] **12 · Resolve a score into a reproducible movie (R4).** Retain source spans, markers, segments, per-frame rate changes, save starts, syncs, expectations, timeouts and branches. Store which event resolved a wait and freeze its resulting inputs for fresh replay. Report the first unsupported instruction. Preserve human authorship and input provenance.
- [ ] **13 · Supervise Alt+F4 and relaunch (R2).** Distinguish a chord, lost focus, a cancelled exit, confirmed process death and failure. Keep the controller running. Record exit status, save tree, next cursor, new epoch and timing. Resume only at the scripted boundary. Invalidate slots from earlier processes.
- [ ] **14 · Track confirmed checkpoints (F8).** Store slot generation, save acknowledgement, epoch, eligible frame, phase, environment pin, input-prefix identity, file generation and resource restrictions. Handle overwrite, missing callback and refused load. Prevent loads after a relevant edit. Fall back to an earlier valid anchor or clean replay with the reason visible.
- [ ] **15 · Implement the missed-Enter workflow (discussion 549, 654–665).** While playing, pause on demand, rewind before the mistake, move or remove only Enter, insert the corrected press and release, and continue without periodic pauses. Preserve every unrelated key, pointer delta, wheel impulse and future rate. Allow undo, redo and switching between the original and corrected branches. Generalize to range edits and live punch-in.
- [ ] **16 · Persist corrected branches.** Keep immutable parents, fork coordinate, input prefix, original and corrected movies, edit history, save generations and status. Invalidate later checkpoints and stale review frames. Commit atomically. Recover after interruption. Require a clean replay from the pinned origin before calling the corrected run reproducible.
- [ ] **17 · Support a full route.** Replace whole-file expansion with indexed chunks, virtualize the timeline and cache review frames. Resolve browser and CLI length, frame-rate and input limits. Keep native movie data lossless across import/export, including unrecognized fields, or refuse unsafe round trips.

## P1 · Establish game-level determinism alongside authoring

- [ ] **18 · Map actual input opportunities (R3, R5).** Identify the loop gate, render boundaries, sub-ticks and input polls through blocking loads, repeated renders and skipped presents. Identify intervals with no callback. Preserve in-game save/load, AMG, teleport, buffering, targeting and hotshot mechanics. Specify what is achievable with the libTAS controller alone. (O5–O7)
- [ ] **19 · Implement the event family.** Detect menu ready, save start/end, load completion, area ready, dialog open/close, GUI panels and process exit. Include arguments, ordering, debounce, bounded waits and exact timeout results. Offer event-relative editing and compare recorded milestones in fixed playback. (O10)
- [ ] **20 · Reconcile clocks and workers.** Trace QPC, QPF, uptime, real time, CRT startup, direct reads, waits and provider lookups. Specify rate change rounding, wraparound, message-only passes, budgets, spin guards and V-Sync. Establish lock-safe worker parking, ordered slots, virtual IDs, TLS, timers, synchronization and hang reports. Keep five-timer fixed mode lab-only. (O4, O7, O9, O12, O15, O19)
- [ ] **21 · Record gameplay divergence (R6).** Journal actual inputs, pass and sub-tick work, message history, module, party, NPCs, equipment, stats, animations, raw position/angle bits, RNG seeds, calls, draws and ambient state without manipulating outcomes. Distinguish DLZ position from d20 outcomes. Report the first differing field, frame, tick, source note and nearby events. (O8, O18)
- [ ] **22 · Finish protocol coverage (§10).** Supply or refuse os_event, snap, semantic.apply, watch, watch.rm, files, frame and hud. Complete gate, verify, semantic.read, subscriptions and event/watch/log/desync pushes. Enforce message bounds, state machine, operation bits and tier restrictions on both sides. Preserve the distinction between observer and control channels.

## P2 · Make restoration and verification trustworthy

- [ ] **23 · Complete memory and process coverage.** Version the build layout, heaps, write-watch fallback, dirty-image sections, stacks, register contexts, SEH, page protections, kernel writes, virtual handles, named objects, registry and worker state. Track unknown external pointers. Classify every excluded range and unsafe tick. (O2–O4, O11, O18–O19)
- [ ] **24 · Restore the file world.** Capture initial and changed save, temporary, current game and game-in-progress trees with timestamps, positions, creation, deletion, renames and pending I/O. Reconcile files and open objects before resuming. Treat unsupported external writes as a replay boundary. Include Wine server and child-process dependencies in eligibility.
- [ ] **25 · Complete the HOLO pipeline (sections 8–9).** Align wrap encoding, versioned flags, backpressure and record lag. Persist every tick's journal, deltas and root. Request independent sweeps at keyframes. Reconcile seal and post-seal receipt rules. Preserve recovery through torn appends, stale indices, parent loss and budget pressure. Label evicted or digest-only ticks accurately.
- [ ] **26 · Implement admission and continuation (§5).** Choose an eligible same-epoch state with identical prehistory. Validate every module and resource before modifying state. Restore or explicitly refuse, rehash, run continuation checks, compare against the appropriate branch and return to target. Halt on partial application. Record attempted modes, reasons, verified level, actual destination and fallback. Keep semantic writes lab-only.
- [ ] **27 · Complete media state (M4).** Reconcile GL contexts, names, object generations, buffer contents, mapped objects, retire lists, queries and readbacks. Preserve Miles sample positions, stream status, callbacks, provider workers and Bink timing. Keep a replay-only boundary where exact recovery is unavailable.
- [ ] **28 · Build the independent judge (§4).** Recompile the canonical score or replay the frozen movie in a clean process. Verify lineage, fresh files, environment, active modules, runtime tier and operation history. Check every required game sample. Report journal, masked root, full root and pixel equality separately. Retain failures. Demand explicit mask qualification and an independent review receipt.
- [ ] **29 · Separate hands-off evidence (M5).** Require builtin DLL identity, clean modules, wall time, OS-only input, observed sync images and manual review. Keep its best-effort outcome separate from libTAS and from any community ruling.
- [ ] **30 · Ship reviewable evidence.** Render runtime tier, tick or explicitly labeled movie frame, input, branch and rewind status on capture without obscuring gameplay. Keep both the interactive correction take and a clean linear replay. Index timestamps and duplicate/dropped frames, include audio, support independent inspection and export shareable clips without game files, private paths or saves.

## P3 · Broaden coverage after the reference workflow

- [ ] **31 · Plan runner-reviewed fixtures.** Start with menu input and the missed Enter. Add a short Swoop or fighter sequence, a runner-confirmed save/load trick, a module transition and a DLZ setup. Have a runner confirm expected behavior before treating a smooth clip as route success. Expand toward Any% and longer routes.
- [ ] **32 · Qualify portability (§7).** Finish the CPU, GL, host-input and reference-math census. Pin effective window geometry and virtual host facts. Serve only supported profiles. Document Linux dependencies, recovery and reproducible packaging. Define the Windows target separately from the Wine controller. (O12–O14)
- [ ] **33 · Expand build support.** Maintain independent hash, hook, keymap, module and compatibility tables for Steam K1 and K2. Revisit optional Phasor coexistence in lab. No compatibility promotion from filename alone. (O16–O17)
- [ ] **34 · Optional video-assisted transcription.** Preserve source identity, presentation times, overlay layout, confidence per inferred edge and an editable uncertainty range. Require manual review. Never infer hidden pointer motion or label a transcription as the original movie. Headless route search is also optional and should keep separate provenance.

## Later acceptance work · deferred

Apply the contract's PySim → SimGame → game order for applicable checks. Simulator results cannot substitute for the real-game stage. Keep receipts with build, source revision, tool versions, settings, route, scope and failure details. See [milestones and all open questions](conformance.md).

- [ ] **M0** · Obtain all three ordered probe receipts on SimGame and K1 GOG 1.03, including previously open cases.
- [ ] **M1** · Two fresh boots, same pin, menu, pinned save, 3,600 gameplay ticks and a transition. Require byte-identical journals with no restore points under the specified exclusions.
- [ ] **M2** · Repeat with every tick captured. Resolve every map, match incremental and full sweeps, record cost and report cross-launch root differences.
- [ ] **M3** · Compare at least 100 same-session restores including a load, for up to 600 ticks each, using journal and full root at every tick. Require first-field halt on a deliberate fault and receipt ranges.
- [ ] **M4** · Include voiced dialog and a movie, restore through voice, and report no-op restore render equality and pixel status.
- [ ] **M5** · Inspect every frame for runtime tier and tick. Collect a separate hands-off receipt with builtin module proof and sync hashes.
- [ ] **Movie workflow** · Demonstrate 09–17 on a pinned KotOR build, including uninterrupted 60 fps presentation outside intentional controls, a missed input corrected during playback, a load, cancellation and exit/restart, a recovered branch and clean independent replay. Compare actual game observations and the final file tree. Explicitly record unavailable observations.
- [ ] **Portable exit** · After M4 and the census, require matching journals on a second Wine machine and Windows before claiming portable determinism.
