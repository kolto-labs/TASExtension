# KotOR under Wine with whole-guest rewind

Experimental source path. No guest image, executable, saves, game assets or prebuilt binaries ship here. Game determinism, state restoration, input timing and performance remain unqualified. The existing [live editor](live.md) runs without QEMU.

## Choose the restore boundary

The ordinary editor uses libTAS process slots. In machine mode, libTAS still supplies the movie clock and the game's input stream. QEMU takes internal snapshots of one offline Linux guest with a private disk. That includes the Wine client and server, open files, registry, Linux kernel, software GL, X11, audio devices and frontend. Quiescence is at a libTAS input callback. Engine code can poll multiple times between these callbacks.

The host owns the branch archive, command sequence and replay journal. The guest blocks before each input. The host consumes its observation, pauses QEMU and can now snapshot with no queued input. A load requires a new challenge response at the selected boundary, a matching prefix of earlier movie rows, virtual time, game fields and a fresh digest of the selected writable image range. The host supplies the selected branch's complete current row, including rate, pointer mode, buttons and wheel. Acknowledgement covers the frontend. Game consumption requires separate observation.

Use a **trusted, dedicated guest**. The disk and snapshots contain its entire private state. Never distribute these as movies. Keep the session on private storage with room for a full disk copy, guest RAM for every slot plus one temporary slot, dirty disk blocks, SQLite history and branch archives. No host folders, passthrough, external audio, network services or real GPU dependencies are part of this restore model. Avoid interacting with the guest desktop while editing.

## Prepare a Linux image once

Use a standalone, shut-down x86-64 qcow2 with BIOS boot, virtio disk, standard VGA, a single local X11 user, software Mesa, Wine with 32-bit support, a clean licensed KotOR install, Python 3.11+, Telos and libTAS 1.4.8. Apply the [protocol patch](../native/libtas/slot-receipts.patch) to a clean v1.4.8 tree. Build the Lua frontend and all matching injected libraries, including the 32-bit Wine target. Mixing old and new binaries can block the media request. Machine protocol 2 requires a new guest session. To migrate older work, use selected.ltm as the boot movie and keep the previous session for reference. Configure the dedicated account to start an X11 desktop with XDG autostart, no screen lock, a fixed resolution and no unattended changes. Keep ttyS0 free of boot messages, login prompts and other services. Give just this account serial access using the guest's serial device group. The account needs telos, wine, wineserver and libTAS on its desktop PATH.

Inside the guest, use the supplied systemd and desktop files from native/machine. Install stasis.conf under /etc/modules-load.d, stasis-movie.service under /etc/systemd/system and the executable stasis-guest under /usr/local/bin. Enable stasis-movie.service for the next boot. Install stasis.desktop in the desktop user's ~/.config/autostart. The service copies the read-only QEMU firmware movie to /run/stasis. The desktop program launches the managed session under the user account. Put a configured copy of [libtas.toml](../examples/libtas.toml) at ~/stasis/telos.toml with absolute game paths. Leave ~/.local/state/stasis/guest.tas absent in the template. Shutdown should leave the Wine template stopped.

The default observer requires K1 GOG 1.03. For another executable, provide a trusted ~/stasis/signals.json as [documented](movie-evidence.md) with an additional image_range pair of absolute address and byte count (1 through 1048576). Use --profile-sha256 on the host to require the digest of the guest's normalized signals.json, written with Python json.dumps on the parsed profile. All configured reads must be available at every gate. Supply only reviewed per-build addresses. Steam K1 and K2 layouts are still needed. K1 GOG tracing remains exclusive to that executable.

## Author a movie

On the host, install qemu-system-x86_64 with TCG, a PNG-capable monitor for previews, qemu-img and Telos. Use a movie beginning with one blank startup frame. Explicit restarts require virtio and the current guest and frontend. Opaque input fields and automatic restarts are rejected.

```sh
telos libtas machine routine.ltm --image kotor-linux.qcow2 --out session.tas --every 600 --slots 5 --preview --headless
```

The preview is opt-in and shares **the entire guest screen** with everyone who has access to control or the HTTPS token. Omit both preview and headless for a local GTK window. Use the [browser controller](live.md) on session.tas/control or its HTTPS endpoint. The initial frame is held. The first checkpoint stays resident. Subsequent checkpoints rotate. Save machine adds a checkpoint at a held frame. Whole-machine holds last until a command, terminal interruption or failure.

1. Play, then pause after the missed Enter. Seek to or before the earlier of the two input positions. A compatible checkpoint can fall exactly on the edit frame because the input has not yet been applied.
2. Move input preserves the other channels. For a sustained correction select a key, choose Record hold and change other keys as needed. Record release forces the selected channel up. Finish recording returns subsequent frames to their original inputs. Pause and Stop take commit acknowledged rows too. During recording the displayed movie rows show the parent, with the active overrides above them.
3. With an event profile, Run to event stops at the next matching debounced observation or at the requested timeout. A recent event plus an offset can fill the seek and edit boxes. Seek before editing a past input.
4. Stop take seals the disk and journal. Wait for the host process to exit before copying the directory. Reopen into a separate session using the same QEMU build, RAM and display options.

```sh
telos libtas machine session.tas --out second.tas --target 350 --preview --headless
```

Reopen starts at the saved first boundary and loads the nearest compatible checkpoint. The source stays unchanged. The original movie.ltm is the guest boot movie. The corrected movie is exported as selected.ltm from branches/N.ltm for the head in branches/history.json. Export that file alone for independent playback. An interrupted session can still have committed branches. Only a closed and sealed session can reopen machine snapshots. An in-flight recording can leave acknowledged rows in machine.sqlite beyond the last committed branch.

For a controller-free continuation use `telos libtas machine session.tas --out replay.tas --headless --replay` with the same display and RAM configuration. The host starts at the first saved boundary and sends the entire selected movie. The continuation record separates matched samples from previously unseen samples. This shares the original boot state and cannot serve as a fresh-launch comparison.

## Observe actual game activity

For diagnostic K1 GOG runs build the matching native/shim DLL from this branch. Pass --game-trace /trusted/path/dinput8.dll to libtas run and libtas judge, or install that DLL at ~/stasis/dinput8.dll inside the dedicated guest. The source game directory must remain clean. This mode explicitly instruments game code. The native driver, input generator, arena and clock replacement remain disabled. Workers run normally unless join mode is explicitly enabled. Wine supplies actual DirectInput results. No seed or roll is forced.

engine.tsv reports cumulative WinMain gate count, rand/srand counts and order fingerprint, client and server passes, screen updates, load completion, device mask, poll ring digest and clock-provider observations. The five mask bits correspond to QPC, QPF, GetTickCount, GetSystemTimeAsFileTime and timeGetTime in the executable's import table. Each reports count and last low/high words on the main thread. Worker calls are counted separately. polls.tsv records ordered device reads and BLAKE2s-128 payload digests. Each poll is attributed to the next observed frontend boundary. A missing mapping, failed hook set, overwritten ring or unsupported device result invalidates coverage. Guest files live in the private disk. Host machine.sqlite retains observations and acknowledgements by visit, branch and input prefix.

The writable image digest excludes heap objects reached through pointers, registers and some asynchronous work. The guest snapshot intends to restore those resources too. Snapshot receipts alone cannot confirm their behavior. Single-vCPU TCG and instruction counting constrain scheduling, but external UART arrival, QEMU timers, worker order and graphics can still diverge. The preview is sampled at most about five times a second during play. Neither the preview nor the cost of machine snapshots meets a demonstrated 60 fps target. Use a separate uninterrupted capture for review.

## Protocol 2 options

Install 70-stasis.rules from native/machine in the guest's /etc/udev/rules.d and give the dedicated account dialout membership for virtio. The port name is org.kptas.movie. Use the same revision of stasis-guest and Telos on the image. With the guest shut down, a host invocation for full checkpoint diagnostics is

```sh
telos libtas machine routine.ltm --image kotor-linux.qcow2 --out author.tas \
  --virtio --listen --audit-state --headless --preview
```

* `--virtio` replaces ttyS0 with a dedicated movie port. It carries both the observations and the guest mix. `--listen` needs virtio and aplay on the Linux host. It sends checked PCM to a local process during play. A hold or seek discards queued playback. The browser gets no audio. Reopen inherits the transport and audit choice. Listening remains optional.
* `--audit-state` adds a stopped-CPU comparison for every checkpoint load, including the first checkpoint when reopening. It compares the QEMU register report, display and SHA-256 digests of ELF physical memory segments in blocks up to 16 MiB. The capacity check allows 384 KiB for legacy PC mappings. Coverage depends on QEMU's dumpable RAM. Device internals are outside these ranges. Allow another guest RAM size plus 512 MiB of free scratch space during capture. Temporary dumps contain sensitive data and can survive a crash.
* With the matching K1 GOG DLL installed, create the empty file ~/stasis/join-workers to request joined scheduling. Remove the marker for ordinary Wine scheduling. Outside a VM use `--game-trace /trusted/dinput8.dll --join-workers --non-interactive` on a linear run. Use the same tracing and worker flags on judge, which already runs non-interactively. This changes scheduling and counts as instrumentation. Keep ordinary gameplay and hands-off evidence separate.
* The dispatcher handles up to 32 concurrent executable-created workers. A grant runs one worker on its own Wine stack until a supported wait, sleep, self-suspend or exit. Readiness probes run on the waiting thread. A wake inside a tracked main-thread critical section waits for its outermost release. An unsafe yield, broken handoff or incomplete required installation stops the instrumented child. The engine record includes schedule order and a digest over worker phases, suspend counts, waits and available per-thread CRT random state. Threads inside other DLLs, dynamic imports, untracked locks and external wakeups can still change behavior or block the game.

Every machine session requests pre-HUD pixels and mixed libTAS samples on each observed frame. A non-drawing callback has no picture. The restore challenge rereads the image range, K1 fields, configured pointer chains, engine counters and library pixel and sample buffers before accepting new input. During continuation the host compares observations for the same input prefix. This can catch visible or audible divergence. QEMU restores the software machine. These checks alone cannot establish the lifetime and identity of every GL resource, Miles voice or Bink decoder. Silent samples can also hash consistently.

## Correct and recover input

Record pointer applies the chosen absolute coordinates or relative delta **every frame** until changed or finished. It preserves the original wheel and buttons unless a button override is active. Toggle focus adds or removes the libTAS focus edge on the current held frame. Later focus edges remain in the movie.

After the host has stopped, export the latest recording into a new movie with

```sh
telos libtas recover-take author.tas --out recovered.ltm
```

Recovery reads the committed parent and consecutive acknowledged rows from the latest take marker. It checks the parent identity and input prefix, keeps the untouched suffix and leaves the source directory unchanged. It requires readable SQLite and branch metadata. It cannot recover an unacknowledged input, repair corruption or reopen a partially written machine snapshot.

## Process boundaries

For a new session update both Telos installations and rebuild from a clean libTAS v1.4.8 tree with the current patch. Use `--virtio` for scripted relaunches. Previously sealed protocol 2 guests retain their older feature set on reopen. Start from selected.ltm with an updated image to use the new process receipts.

1. Pause on a blank playable row with at least one subsequent row. **Toggle restart** adds or removes an isolated libTAS `|FR|` flag and preserves a frame-rate override. A score can also supply explicit relaunch rows. An active recording commits before a restart.
2. The host requests a whole-machine checkpoint before advancing that row during editing. libTAS performs the restart and invalidates its process slots. The guest supervisor waits for a clean launcher child exit, hashes the staged mutable game directories and then releases the frontend to start the next child. The manifest remains on the private guest disk. The host stores its digest and the process ordinal with subsequent observations.
3. The incoming game must present the next movie frame with a matching launch receipt. **Run to event** can hold on `proc.up`, the first playable input in a process. The ordinary launch log records the cursor at launch, one row earlier. VM rewind can restore a prior process together with its entire guest. Editing a restart invalidates downstream checkpoints through the input prefix.
4. A clean unexpected early exit with a matching exit frame returns the editor to a compatible checkpoint on hold. During ordinary playback the editor saves before a new Alt+F4 chord. During sustained recording it uses an earlier compatible checkpoint. A missing receipt, abnormal exit, failed restore or unexpected exit during controller-free replay stops the run. There is no implicit relaunch on a chord.
5. At movie completion the guest waits for Wine, writes the final file manifest and seals the journals before reporting success. The host records the manifest digest, process count and final file digest. Replaying a completed branch compares the final file tree as well as the per-frame observations.

The launcher child and observed game PID can differ. The receipts do not prove every Wine helper stopped. The save manifest includes file modes and modification times, which can expose differences between runs. Exit cancellation requires a reviewed game-specific signal. These source changes have no runtime qualification yet.
