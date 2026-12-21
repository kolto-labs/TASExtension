# KotOR TAS implementation audit

**Verdict — partial implementation.** At [f0b28e4](https://github.com/kolto-labs/TASExtension/tree/f0b28e4cc66c8b27ae5d51dae675ffe304640ebf) the project can describe a human-authored input movie and contains code to operate libTAS. It cannot establish that a corrected KotOR run reaches the same engine states, restores all game-visible state, or satisfies the publication rules.

This is a source review. No tests, probes, game launches or new measurements were performed. The supplied specification matches [contract v1](design/contract.md) byte for byte (SHA-256 `6e340be62403852362f09e5b0e4cc6187532becf64b40bb1082e89ab5b2236b8`). Section and line references below refer to that file. Discussion numbers refer to lines in the supplied Discord transcript. Section 14 reconciles the two. The implementation target includes real libTAS under Wine. Advice, anecdotes and release claims in the discussion do not constitute acceptance evidence.

[Prioritized TODO list](implementation-todo.md) · [Configuration inventory](configuration-audit.md) · [Movie workflow](libtas.md)

**Scope.** This audit follows the source on the feature branch. Separate snapshots, historical builds and pilot results do not confer capabilities on this revision. The strongest source support is for the score, movie conversion and HOLO storage. The most consequential gaps are at the interfaces between components.

**How to read this alongside the contract**

- Sections 1–4 cover D1–D12, C1–C13, engine assumptions, units, tiers and operation accounting.
- Sections 5–7 cover time, seek, the native implementation and portability.
- Sections 8–11 cover data formats, transport, all 26 wire verbs, the backends and 177 configuration entries across 29 tables.
- Sections 12–13 cover every milestone and O1–O19. Section 14 covers the seven explicit Discord requirements, the missed-Enter example and the browser workflow.

## What exists on each path

| Path | Actual unit and artifact | What the code can establish |
|---|---|---|
| [Score compiler](../kptas/score/compile.py) → [supervisor](../kptas/supervisor.py) → [shim client](../kptas/backend/shim.py) → [C shim](../native/shim/src/wire.c) | WinMain gate and intended `.holo` bundle | There is substantial game-specific work. Protocol mismatches below block a reliable end-to-end claim. |
| [CLI](../kptas/telos/cli.py#L208) → [movie conversion](../kptas/libtas.py) → [libTAS session](../kptas/libtas_session.py#L408) | libTAS frame, `.ltm` and `.tas/` directory | Private staging, clock and movie settings, frontend callbacks, slot commands, corrected input files, capture and timing comparison. No game memory or engine event channel. |
| [Browser](../../demo/public/js/app.js) | Stand-in tick, editable score and optional recorded video | Editing, independent simulator state and local review. A recorded image cannot tell the editor whether KotOR accepted an input. |
| [PySim](../kptas/backend/pysim.py) and [SimGame](../native/simgame/simgame.c) | Simulated ticks and native state engine exercises | Useful for development. Neither can qualify a KotOR run. |

**Reading the findings.** *Present* means the implementation is visible at the stated layer. *Partial* covers incomplete behavior or integration. *Mismatch* means two components or the contract disagree. *Missing* means no implementation was identified in this revision on that path. *Open* requires independent evidence. None of these labels means runtime acceptance.

## Critical findings before feature work

| ID | Evidence in this revision | Consequence |
|---|---|---|
| F1 | [CLI 208–216](../kptas/telos/cli.py#L208), [factory](../kptas/backend/__init__.py#L15), [environment](../kptas/libtas_session.py#L79) and [session 423–433](../kptas/libtas_session.py#L423) | libTAS dispatches outside the Backend protocol, removes shim environment variables, selects Wine builtin dinput8 and refuses an installed proxy. The two routes do not share a game clock, state, journal or judge. |
| F2 | [Python 427–435](../kptas/backend/shim.py#L427) sends keys inside `note`. [C 263–301](../native/shim/src/wire.c#L263) reads top-level fields and a string note. [C 500–505](../native/shim/src/wire.c#L500) clears input while parsing each step. | Normal shim step/wait requests can deliver an empty input set while Python records the requested note. A previous standalone input request does not cure that. The standalone [M1 tool](../native/tools/kptas_m1.py#L176) sends a different shape. |
| F3 | [Supervisor 437–455](../kptas/supervisor.py#L437) calls start. [Client 387–392](../kptas/backend/shim.py#L387) attaches the ring but never invokes its capture method there. [Native state 16, 125–126](../native/shim/src/state.c#L125) defaults off until [capture](../native/shim/src/wire.c#L556). | The ordinary start path misses the pre-start capture request. After start the server rejects it. The M2 driver has its own setup. |
| F4 | [Native report 160–180](../native/shim/src/wire.c#L160) emits a 16-byte journal digest, string events and reason 1 even when restorable. [Decoder](../kptas/types.py#L1158) expects event objects. [Sink](../kptas/supervisor.py#L320) can forward that short digest into [32-byte validation](../kptas/types.py#L771). | Without a ring journal the first HOLO tick can fail validation. A load event can fail decoding. These are independent of input delivery. |
| F5 | [Native journal 146–183](../native/shim/src/journal.c#L146) emits `sp`, `st` and `in` with a 16-byte input hash. [Python 369–378](../kptas/supervisor.py#L369) looks for `server_passes`, `subticks` and `input`. | Earlier ticks of a batch can inherit default counts. The fallback hashes a score description instead of the staged device frame. HOLD and first divergence can be wrong. |
| F6 | [Capture 365](../native/state/kst_capture.c#L365) marks every ordinary close as a restore point. [Restore 200–248](../native/shim/src/state.c#L200) reconciles handles and memory. [File handles](../native/shim/src/vhandle.c#L1) reopen by path. | Page consistency alone does not establish that file contents, GL, audio, pending work and loaded modules are safe. The restore-point flag overstates coverage. |
| F7 | [Clock environment 73–79](../kptas/supervisor.py#L73), [client 373–385](../kptas/backend/shim.py#L373), [parser 31–51](../native/shim/src/clock.c#L31) and [wire 440–450](../native/shim/src/wire.c#L440) | Python uses `initial_realtime` and C expects `initial_ft`. A custom origin can be ignored and the native consistency check can still pass using its default. |
| F8 | [libTAS 167–245](../kptas/libtas_session.py#L167), [rewind 354–379](../kptas/libtas.py#L354) and [completion 530–559](../kptas/libtas_session.py#L530) | Rewind evidence is the frontend returning to a frame. A retime receipt reads back the key in the same input callback. Neither checks that KotOR consumed it or that continuing from the restore reproduces gameplay. |
| F9 | [Hands-off wait 257–266](../kptas/backend/handsoff.py#L257) emits the requested event after waiting the timeout. [Judge 238–349](../kptas/tier/policy.py#L238) lacks the required live module and video review checks. | A timed delay can look like an observed engine event. Best-effort receipts should never imply unassisted eligibility. |

## 1. Decisions and clarifications · lines 7–36

| ID | Status | Finding |
|---|---|---|
| D1 | Present | [Packaging](../../pyproject.toml) uses the specified distribution, package, directory and CLI. |
| D2 | Partial | HOLO storage exists. F3–F6 block a complete game state per tick. A movie session stores different artifacts. |
| D3 | Partial | Three tiers exist in [types](../kptas/types.py#L90) and [policy](../kptas/tier/policy.py#L94). Movie sessions explicitly say unverified. |
| D4 | Present at format layer | Page keys, chain, CRC and codecs are implemented in `types.py` and native state code. F4 and F5 concern the data sent between layers. Python dependencies are standard library. External programs remain necessary. |
| D5 | Partial | Segment clock, virtual hooks and wall-clock backend exist. The game-specific fixed timer mode is incomplete. Movie Hz cannot define a WinMain pass. |
| D6 | Partial | Shared TOML schema exists. Many options lack an effective runtime consumer. See the configuration inventory. |
| D7 | Partial | Freestanding x86 C proxy exists. Layout and actual arena base differ. libTAS deliberately runs separately. |
| D8 | Mismatch | The absence of an RNG verb conforms. Several verbs declared by Python have no C handler. See §10. |
| D9 | Open | Milestone source exists. See §12 for the unmet evidence requirements. |
| D10 | Partial | Ordinary game inputs are retained. Repeatable save durations, late inputs during blocking work and file rollback remain open. |
| D11 | Mismatch | PySim exists. The shipped SimGame links the state core and uses a control file. The Python client expects the shim socket protocol. |
| D12 | Partial | Profiles, pins and reference math exist. The game does not receive the entire profile. |
| C1 | Partial | Loopback, port, session and early clock parameters exist. F7 affects origin delivery. |
| C2 | Mismatch | [threads.c 1–20](../native/shim/src/threads.c#L1) defers some joins until a lock-safe point or gate. This differs from blocking every ResumeThread until park. Assess the safety reason before changing it. |
| C3 | Present | [Chain construction](../kptas/types.py#L583) and [reader](../kptas/holo/journal.py#L90) cover chunk type and body after ENVP. |
| C4 | Partial | HOLO identity derives from H₀. Proving repeatable journal bytes needs game runs. A movie TSV and timing side logs have different semantics. |
| C5 | Present | [Store framing](../kptas/types.py#L653) uses CRC-32. |
| C6 | Partial | Inline journal supported. A missing capture and field-name mismatches break the intended guarantee. |
| C7 | Present at storage layer | [Bundle commit](../kptas/holo/bundle.py#L599) orders objects before TICK and has recovery machinery. Crash recovery remains unmeasured here. |
| C8 | Present at configuration layer | Compiler leaves tier and Hz unset when omitted. TAS and replay defaults exist. Effective tier depends on enforcement. |
| C9 | Missing end to end | Directory hashing and hello module lists exist. No complete live allowlist check at start and every restore was found. |
| C10 | Partial | Native journal observes a digest of the ambient RNG region. Independent reproducibility is open. No TAS RNG forcing is needed. |
| C11 | Partial | Reads exist. Native watch registration and hits are missing. |
| C12 | Present at schema layer | Revised table names are present. Hash choices are fixed and store codec options remain as specified in §11. |
| C13 | Partial | [EnvPin](../kptas/types.py#L1018) splits host and game inputs. Suppressing host facts before serving and qualifying a profile can make unequal hosts look comparable. |

## 2. Engine assumptions · lines 37–72

| Fact group | Source correspondence | Still to establish |
|---|---|---|
| WinMain, client, server, present, UpdateScreen | [Addresses](../native/shim/src/shim.h#L47) and [gate hooks](../native/shim/src/gate.c#L231) count several boundaries. | Verify one client pass, server re-entry, skipped presents, movie frames and message-only passes. A presentation callback is insufficient. |
| DirectInput, clock and worker imports | [main.c](../native/shim/src/main.c#L84) installs hooks after a K1 text check. | Coverage of late modules, dynamic APIs, startup reads and other builds. |
| QPC, GetTickCount, world timers, V-Sync, budgets | [clock.c](../native/shim/src/clock.c#L53) implements virtual time and guard logic. | 60 Hz is a model. Establish effects on AI budgets, dropped presents, speed changes and DLZ movement. The five fixed timers remain unresolved. |
| CRT draws, seeds, grass and ambient sound | [journal.c](../native/shim/src/journal.c#L120) and rand/srand detours record observations. | Separate startup seed, TLS streams, grass reseeds, ambient state and float-position effects. No independent binary reanalysis was performed. |
| Backdrop, movie, RIM, async reader, saves and loads | Slots, worker handoffs and a load-finish hook exist. | Establish every worker's park point, save boundaries, input polling inside loads and safe continuation. |
| Miles, Bink, GL, other imports and file I/O | DLL time hooks, GL names and virtual handles are visible. | Stream status, callbacks, movie timing, resource contents, writes and current positions must survive restore. |

The source chooses a loop return site. That establishes what it targets. It does not settle the disputed UpdateScreen behavior or prove that every address in the document applies to another executable.

## 3. Units and terminology · lines 73–87

A **tick** belongs to the game gate. A **sub-tick** is nested work and cannot be restored independently. An **epoch** is a process lifetime. An **input note** may span multiple ticks. A **movie frame** is a libTAS boundary. A **roll tick** is an editor row. A **video timestamp** is a media position. Record these coordinates separately with their mapping and uncertainty.

The contract's sim set, full root, masked sim root, keyframe, environment key, verb history and receipt are implemented as types. A slot number, screenshot, TSV row or decoded video hash carries none of those guarantees by itself.

## 4. Tiers and trustworthy evidence · lines 88–181

### 4.1 Tier calculation

[Policy 94–146](../kptas/tier/policy.py#L94) considers declaration, backend, module set, ancestry, tick verbs, judge key and seal. It excludes authored restore histories from publication. [Supervisor 448–453](../kptas/supervisor.py#L448) logs a lower backend ceiling and continues. An on-disk DLL inventory in [envpin 157–161](../kptas/tier/envpin.py#L157) cannot establish the actual loaded module set. The current assessment also accepts `best_effort` as a passing judge result. Keep that separate from deterministic verification. The libTAS route has no tier lock and must remain explicitly unverified.

| Tier | Expected artifact and checks | Source disposition |
|---|---|---|
| Lab | Marked HOLO with unrestricted authoring recorded | Lab controls and flags exist. Native operation accounting and semantic apply are incomplete. |
| TAS | Score and independent clean replay under an allowlisted, virtual-time input path | Restore and hybrid are authoring tools. A publishable replay must have no RESTORE or FILES_RESTORE ticks in its ancestry. The v1 module policy does not explicitly authorize libTAS as the controller. |
| Hands-off | Score, wall-clock OS input, capture and human-reviewed best-effort receipt | A distinct backend. No in-process game instrumentation allowed. F9 applies. |

The older observe, restore and author concepts correspond to replay, logged TAS authoring and lab respectively. They do not create additional tiers. A requested tier cannot override the lowest applicable ceiling.

### 4.2 Every verbclass bit

[Definitions and ceilings](../kptas/types.py#L156) match the named bits. Emission has separate gaps. In [wire.c 687–752](../native/shim/src/wire.c#L687) bits are accumulated, reset, then replaced with a fixed gate, clock and input mask. Bits set by gate commands can therefore be lost.

| Bit | Status at runtime boundary |
|---|---|
| 0 INPUT | Set on release. It does not establish delivery of the requested device state given F2. |
| 1 OS_INPUT | Present in the xdotool path. Verify provenance separately. |
| 2 GATE | Set by C. No equivalent engine gate in libTAS. |
| 3 CLOCK | Set unconditionally in the release mask. Wall mode should distinguish inactive hooks. |
| 4 WAIT | Native wait exists but the normal release mask lacks WAIT. This affects sync-only comparisons. |
| 5 CAPTURE | Some operations set it. Capture and verify need a complete accounting of each command and tick. |
| 6 READ | Memory and semantic reads set it locally. Preserve it across release. |
| 7 OS_EVENT | Hands-off operations exist. Native wire lacks the dedicated handler. A movie chord only describes keys. |
| 8 SCREEN | The hands-off frame path exists. Shim frame support is missing here. |
| 9 RESTORE | Python has a resume flag. The C success path records CAPTURE at wire.c 595. Require RESTORE at the authoritative boundary. |
| 10 FILES_RESTORE | Defined. No native file-tree rollback path identified. |
| 16 WRITE | Lab check exists. [do_memwrite](../native/shim/src/wire.c#L370) copies data without adding the required write bit. |
| 17 SEMANTIC | Python maps it. C advertises lab apply but lacks its handler. |
| 18 FIXED_CLOCK | Python classification exists. The five-timer implementation is absent. |
| 19 FILES_WRITE | Python maps post-start put. The C files verb is absent. |

### 4.3 Lock and judge

1. **Lock — partial.** [Client](../kptas/backend/shim.py#L347) checks a verb table. [Native dispatch](../native/shim/src/wire.c#L406) limits selected writes and changing a locked tier, but start lacks a mandatory completed negotiation. Require hook coverage, seed evidence, live allowed modules and an actually served profile. A failed connection can enter free operation at lines 644–649.
2. **Start save — mismatch.** [Judge wrapper](../kptas/tier/policy.py#L211) calls file put during attach, before supervisor lock and clock. The C endpoint is missing. Pin the starting tree and place it after lock and clock.
3. **Fresh replay — partial.** [Judge](../kptas/tier/policy.py#L238) recompiles the canonical score, compares selected ticks, reports divergence, checks some epoch history and writes RCPT to a child. A nonempty mask registry selects root comparison. [Comparison](../kptas/telos/textview.py#L136) can compare full roots before masked roots. Demand an explicit qualification record and name the level actually compared.
4. **Hands-off — partial.** xdotool and x11grab exist. Verify actual loaded modules, builtin dinput8, executable identity, exclusive input source, observed sync images and human review. F9 prevents treating current waits as proof.
5. **Movie comparison — separate.** [checked_capture and compare_runs](../kptas/libtas_session.py#L341) check finished linear sessions, unchanged files, equal pins and movie hashes, then compare timing rows and FFmpeg framehash lines. A manifest can be edited alongside its files. Media hashes cover decoded output, and the first differing text line can be metadata. This is a diagnostic, not an independent judge.

## 5. Seeking, ticks and time · lines 182–254

### 5.1 Seek modes

| Mode | Present | Missing or uncertain |
|---|---|---|
| Replay | [Reboot and replay](../kptas/holo/seek.py#L226) or continue a suitable live origin. Movie sessions support fresh playback and a pause frame. | Latest eligible save on ancestry, verified epoch-start file tree, complete present-skip policy and evidence for masked roots. |
| Restore | [Write-set construction](../kptas/holo/seek.py#L238), [native page application](../native/state/kst_restore.c#L33), rehash and [canary logic](../kptas/holo/seek.py#L437). libTAS has process-local slots. | Admission across all resource classes, same-epoch proof, restored journal and continuation equivalence. A slot return cannot certify a page root. |
| Hybrid | [Anchor and drive](../kptas/holo/seek.py#L375) in the Python planner. | Native capability negotiation, verified anchors, safe file reset on epoch change, and recovery when a slot or its prefix is invalid. |
| Semantic | [Lab-only planner](../kptas/holo/seek.py#L420), simulated backend support. | Native semantic.apply absent. Never silently substitute it for restore. |

[Fallback and receipt code](../kptas/holo/seek.py#L471) has finite attempts, mismatch reporting and a receipt. Append failures are logged, so a successful positioning operation can lack its required record. The code should propagate that evidence failure. The movie runner has no unified fallback planner, slot provenance ledger or continuation canary.

### 5.2 Tick identity

[Gate 231–277](../native/shim/src/gate.c#L231) guards by return site, UpdateScreen depth, main thread, active slot and re-entry. It counts passes, tracks synthetic messages and increments on release. [Sink 275–333](../kptas/supervisor.py#L275) derives HOLD. Confirm the one-client invariant, preserve every sub-tick and enforce a stop when the configured ceiling is reached. The spec permits 100,000 sub-ticks while TICK stores a u16. Define earlier refusal or a new version before overflow.

### 5.3 Gate sequence

| Step | Source-level finding |
|---|---|
| 1. Drain and classify messages | [msg.c](../native/shim/src/msg.c#L1) interposes the window procedure. It explicitly logs external arrivals outside the semantic journal. Preserve a separate audit stream for wall-time-dependent data. |
| 2. Admit a restore point | **Missing.** F6 applies. Reject mapped buffers, in-flight I/O, unsafe scheduling, untrusted modules and incomplete resources. |
| 3. Drain commands | A gate loop exists. The actual hook journals and captures before servicing held commands. Document which tick owns each mutation. |
| 4. Capture | [Wire gate](../native/shim/src/wire.c#L676) builds the journal then conditionally captures. F3 prevents ordinary automatic startup. |
| 5. Restore | Requests apply at the held gate. Recheck resource eligibility before writing and halt on partial failure. |
| 6. Clock | The gate advances V on release. Native input staging computes next time separately. Verify identical segment rounding. |
| 7. Input | [dinput.c](../native/shim/src/dinput.c) supplies virtual devices, buffered changes and cursor staging. F2 and missing message handling can suppress intended inputs. |
| 8. Dispatch | Synthetic peek handling exists. Confirm matching GetMessage behavior, focus, close, Alt+F4 and no extra tick on a dispatch-only pass. |

[Native context switching](../native/state/kst_ctx.c) and the [entry stack](../native/shim/src/gate.c#L210) contain substantial fiber work. Prove register, floating-point, TEB, error and exception preservation. The contract's selectable inline path requires an explicit capability or rejection.

### 5.4 Threads

The C shim pre-creates slots, serializes handoffs, virtualizes some IDs, TLS and synchronization and retains join points. [kst.h 29](../native/state/kst.h#L29) caps slots at **8** while configuration declares **16**. A selectable free, join or slots model, provider coverage, timers and bounded hang reports need implementation or explicit refusal. libTAS alone provides no trace of the RIM loader or reader being safely parked.

### 5.5 Clock

- **Rate and precedence.** [Compiler](../kptas/score/compile.py#L167), CLI and [native clock](../native/shim/src/clock.c#L53) contain the rate hierarchy and floor arithmetic. [Wire 451–463](../native/shim/src/wire.c#L451) computes the next segment origin using the old rate through the next boundary. Specify and verify the exact changeover sample.
- **Reads.** QPC/QPF, GetTickCount, FILETIME, UTC local time and selected dynamic lookups are intercepted. F7 breaks custom origins. Bound multiplication before division for high QPF and long uptimes. Confirm pre-CRT reads, wraparound and time zones.
- **Coverage.** [Clock installation](../native/shim/src/clock.c#L197) hooks a subset for mss32 and binkw32. A provider inventory, wait APIs, dynamic lookups and shared-data reads still need coverage. A native hook name alone cannot certify all time sources.
- **Budgets.** Guard counts, extra time and trip logging exist. Bind TOML guard and spin options end to end. Document the gameplay consequences of always finishing a time-limited AI budget.
- **Modes.** Virtual is the intended deterministic mode. The lab fixed path and wall-mode coverage need work. libTAS sessions reject hands-off, nonvirtual time and nondefault scale. Movie UTC and monotonic origins do not prove what Wine's Windows APIs return.

## 6. Native architecture · lines 255–311

| Requirement | Finding |
|---|---|
| Build and load | [Build recipe](../native/shim/build.sh) uses freestanding 32-bit zig cc, no CRT, the three libraries and a linked KST core. The implementation uses `shim/src` and `native/state` instead of the proposed directory split. |
| Loader lock | [main.c 66–140](../native/shim/src/main.c#L66) checks K1 GOG text, initializes core and state, reads clock and installs hooks. No explicit network startup in that routine. Verify all transitive work and failure paths before claiming loader safety. |
| Allocation | [state.c 28–30](../native/shim/src/state.c#L28) uses 0x31000000, while the probe and contract describe 0x10000000. Treat placement as a versioned build property. |
| Entry detour | Worker initialization and wire service run at the entry detour. Map attachment occurs by request after hello. Critical hook failures can be logged without a hard stop. |
| DirectInput | Active path creates virtual devices. Passive fallback can load system dinput8. This differs from a selectable lab passthrough mode during an active session. |
| Channel and ring | Implemented with documented differences in sections 9 and 10. No separate Linux memory helper found in the audited shim. |
| Coexistence | The gate can replace SwapBuffers when presentation is throttled. Per-gate ownership checks, safe chaining and restore-time module checks are incomplete. |
| Builds | The C text gate targets K1 GOG 1.03. Other images fall back to passive behavior. The movie path checks names and selected files, then hashes inputs. It does not authenticate a supported build. A K2 executable option is not K2 qualification. |
| SimGame | [Build](../native/simgame/build.sh) links KST and a console harness. [SimGame](../native/simgame/simgame.c#L1) uses a data-section LCG, explicit I/O, worker and control file. Supply a matching protocol adapter or replace the target before relying on the simulator ladder. |

## 7. Portable boundary · lines 312–339

| Item | Status and remaining work |
|---|---|
| Identity | Profile and key serialization exist. The native hello must attest each served feature, or default to a host-specific key. |
| 1. GPU | [GL name allocation and retirement](../native/shim/src/gl.c) exist. Missing complete query substitution, conservative extension admission, resource contents and context reconciliation. Mesa software rendering reduces one source of variation. |
| 2. CPU | No complete CPUID, RDTSC and host-input site coverage found. Document and gate per executable. |
| 3. Math | [Reference math](../native/portable/refmath.c) and inventory tooling exist. The audited shim build omits the reference math sources. Apply qualified routines and x87/MXCSR settings on every relevant thread. |
| 4. Host facts | [clock.c 149–185](../native/shim/src/clock.c#L149) pins some memory/disk values. Complete the addressable API set, display, OS, locale, identity, time zone and host randomness. Match actual values to the advertised profile. |
| 5. Window | Cursor virtualization exists. Prove client, outer window, DPI, render size, refresh and pointer transforms agree. |
| Exit | No cross-host Wine and Windows equivalence is established. The contract keeps this track separate from the first single-host milestones. |
## 8. Holorecords · lines 340–496

The strongest agreement is in storage and binary layouts. A format implementation cannot supply state that the producer never emitted.

| Part | What the source implements | Gap or qualification |
|---|---|---|
| 8.1 Layout | [Bundle creation, open and parent resolution](../kptas/holo/bundle.py#L114), [branching](../kptas/holo/branch.py), pages, files, keyframe packs and disposable index. | A movie branch uses a session and an earlier-input check. It has no parent HOLO link or inherited page map. |
| 8.2 Framing | [HR header, payload hash](../kptas/types.py#L553), [scanner](../kptas/holo/journal.py#L50), prefix recovery and truncation. | [ChainState](../kptas/holo/journal.py#L129) allows RCPT after SEAL. Clarify whether the seal must remain terminal and put post-seal receipts on children if so. |
| 8.3 Bodies | HOLO, SCOR and ENVP genesis, typed TICK, named MARK, EPOC, RCPT, SEAL and chained links. [Sink](../kptas/supervisor.py#L333) writes event marks and epoch file trees when supplied. | No complete native event or file source. Enforce canonical semantic content independently from chunk validity. |
| 8.4 Record | [TickRecord](../kptas/types.py#L702) has the specified little-endian prefix, flags, digests, UTF-8 note, sorted [24-byte page references](../kptas/types.py#L273) and inline journal. Validation checks root flags, reason and digest lengths. | F3–F5. Native semantic data includes pass counts, TLS state, draw counts, CExoRand digest, guard trips and message digest. It lacks the complete message history, object census, event queue and audio state. A hash of writable data also requires pointer analysis. |
| 8.5 State per tick | [map_at](../kptas/holo/bundle.py#L419) and [commit](../kptas/holo/bundle.py#L637) reconstruct and check roots, create keyframes on schedule, epoch starts and suitable reached flags. | Capture must deliver all intervening deltas. [Native call](../native/shim/src/state.c#L129) requests sweep 0. [First capture](../native/state/kst_capture.c#L391) forces one, but keyframe writing alone does not force subsequent independent sweeps. |
| 8.6 Tree | [Python](../kptas/types.py#L311) and [C](../native/state/kst_capture.c#L200) both implement KPLF and KPRT, 10-bit partitions, 22-byte entries, 34-byte leaf references and protection/class data. | This proves a shared design, subject to byte-level qualification. The map's completeness and a qualified masked root remain open. |
| 8.7 Objects | [KPOB, kind and codec tags, CRC](../kptas/types.py#L608), [payload store](../kptas/holo/pages.py#L225), zero-page special case, bounded deltas and [file trees](../kptas/holo/bundle.py#L751). | File blobs and trees require capture and restore of real file contents. A copied game directory only isolates the beginning of a session. |
| 8.8 Durability | [Materialized packs](../kptas/holo/pages.py#L495), [index](../kptas/holo/index.py), data-before-TICK ordering and configurable sync. | Demonstrate recovery from truncation, stale index, storage pressure and parent loss. Distinguish digest-only, deliberately evicted and fully recoverable ticks. |

## 9. Staging ring · lines 497–551

- **Layout — present.** [Python structures](../kptas/types.py#L349), [mapping](../kptas/backend/staging.py#L33) and [KST](../native/state/kst_capture.c#L62) describe KPSR, a 4096-byte header, 56 used bytes, monotonic positions, 40-byte records and eight-byte alignment. PAGE data, zero, decommit, sweep, journal and tick-end records exist.
- **Batch — present with a version difference.** The native producer emits the journal then TICK_END. [Assembler](../kptas/backend/staging.py#L230) checks order and batch hash. [kst.h 36](../native/state/kst.h#L36) also defines a restore flag 0x400 beyond v1. Agree on extension handling.
- **Wrap — specification ambiguity.** The producer writes an SR/WRAP header and zeros the remaining fields. A literally all-zero header could not identify WRAP. Define the exact valid bytes, short tail and padding.
- **Flow control — partial.** Native code waits for free bytes. Python drains while awaiting replies. Enforcement of a maximum lag in ticks and a million-record Wine coherence result are open.
- **Negotiation — mismatch.** Python sends bytes and looks for header. C reads MB and replies with capacity/write_pos. [Existing mappings](../native/state/kst_capture.c#L88) read capacity from the mapped header, so the mismatch alone does not prove a mapping failure.
- **Restore files — partial.** [Client 458–474](../kptas/backend/shim.py#L458) writes records. [KST](../native/state/kst_restore.c#L115) reconciles commit, protection and content, then audits. Add provenance, safe admission, complete resources and durable failure handling.

## 10. Wire protocol · lines 552–604

Both sides name `kptas-wire/1`. [Python transport](../kptas/backend/shim.py#L39) and [C dispatch](../native/shim/src/wire.c#L418) use request IDs, JSON replies, errors and pushes. The C reader at lines 106–128 uses a 2 MiB buffer rather than enforcing the 1 MiB envelope. Align strict UTF-8, length, version, phase, argument validation and error handling. Every row refers to this C server. The libTAS driver uses a different frontend API.

| Verb | C source line | Finding |
|---|---|---|
| hello | 231 | Partial. Hashes, hooks and module lists exist. Native caps use clock, context, threads and restore. [Caps.from_hello](../kptas/types.py#L1110) expects clock_modes, fiber, thread_models, seek_modes and tier_ceiling. Defaults include lab and replay only. |
| tier.lock | 424 | Partial. One-way selection before start. Missing mandatory completed negotiation and all §4 conditions. |
| clock | 440 | Partial. Origin field mismatch, limited modes, ignored guard and module controls. |
| ring.attach | 541 | Mismatch described in §9. |
| capture | 556 | Partial. Pre-start enable and fixed ranges. No full tracker/class/sweep selection. F3. |
| start | 486 | Partial. Tick zero setup and reply at the gate. Missing complete prerequisites. |
| gate | 621 | Status query only. Ignores requested on/off change. |
| input | 531 | Partial. Top-level DIK codes, buttons, coordinates and wheel. Messages absent from parser. A subsequent step can overwrite the request. |
| step | 500 | Mismatch F2. Native n-loop and first-impulse handling exist. |
| wait | 500, 399, 733 | Mismatch F2. Only load.done has a positive trigger. Argument matching is absent and waited reports a firing flag. |
| os_event | — | Missing dedicated native handler. |
| digest | 303 | Present for native region data. Align supported regions, encoding and errors. |
| snap | — | Missing. |
| restore | 571 | Partial. Gate, capture, file and root checks exist. Missing resource and module admission. Wrong operation bit. |
| verify | 598 | Mismatch. Returns audit statistics without implementing the requested level and expected-root comparison response. |
| mem.read | 347 | Present with 65,536-byte bound and base64. Preserve its READ bit. |
| mem.write | 370 | Partial. Explicit lab required. WRITE accounting missing. |
| semantic.read | 607 | Partial. Returns a journal object without selecting the requested fields. |
| semantic.apply | 432 | Advertised for lab but no handler. |
| watch | — | Missing registration and conditions. |
| watch.rm | — | Missing removal. |
| files | — | Missing native snap and put protocol. Virtual handles do not supply this API. |
| subscribe | 475 | Partial. Tick/journal toggle. |
| frame | — | Missing. Movie capture is separate. |
| hud | — | Missing. Browser and libTAS overlays are separate. |
| bye | 631 | Handler exists. Require reliable final epoch, exit status and file flush. |

**Pushes.** Tick push exists at wire.c 691. Load completion appears as a string inside a report. No complete event push covering main menu, area ready, load done, save begin/end, dialog open/close, GUI panel and process down. No full watch-hit hold, log and desync push family was found. Extra stats and quit aliases do not supply missing verbs.

## 11. Backend and configuration · lines 605–894

[Backend protocol](../kptas/types.py#L1216) defines lifecycle, stepping, capture, memory, files, events, watch and frame methods. [Factory](../kptas/backend/__init__.py) and [CLI](../kptas/telos/cli.py#L208) split the execution paths.

| Backend | Finding |
|---|---|
| pysim | Source includes captures, restores, events, files and synthetic frames. Its inputs, seed and executable identity are distinct. |
| simgame | Native harness exists. Its transport and game model differ from the normal Python client. |
| shim | Python methods outnumber actual server handlers. F2–F7 prevent sign-off. |
| handsoff | OS input, wall time and video operations exist. Engine waits, clean-module evidence and independent review remain open. |
| phasor | [Observer](../kptas/backend/phasor.py#L247) has lab restrictions, status/events and unsupported-operation paths. Coexistence is unqualified. |
| libtas | Configuration and run dispatch exist. The standard factory rejects it. No general Backend, Gym, REPL, HOLO seek, verification or tier integration. Its narrower capability should remain explicit. |

See the [setting-by-setting inventory](configuration-audit.md). A parsed default, a Python method and an advertised native capability are three separate things.

## Specification decisions to resolve before sign-off

1. **libTAS versus v1.** Sections 1, 4 and 6 prescribe a shim and a specific module policy. The requested libTAS route is outside that exact description. Version the extension and state what it can claim. Keep v1 receipts tied to their original rules.
2. **Initialization.** Section 6 describes mapping the ring before hello. Section 10 orders ring.attach after clock. Use a separate local file creation step and an explicit negotiated attach before capture and start. Place the start save after lock and clock. Require an early-origin echo to catch F7.
3. **Time and units.** The transcript discusses QPC and GetTickCount as possible tick measures. QPC frequency must be read or supplied by the virtual clock. A millisecond counter does not identify a game update. Keep the §5 game gate as its own coordinate and version the sub-tick representation if the ceiling exceeds 65,535.
4. **Verification.** Section 4.3 mentions state_root when sim_root qualifies. Define exact same-session and cross-launch comparison levels separately. Compare full roots inside a compatible session, qualified masked roots across launches and otherwise the journal. Explicitly report when no engine comparison is available.
5. **Evidence and publication.** A human-reviewed best-effort hands-off receipt differs from a deterministic replay result. A media comparison, movie hash or authoring restore can never silently satisfy the clean replay criterion. Store authoring lineage alongside the independently replayed clean artifact.
6. **Configuration and storage.** C12 describes removed codec controls while D4 and §11 define selectable codecs. Document fixed hash choices, supported store codecs and the compatibility policy. Resolve terminal seal, WRAP and flag extension ambiguities in §§8–9 before changing persisted bytes.

## 12. Milestone exits · lines 895–950

**No milestone has complete current-revision exit evidence in this review.** The contract describes earlier M0 observations and the [roadmap](../../ROADMAP.md) reports a 3,823-tick pair on an earlier shim. These are historical claims. The repository also contains more M2–M4 source than its roadmap suggests. No result transfers automatically to this revision or to libTAS.

| Exit | Implementation observed | Evidence still required when testing resumes |
|---|---|---|
| M0a | [Arena probe](../native/probes/arena.c), allocator and write watch | Kernel ReadFile dirty pages, recommit, exact placement and heap receipts for both targets. |
| M0b | [Fiber probe](../native/probes/fiber.c), KST context switches | C++ exceptions, SEH, stack probing, x87/MXCSR, TEB and platform coverage. |
| M0c | [Proxy probe](../native/probes/dinput8_proxy.c), early entry hooks | Ordered first calls through seed and WinMain, builtin control without override, all required SimGame and K1 receipts. |
| M1 | Clock, gate, input, workers, journal and [M1 driver](../native/tools/kptas_m1.py) | Two fresh boots of the same pin, menu, pinned save, 3,600 gameplay ticks including module transition, identical journal bytes, no restore points. Record movie/dialog exclusions, thread model and host facts. |
| M2 | Allocator, slots, virtual handles, ring, store and [M2 driver](../native/tools/kptas_m2.py#L532) | Repeat M1 with every tick captured, resolve every map and root, match independent sweeps at keyframes, cost per tick and report cross-launch root differences. Full file and virtual object coverage remains open. |
| M3 | Memory restore, real handle reopening, planner and canaries | At least 100 sampled points including a load, matching journal and full root on every continued tick up to 600, deliberate fault halt with first-field report and half-open point ranges. |
| M4 | Partial names and DLL clock hooks | Deterministic voice and movie, restore during voice, context/resource recovery, matching no-op render hash and measured pixel_exact. |
| M5 | Browser HUD, libTAS HUD, xdotool and x11grab | Runtime tier and tick visible on every review frame. Movie [settings](../kptas/libtas_session.py#L144) disable OSD encoding. Separate hands-off builtin proof, sync frame hashes, human review and best-effort receipt. |
| Portability | Reference math and profile data | Census followed by the same score and matching qualified results on a second Wine host and Windows. |

## 13. Open items · lines 951–973

The contract calls parts of O1–O4 settled on an earlier target. Preserve that evidence with its original scope. These dispositions concern what is still needed for this revision.

| ID | Source status | What would close it |
|---|---|---|
| O1 | Early proxy entry described. Forcing builtin in the movie environment is a preference. | Capture loaded DLL identity on a clean launch without override and again in the actual hands-off session. |
| O2 | Arena and write-watch code exists. Kernel writes remain open. | Check dirty-page reports for ReadFile into watched pages after reset and recommit. Fall back to full hashing where needed. |
| O3 | Committed header and RTL heap approach supported by the original probe. | Retain that result, record the actual base and heap selection in the current build pin. |
| O4 | Stack switching implemented. Exception parity open. | Show SEH, C++ throw/catch, stack probes and register preservation on Wine and Windows. |
| O5 | [shim.h](../native/shim/src/shim.h#L47) chooses the K1 site 0x404592, return 0x404598. | Archive the 1,000-tick return-address distribution and prove exactly one selected gate per loop. |
| O6 | Server and render counters exist. | Trace both call sites across ten loads, including nested work, and keep subticks distinct from input opportunities. |
| O7 | Deferred joins in [threads.c](../native/shim/src/threads.c) are a deliberate divergence. | Trace suspend/resume/wait and locks across ten loads with no hang trips. Ratify a safe rule or change implementation. |
| O8 | CExoRand region observed. | Compare both fresh-boot journals including initialization and first divergent draw. Preserve natural rolls. |
| O9 | Engine timer sites are distinct from virtual host clocks. | Map all five timers per build before offering fixed mode in lab. |
| O10 | Only load completion found as a working wait candidate, subject to F4. | Identify and validate save entry/exit, menu, area, dialog and GUI events, including arguments, conditions and false triggers. |
| O11 | Two sides of the ring exist with different harnesses. | Exercise one million cross-OS records through the actual mapped path including wrap, backpressure and failure. |
| O12 | Some dynamic clock lookups handled. | Inventory direct shared-data reads and resolved API use in game, providers, Miles and Bink. Close or disclose each gap. |
| O13 | Build-specific library assumptions persist. | Compare DLL identities and repeat worker/API census wherever hashes differ. |
| O14 | Profile schema and math source exist. | Census CPU/time instructions, GL queries, host calls and CRT math. Demonstrate delivery of each pinned value. |
| O15 | Budget guard instrumentation exists. | Report site, counts and virtual-time increments for the full M1 route, including zero-trip runs. |
| O16 | Lab observer path exists. | Check import ownership, hook chaining and gate integrity with the observer loaded. Keep it outside qualified TAS runs. |
| O17 | Other executable names can be selected. | Repeat O5–O12 and build qualification individually for Steam K1 and K2 after the reference K1 build. |
| O18 | Root and mask metadata exist. | Derive reviewed exclusions from two-launch page differences, demonstrate stability and retain unmasked full roots for restore. |
| O19 | Cookie dependencies unresolved. | Determine whether PID/TID affect the CRT cookie before virtualization. Address launch variance at source or justify a narrow comparison mask. |

## 14. Discord requirements beyond the engineering contract

### The seven explicit requirements · discussion lines 212–218

| Requirement | Verdict for KotOR under Wine with libTAS | Acceptance example |
|---|---|---|
| R1. All keys and mouse | Partial. [Movie encoder](../kptas/libtas.py#L103) supports key sets, buttons, absolute/relative moves and wheel with representation limits. | Record and play simultaneous holds, taps, motion, wheel and remapped bindings in menus and gameplay. Compare game-observed state including focus transitions and releases. |
| R2. Survive Alt+F4 | Partial. A chord and an explicit restart can be expressed. A conditional outcome, exit code, persistent state and resumed cursor need supervision. | Distinguish cancelled shutdown, real exit and crash. Keep the editor alive, restart only on the scripted outcome, and preserve the correct file epoch. |
| R3. Work during loads | Open. A sequence can span frames. Blocking loads may offer no libTAS frame or input poll. | Trace save/load input polls and acknowledge a buffered command at the intended game opportunity across fast and slow loads. If impossible at a site, label it unsupported. |
| R4. Prearranged series | Present for linear movies. [Compiler](../kptas/score/compile.py) has richer semantics than export supports. | Preserve the editable score and exact resolved frame stream, including rate boundaries. Reject unresolved triggers and unsupported actions with source locations. |
| R5. Overcome host variations | Partial. Virtual time and private staging cover some sources. Disk, scheduler, host GL, audio and prefix initialization can still affect the run. | Run the same movie against pinned starting data on the declared host range. Explain or eliminate every difference relevant to the route. |
| R6. Completely consistent | Unproven. Timing, movie hashes, Lua callbacks and pilot recordings cannot establish this. | Define a qualified envelope of builds and hosts. Require identical game observations across fresh replay and restored continuation, with a first-difference report. No universal guarantee follows from finite runs. |
| R7. External, no game modifications | Partial and interpretation dependent. The session uses a private copy and Wine builtin dinput8. libTAS interposes in the runtime. | Preserve original binaries, saves and mechanics. Publish instrumentation and input provenance. A stricter ban on in-process code requires the separate hands-off path and its own evidence. |

### What the conversation adds, in order

| Lines | Design consequence | Current gap or decision |
|---|---|---|
| 2–105 | A menu macro is only the beginning. Movement, RNG and NPC paths affect Any% and longer routes. Headless search was discussed. | Scope an actual route with a runner. Use read-only observation and normal inputs. Headless search is optional and separate from authoring. |
| 105–111, 172–195 | Save/load timing changes can break AMG, save teleports, buffers and targeting. Swoop and fighter sequences are smaller candidates. High refresh matters to some glitches. | Offer measured event-relative authoring plus a frozen replay, or demonstrate invariant timing. Document refresh/VSync and distinguish physical frame time from engine opportunities. |
| 164–218 | Build a routine incrementally like sheet music, preserving timing and independent controls. | Text, segments and browser editing are useful foundations. Real-game rerecord, history and durable branches have to agree on one cursor. |
| 249–261, 286–317, 334–387, 406–418 | Make a run understandable to independent reviewers. A human authors the route. Inspect party, NPCs, equipment, stats, animations, RNG history and decisions. | Add synchronized read-only inspectors, input history, clips and exportable receipts. No editor for rolls or gameplay fixes in the TAS path. Publication category is a community decision. |
| 324–328, 482–487 | Make assistance visible without obscuring play. | Show persistent runtime provenance in the capture. Do not use hidden markings as a substitute. |
| 436–438 | Precise position for a DLZ is a floating-point problem distinct from a d20 roll. | Show raw coordinates, angle, float bits and change per input alongside separate RNG observations. Do not snap the player into place. |
| 453–472 | Clock virtualization, frame budgets and portability matter. | Correlate actual Windows time reads, game loops and movie frames. A profile name or higher nominal rate is insufficient. |
| 529–565 | The central demonstration is correcting a missed Enter while a routine is underway, then continuing. GLX issues are an anecdote. | Pause, return to a confirmed earlier state, edit one control, replay through the mistake, continue and save the corrected branch. A preplanned command covers only part of this. |
| 565–616 | Changing game mechanics was disputed. The proposed control layer evolved toward frame control and clock handling. | Keep libTAS as explicitly requested. Exclude altered mechanics from normal TAS work. Native components need well-defined roles, independent of their implementation language. |
| 617–648 | Inferring inputs from a 1080p60 keyboard overlay was suggested. A historical build removed libTAS. | Optional import should preserve source timestamps, uncertainty and manual review. Hidden mouse motion is unknown. Historical dependency choices do not override the present libTAS requirement. |
| 654–665 | Fluid 60 fps until intentional interventions, understandable clips, real speedrun knowledge. | Separate capture cadence from emulated rate, label deliberate pauses and measure unintended stalls. Have a runner review route correctness. |
| 669–685 | Both Linux and Windows packages were mentioned. | Legacy package names establish no feature parity. Specify reproducible Linux/Wine dependencies first, then define a Windows controller or separate supported target. |

### Where the prototype and product still diverge

The comparison uses the [repository demo](../../demo/public/js/app.js#L926) and [movie adapter](../../demo/public/js/libtas.js#L41). The public URL returned HTTP 403 during the earlier inspection. Deployed build parity is unknown.

1. **Time and input.** The demo uses a stand-in. Its tick n maps to movie frame n−1. The session requires blank frame 0. A score wait resolved by the simulator cannot be represented as a measured KotOR event. The [exporter](../kptas/libtas.py#L103) handles a linear boot sequence, rejects unsupported constructs and uses an idle frame for restart. It needs a trace from score spans to movie frames to actual game samples.
2. **Rewind and replace.** [Range correction and key moves](../kptas/libtas.py#L290) edit files. A range replaces the full input set and impulses apply on the first frame. A key move retains the other controls. [Session Lua](../kptas/libtas_session.py#L152) rotates saves and requests loads. It lacks a durable ledger of confirmed states, their parent input prefixes and invalidation after edits. Toggle-based pause and a frame callback alone cannot certify state identity. The automated path has restrictions on restart, frame order and retime. It is preplanned.
3. **Continue and verify.** [Session setup](../kptas/libtas_session.py#L408) preserves a pre-edit source and stages a corrected movie. A new run from a matching prefix replays from launch. It cannot resume a previous process's RAM. Validate the corrected branch from a clean origin and retain both histories, including failures. Compare held and buffered input in the order the game sees it.
4. **Video and inspection.** [Review/compare](../kptas/libtas_session.py#L341) accepts complete linear noninteractive captures. A rewind take needs a separate clean replay to produce that review. The browser can invalidate stale video, but video time seeking is approximate and the simulator's hashes remain synthetic. Provide an exact frame index with missing/duplicate frame policy and a separate authoring-take log. Keep the original audio capture alongside the silent review proxy.
5. **Long runs.** Browser limits include 30,000 frames (8m20s at 60 Hz), 8 MiB expanded data and 10–240 Hz. The CLI has different bounds, including five million frames, 128 MiB and integer 1–1000 Hz. Implement chunked editing, seeking and explicit unsupported-range diagnostics for long routes.
6. **Isolation and release.** Copying the game and a prefix protects the originals only for redirected paths. Audit external drive mappings, links and writes outside the staging tree. Record the initialized prefix contents and toolchain. Make direct play/record convenience commands distinguish their guarantees from a managed session.

### Recommended integration boundary

Use libTAS as the primary movie, input, virtual-time and same-session savestate controller under Wine. Have one supervisor outside the game own the routine, epochs, branch history and receipts. Capture a monotonic sequence of movie frame, engine gate, input poll, server pass, render, event and video timestamp where observable. Allow zero or many observations of each kind per frame. Declare unavailable observations explicitly.

Start with a read-only game observer wherever compatible. If finer control is required during a blocking load, document and qualify that instrumented mode separately. Never stack two independent clocks, input devices or restore systems in one process without an ownership and reconciliation protocol. Keep HOLO restore, replay from launch, semantic lab changes and libTAS slot load distinct in the API. This is a proposed reconciliation of the contract and the requested libTAS workflow, **not an implemented integration**. The [work queue](implementation-todo.md) breaks it into deliverables.
