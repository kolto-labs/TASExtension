# Configuration coverage for contract §11

[Source audit](conformance.md) · [Implementation TODO](implementation-todo.md) · [Specified defaults](design/contract.md#L644)

These are the settings declared in the supplied TOML example, in order, at the revision identified in the audit. Each row links to its default. The assessment is about the path from a setting to behavior. A fixed native implementation may resemble the default even where changing the setting has no demonstrated effect. A dash in the last column means no corresponding managed libTAS session control was identified. Shared validation still applies. Direct movie commands have different launch and staging behavior.

## Resolution and validation

1. [Config](../kptas/config.py#L477) parses TOML, checks known keys and values, recursively merges tables and replaces non-tables. [Defaults](../kptas/config.py#L30) cover the tables below. See [CLI precedence](../kptas/telos/cli.py#L67) for score tier, rate and game overrides.
2. [Derivation](../kptas/config.py#L497) resolves seek, clock, input, profile, backend and DLL overrides. Auto with a game directory selects the shim. Explicitly select libTAS for the movie route. Auto never selects Phasor. Lab defaults to restore except Phasor, which forces replay and wall time through derivation and validation.
3. [Rules](../kptas/config.py#L523) cover the hands-off combination, backend exclusivity, Phasor restrictions, TAS virtual time and DirectInput, lab-only operations, fixed scale arithmetic, restore prerequisites and codec constraints. These checks validate the requested configuration. They cannot establish the DLL actually loaded, the controls applied or an encoded watermark. Verify alternate spelling and case of DLL overrides as well as effective Wine registry policy.
4. [Session command](../kptas/libtas_session.py#L408) adds restrictions. It does not implement the full contract backend. In particular the derived TAS input path and portable profile are not evidence that either was served. Add a per-backend effective configuration report and reject unsupported explicit requests before launch.

## Source guide

- [Launch and clock](../kptas/backend/shim.py#L235), [supervisor](../kptas/supervisor.py#L437), [C dispatch](../native/shim/src/wire.c#L418), [native state](../native/shim/src/state.c), [movie settings](../kptas/libtas.py#L62), [movie environment](../kptas/libtas_session.py#L79).
- [Pin construction](../kptas/tier/envpin.py#L91), [header](../kptas/telos/cli.py#L130), [judge](../kptas/tier/policy.py#L238), [seek](../kptas/holo/seek.py#L345), [store](../kptas/holo/bundle.py#L82), [canaries](../kptas/holo/seek.py#L438).
- [Hands-off](../kptas/backend/handsoff.py#L123), [Phasor](../kptas/backend/phasor.py#L256), [simulation](../kptas/backend/pysim.py#L143), [Gym](../kptas/gym.py#L96).

The first column links to the supplied contract. F numbers refer to the [critical findings](conformance.md#critical-findings-before-feature-work).

## `[run]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`tier`](design/contract.md#L649) | Determines policy, lock request and header. Enforcement incomplete. | Refuses hands-off. Always reports unverified. |
| [`game`](design/contract.md#L650) | Chooses game metadata and INI. | Resolves executable and checks recognized movie title. |
| [`build`](design/contract.md#L651) | Header metadata. Auto name needs resolution from a verified build table. | File hash recorded independently. |
| [`backend`](design/contract.md#L652) | Factory routing. SimGame transport diverges. | Explicit dispatch outside Backend. |
| [`score`](design/contract.md#L653) | CLI expects its own source argument. No default score selection established. | Session source argument or interactive recording. |
| [`out_dir`](design/contract.md#L654) | Default HOLO parent. | Default via telos run. |
| [`max_ticks`](design/contract.md#L655) | Supervisor score bound. | Tick override rejected. Movie has separate bounds. |

## `[game]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`dir`](design/contract.md#L658) | Launch root and several file pins. | Source for staged copy. |
| [`exe`](design/contract.md#L659) | Selected binary. | Source selection with CLI override. |
| [`wine`](design/contract.md#L660) | Command. Empty supports a direct launch where supported. | Resolves Wine tool. Requires Wine. |
| [`wineprefix`](design/contract.md#L661) | Child prefix. HOLO pin uses the update timestamp file. | Optional template copied for session. |
| [`dll_overrides`](design/contract.md#L662) | Launch environment and pin. Hands-off launcher removes overrides. | Forces builtin dinput8 separately. |
| [`display`](design/contract.md#L663) | Child display selection. | Explicit display applied. |
| [`launch_wrapper`](design/contract.md#L664) | setarch option exists. Must agree across launch paths and pins. | — |
| [`pinned_env`](design/contract.md#L665) | Filters inherited variables and affects fresh judge. | Separate session environment. |
| [`relaunch`](design/contract.md#L666) | Supervisor checks the flag for scripted relaunch. | Explicit restart movie flag has different semantics. |

## `[shim]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`dll`](design/contract.md#L669) | Hashed by environment pin. Does not establish identity of the live proxy. | — |
| [`listen`](design/contract.md#L670) | Listener address. Ensure it remains local. | — |
| [`port`](design/contract.md#L671) | Fixed or ephemeral listener. Attach requires known endpoint. | — |
| [`connect_timeout_s`](design/contract.md#L672) | Child connection timeout. | — |
| [`session_dir`](design/contract.md#L673) | Mapping and blob location. | — |
| [`ring_mb`](design/contract.md#L674) | Sizes client mapping. Wire units differ. | — |
| [`module_allowlist`](design/contract.md#L675) | Used in assessment. Missing complete live lock and restore checks. | — |

## `[tick]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`gate`](design/contract.md#L678) | Hardcoded native gate for one build. | — |
| [`context`](design/contract.md#L679) | Inline excluded from restore by configuration. Actual native context choice needs negotiation. | — |
| [`entry_trampoline`](design/contract.md#L680) | Native entry detour exists. No corresponding runtime switch established. | — |
| [`forbid_mapped_gl`](design/contract.md#L681) | No reliable admission rule found. F6. | — |
| [`max_subticks`](design/contract.md#L682) | No matching configurable native bound established. | — |

## `[clock]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`mode`](design/contract.md#L685) | Checked, sent and pinned. Fixed mode incomplete. | Virtual required. |
| [`hz`](design/contract.md#L686) | Header, supervisor and native segments. | Export base and per-frame rate. Imported movies supply their own timing. |
| [`scale`](design/contract.md#L687) | Checked and sent. Five fixed timers unresolved. | Only 100 accepted. |
| [`qpf_hz`](design/contract.md#L688) | Launch and wire origin and consistency check. | — |
| [`uptime0_ms`](design/contract.md#L689) | Launch and wire origin. | Exported monotonic origin. |
| [`initial_realtime`](design/contract.md#L690) | Pinned and sent with mismatched name. F7. | Exported real-time origin. |
| [`hooked_modules`](design/contract.md#L691) | Sent and pinned. Native module selection limited and fixed. | — |
| [`budget_model`](design/contract.md#L692) | Pinned. No complete selectable scripted model established. | — |
| [`budget_guard`](design/contract.md#L693) | Pinned and sent. Native site_reads and step_us selection unconfirmed. | — |
| [`spin_escape`](design/contract.md#L694) | Pinned and sent under spin. C control incomplete. | — |
| [`spin_count`](design/contract.md#L695) | Pinned and sent. Native after_calls and step_us selection unconfirmed. | — |

## `[seek]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`mode`](design/contract.md#L698) | Header, CLI and seek planner. Actual capability varies. | Separate movie actions. No HOLO seek. |
| [`scope`](design/contract.md#L700) | No end-to-end rehydrate control established. | — |
| [`on_incompatible`](design/contract.md#L701) | Consulted when choosing fallback. | — |
| [`fallback_chain`](design/contract.md#L702) | Nonempty list required. Used for fallback order. | — |
| [`keyframe_every`](design/contract.md#L703) | Bundle header and keyframe scheduling. Independent sweeps incomplete. | Separate checkpoint interval argument. |
| [`materialize_every`](design/contract.md#L704) | Bundle materialization policy. | — |

## `[replay]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`origins`](design/contract.md#L707) | Boot checked in planner. Complete game save origin needs files transport. | — |
| [`present`](design/contract.md#L708) | Some native presentation throttling. Configurable skip/draw policy not established. | — |
| [`require_verify_level`](design/contract.md#L709) | Planner distinguishes full root. Require actual masked root qualification for sim_root. | — |

## `[verify]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`compare`](design/contract.md#L712) | Judge selects comparison points. WAIT reporting affects coverage. | — |
| [`stop_on_desync`](design/contract.md#L713) | Judge controls early stop. | — |
| [`fresh_process`](design/contract.md#L714) | CLI judge can re-execute. Keep receipts tied to actual process boundaries. | — |
| [`rehash_write_set`](design/contract.md#L715) | Restore audits exist. No configurable guarantee found. | — |
| [`full_sim_threshold_pages`](design/contract.md#L716) | No complete automatic sweep threshold found. | — |
| [`full_sim_every_ticks`](design/contract.md#L717) | No matching periodic sweep policy established. | — |
| [`journal`](design/contract.md#L718) | Journaling exists independently of this selector. | — |
| [`continuation_ticks`](design/contract.md#L719) | Bounds a periodic canary alongside canary_ticks. | — |
| [`canary_every_seeks`](design/contract.md#L720) | Planner selects sampled seeks. | — |
| [`canary_ticks`](design/contract.md#L721) | Planner limits continuation distance. | — |
| [`cross_launch`](design/contract.md#L722) | Judge needs qualification beyond mask presence. | — |
| [`mask_registry`](design/contract.md#L723) | Pin reads file or string. Presence alone cannot qualify a mask. | — |
| [`pointer_scan_every_ticks`](design/contract.md#L724) | No complete periodic scan established. | — |
| [`pixel`](design/contract.md#L725) | No corresponding judge enforcement established. | Separate media comparison. |
| [`on_mismatch`](design/contract.md#L726) | Planner can halt or allow fallback. | — |

## `[capture]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`enabled`](design/contract.md#L729) | Normal pre-start path misses capture. F3. | Media capture flag is independent. |
| [`tracker`](design/contract.md#L730) | Sent by explicit capture. Native tracker selection incomplete. | — |
| [`sim_classes`](design/contract.md#L731) | Sent by explicit capture. Native ranges limited. | — |
| [`ambient_fingerprint`](design/contract.md#L732) | No complete selector or exclusion policy established. | — |
| [`ambient_fingerprint_every_ticks`](design/contract.md#L733) | No scheduled native ambient sampling established. | — |
| [`max_record_lag_ticks`](design/contract.md#L734) | Space-based backpressure exists. No matching lag cutoff established. | — |

## `[arena]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`base`](design/contract.md#L737) | Native base fixed at 0x31000000 in the audited build. | — |
| [`size_mb`](design/contract.md#L738) | Native size governed by build constants. | — |
| [`chunks`](design/contract.md#L739) | No configurable multi-range layout established. | — |
| [`write_watch`](design/contract.md#L740) | Native watch behavior exists. Setting not negotiated. | — |
| [`redirect_heaps`](design/contract.md#L741) | Heap hooks exist. Coverage and switching unconfirmed. | — |
| [`heap_impl`](design/contract.md#L742) | RTL path present. Fallback selection unconfirmed. | — |
| [`placement`](design/contract.md#L743) | Native allocation policy. Setting not negotiated. | — |
| [`on_exhausted`](design/contract.md#L744) | No confirmed selectable exhaustion policy or complete refusal evidence. | — |

## `[threads]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`model`](design/contract.md#L747) | Used by validation, header and pin. Auto labeled join. Native slot behavior must be reconciled. | — |
| [`slots`](design/contract.md#L748) | Default 16 exceeds native limit 8. | — |
| [`order`](design/contract.md#L749) | Native handoff policy exists. No selection established. | — |
| [`hang_guard_ms`](design/contract.md#L750) | No confirmed end-to-end timeout and failure report. | — |
| [`preload_miles_providers`](design/contract.md#L751) | No complete provider preload policy established. | — |

## `[virtualize]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`handles`](design/contract.md#L754) | Partial native tables. Reopening paths is insufficient. | — |
| [`tids`](design/contract.md#L755) | Partial native IDs. Early coverage open. | — |
| [`tls`](design/contract.md#L756) | Some TLS state tracked. Full per-thread recovery open. | — |
| [`sync`](design/contract.md#L757) | Partial native synchronization object handling. | — |
| [`timers`](design/contract.md#L758) | No complete timer queue rollback established. | — |
| [`getprocaddress`](design/contract.md#L759) | Some lookups intercepted. Coverage open. | — |
| [`critical_section_debuginfo`](design/contract.md#L760) | No confirmed complete native policy. | — |
| [`registry`](design/contract.md#L761) | No full registry virtualization or epoch/error policy established. | — |
| [`external_names`](design/contract.md#L762) | No complete external name registry and admission established. | — |

## `[messages]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`real_pump`](design/contract.md#L765) | Native pump exists. No selectable gate drain established. | — |
| [`wndproc`](design/contract.md#L766) | Partial interposition. Check all paths including re-entry. | — |
| [`external`](design/contract.md#L767) | Partial message filtering and digest. Full classification missing. | — |
| [`internal`](design/contract.md#L768) | Native handling exists. Full history missing. | — |
| [`synthesize`](design/contract.md#L769) | Score message payload unsupported in C input parser. | — |

## `[input]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`path`](design/contract.md#L772) | Derived and checked by tier. Actual input path follows backend. | Movie delivers frontend input. |
| [`dinput`](design/contract.md#L773) | Passthrough restricted in config. Active native switch incomplete. | — |
| [`buffered_timestamps`](design/contract.md#L774) | Virtual devices exist. Buffered timing needs game observations. | — |
| [`cursor`](design/contract.md#L775) | Native cursor behavior partial. No selectable toggle established. | — |
| [`keystate`](design/contract.md#L776) | Partial state handling. Focus and releases need coverage. | — |
| [`keymap`](design/contract.md#L777) | Keymapping section hashed. Binding resolution from the actual INI is separate. | — |
| [`mouse`](design/contract.md#L778) | Score fields select mode. No global conversion established. | Absolute or relative per note. |

## `[portable]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`profile`](design/contract.md#L781) | Derived, included in pin and header. No complete service attestation. | — |
| [`profile_file`](design/contract.md#L782) | Read during profile construction for a non-native profile. | — |
| [`math`](design/contract.md#L783) | Included in identity. Reference implementation not fully linked to game path. | — |
| [`x87_cw`](design/contract.md#L784) | Profile metadata. Verify effective state on each thread. | — |
| [`mxcsr`](design/contract.md#L785) | Profile metadata. Verify effective state on each thread. | — |
| [`window`](design/contract.md#L786) | Parsed dimensions included in profile. Render agreement unresolved. | — |
| [`refresh_hz`](design/contract.md#L787) | Profile metadata. Independent of clock rate. | — |
| [`total_phys_mb`](design/contract.md#L788) | Profile metadata. Host API coverage open. | — |
| [`avail_phys_mb`](design/contract.md#L789) | Profile metadata. Host API coverage open. | — |
| [`disk_free_mb`](design/contract.md#L790) | Profile metadata. Host API coverage open. | — |
| [`os_version`](design/contract.md#L791) | Profile metadata. Host API coverage open. | — |
| [`locale`](design/contract.md#L792) | Profile metadata. Launch environment sets C for pinned shim launches. | — |
| [`timezone`](design/contract.md#L793) | Profile metadata. Pinned launch uses UTC independently. | — |
| [`computer_name`](design/contract.md#L794) | Profile metadata. Host API coverage open. | — |
| [`user_name`](design/contract.md#L795) | Profile metadata. Host API coverage open. | — |
| [`random`](design/contract.md#L796) | Profile metadata. No comprehensive score-backed random provider established. | — |

## `[files]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`overlay_dirs`](design/contract.md#L799) | No complete native overlay or files verb. | Private copy at launch only. |
| [`overlay_times`](design/contract.md#L800) | No confirmed full virtual timestamp policy. | — |
| [`file_positions`](design/contract.md#L801) | Some handle reconciliation. Full cursor and pending I/O state open. | — |
| [`store`](design/contract.md#L802) | Bundle file trees supported. Native capture and put missing. | — |

## `[gl]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`driver`](design/contract.md#L805) | Label in environment pin. Actual driver and feature delivery unverified. | — |
| [`names`](design/contract.md#L806) | Some virtual names. Full namespace restoration open. | — |
| [`retire`](design/contract.md#L807) | No complete lifetime policy observed. | — |
| [`retire_budget_mb`](design/contract.md#L808) | No matching enforced deferred-retirement budget established. | — |
| [`content`](design/contract.md#L809) | Generation alone cannot recover changed buffers. | — |
| [`on_content_change`](design/contract.md#L810) | No complete shadow or refresh strategy established. | — |
| [`on_context_change`](design/contract.md#L811) | No confirmed context reconstruction path. | — |
| [`shadow_budget_mb`](design/contract.md#L812) | No corresponding complete shadow store established. | — |
| [`readback`](design/contract.md#L813) | No complete readback recording and replay established. | — |
| [`query_returns`](design/contract.md#L814) | No comprehensive GL return journal established. | — |

## `[audio]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`miles`](design/contract.md#L817) | Time hooks do not provide full deterministic voice scheduling. | — |
| [`status`](design/contract.md#L818) | No complete virtual stream status recovery established. | — |
| [`callbacks`](design/contract.md#L819) | No complete callback scheduling and restoration established. | — |
| [`output`](design/contract.md#L820) | No selectable native output policy established. | Recording audio is separate. |
| [`bink`](design/contract.md#L821) | Partial time hooks. Decode state and restore open. | — |

## `[rng]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`draw_journal`](design/contract.md#L824) | Native draw observations exist. Complete configurable callsite journal open. | — |
| [`cexorand`](design/contract.md#L825) | Observation exists. Pin restricted to lab by validation. Keep it out of TAS. | — |

## `[journal]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`semantic`](design/contract.md#L828) | Native fixed digest and fields. No complete option-driven coverage. | — |
| [`objects`](design/contract.md#L829) | Full area object census missing. | — |
| [`per_server_pass`](design/contract.md#L830) | Counts available. Complete per-pass entries missing. | — |
| [`per_subtick`](design/contract.md#L831) | Counts available. Complete per-subtick entries missing. | — |
| [`wndproc_log`](design/contract.md#L832) | Digest available. Complete message log missing. | — |
| [`gl_returns`](design/contract.md#L833) | Full GL return records missing. | — |
| [`audio_positions`](design/contract.md#L834) | Full audio records missing. | — |

## `[store]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`codec`](design/contract.md#L837) | Bundle header and page store. Version rules apply. | — |
| [`level`](design/contract.md#L838) | Passed to store. zlib range checked. | — |
| [`pages`](design/contract.md#L839) | Bundle retention mode. Digests excluded for restore and hybrid. | — |
| [`xor_delta`](design/contract.md#L840) | Store encoding policy. | — |
| [`max_delta_chain`](design/contract.md#L841) | Store depth limit. | — |
| [`fsync`](design/contract.md#L842) | Bundle persistence policy. | — |
| [`hot_ring_mb`](design/contract.md#L843) | Decoded object cache size. | — |
| [`ram_budget_mb`](design/contract.md#L844) | Pending page budget. Does not bound total process memory. | — |
| [`budget_gb`](design/contract.md#L845) | Bundle disk budget. | — |
| [`spill_paths`](design/contract.md#L846) | Spill destination list. | — |
| [`on_budget_steps`](design/contract.md#L847) | Ordered budget handling. | — |
| [`detached_payload`](design/contract.md#L848) | Eviction eligibility for detached payloads. | — |

## `[score]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`include_dirs`](design/contract.md#L851) | CLI compiler and Gym search paths. | Used for score compilation. |
| [`default_timeout_ticks`](design/contract.md#L852) | Supervisor and seek wait bound. | No live trigger support. |

The active supervisor logs `@assert` as a notice. The preserved tools variant can evaluate assertions against journal entries, but that path has not been paired with this supervisor. Bundle reopening currently resolves a new configuration instead of restoring the recording's full configuration, so an assertion policy must be recorded and recovered before it can be treated consistently across branches and judge replays.

## `[env]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`guard`](design/contract.md#L855) | Controls handling of pin mismatch in judge. | Separate session checks. |
| [`pin`](design/contract.md#L856) | Chooses inputs to EnvPin. Directory scans cannot identify all loaded modules. | — |
| [`extra_hashed`](design/contract.md#L858) | Additional files hashed or marked missing. | — |

## `[determinism]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`strict_key`](design/contract.md#L861) | Key comparisons exist. No complete switch semantics established. | — |

## `[phasor]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`port`](design/contract.md#L864) | Observer uses configured port with fallback. | — |

## `[handsoff]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`input_tool`](design/contract.md#L867) | xdotool enforced. | — |
| [`capture`](design/contract.md#L868) | x11grab enforced. | — |
| [`capture_fps`](design/contract.md#L869) | Backend reads capture rate. Verify actual output cadence. | — |

## `[sim]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`seed`](design/contract.md#L872) | PySim state and identity. | — |
| [`pages`](design/contract.md#L873) | PySim state size and identity. | — |
| [`simgame_exe`](design/contract.md#L874) | Client launch path and pin. Transport mismatch remains. | — |

## `[hud]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`enabled`](design/contract.md#L877) | No complete shim HUD control. | Separate Lua HUD. |
| [`watermark`](design/contract.md#L878) | Checked above lab. Encoding incomplete. | Movie capture disables OSD encoding. |

## `[gym]`

| Setting | Contract implementation | libTAS session |
|---|---|---|
| [`obs`](design/contract.md#L881) | Gym observation selection. Missing capabilities limit modes. | — |
| [`obs_fields`](design/contract.md#L882) | Gym field selection. | — |
| [`max_ticks`](design/contract.md#L883) | Gym episode truncation. | — |
