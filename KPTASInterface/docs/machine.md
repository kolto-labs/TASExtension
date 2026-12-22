# KotOR under Wine with whole-guest rewind

Experimental source path. No guest image, executable, saves, game assets or prebuilt binaries ship here. Game determinism, state restoration, input timing and performance remain unqualified. The existing [live editor](live.md) runs without QEMU.

## Choose the restore boundary

The ordinary editor uses libTAS process slots. In machine mode, libTAS still supplies the movie clock and the game's input stream. QEMU takes internal snapshots of one offline Linux guest with a private disk. That includes the Wine client and server, open files, registry, Linux kernel, software GL, X11, audio devices and frontend. Quiescence is at a libTAS input callback. Engine code can poll multiple times between these callbacks.

The host owns the branch archive, command sequence and replay journal. The guest blocks before each input. The host consumes its observation, pauses QEMU and can now snapshot with no queued input. A load requires a new challenge response at the selected boundary, a matching prefix of earlier movie rows, virtual time, game fields and a fresh digest of the selected writable image range. The host supplies the selected branch's complete current row, including rate, pointer mode, buttons and wheel. Acknowledgement covers the frontend. Game consumption requires separate observation.

Use a **trusted, dedicated guest**. The disk and snapshots contain its entire private state. Never distribute these as movies. Keep the session on private storage with room for a full disk copy, guest RAM for every slot plus one temporary slot, dirty disk blocks, SQLite history and branch archives. No host folders, passthrough, external audio, network services or real GPU dependencies are part of this restore model. Avoid interacting with the guest desktop while editing.

## Prepare a Linux image once

Use a standalone, shut-down x86-64 qcow2 with BIOS boot, virtio disk, standard VGA, a single local X11 user, software Mesa, Wine with 32-bit support, a clean licensed KotOR install, Python 3.11+, Telos and libTAS 1.4.8. Build libTAS with Lua and the **current** [frontend patch](../native/libtas/slot-receipts.patch) including checkedDigest. Configure the dedicated account to start an X11 desktop with XDG autostart, no screen lock, a fixed resolution and no unattended changes. Keep ttyS0 free of boot messages, login prompts and other services. Give just this account serial access using the guest's serial device group. The account needs telos, wine, wineserver and libTAS on its desktop PATH.

Inside the guest, use the supplied systemd and desktop files from native/machine. Install stasis.conf under /etc/modules-load.d, stasis-movie.service under /etc/systemd/system and the executable stasis-guest under /usr/local/bin. Enable stasis-movie.service for the next boot. Install stasis.desktop in the desktop user's ~/.config/autostart. The service copies the read-only QEMU firmware movie to /run/stasis. The desktop program launches the managed session under the user account. Put a configured copy of [libtas.toml](../examples/libtas.toml) at ~/stasis/telos.toml with absolute game paths. Leave ~/.local/state/stasis/guest.tas absent in the template. Shutdown should leave the Wine template stopped.

The default observer requires K1 GOG 1.03. For another executable, provide a trusted ~/stasis/signals.json as [documented](movie-evidence.md) with an additional image_range pair of absolute address and byte count (1 through 1048576). Use --profile-sha256 on the host to require the digest of the guest's normalized signals.json, written with Python json.dumps on the parsed profile. All configured reads must be available at every gate. Supply only reviewed per-build addresses. Steam K1 and K2 layouts are still needed. K1 GOG tracing remains exclusive to that executable.

## Author a movie

On the host, install qemu-system-x86_64 with TCG, a PNG-capable monitor for previews, qemu-img and Telos. Use a movie beginning with one blank startup frame. One process per movie is supported. Opaque input fields and automatic restarts are rejected.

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

For diagnostic K1 GOG runs build the matching native/shim DLL from this branch. Pass --game-trace /trusted/path/dinput8.dll to libtas run and libtas judge, or install that DLL at ~/stasis/dinput8.dll inside the dedicated guest. The source game directory must remain clean. This mode explicitly instruments game code. The native driver, input generator, arena, worker scheduler and clock replacement remain disabled. Wine supplies actual DirectInput results. No seed or roll is forced.

engine.tsv reports cumulative WinMain gate count, rand/srand counts and order fingerprint, client and server passes, screen updates, load completion, device mask, poll ring digest and clock-provider observations. The five mask bits correspond to QPC, QPF, GetTickCount, GetSystemTimeAsFileTime and timeGetTime in the executable's import table. Each reports count and last low/high words on the main thread. Worker calls are counted separately. polls.tsv records ordered device reads and BLAKE2s-128 payload digests. Each poll is attributed to the next observed frontend boundary. A missing mapping, failed hook set, overwritten ring or unsupported device result invalidates coverage. Guest files live in the private disk. Host machine.sqlite retains observations and acknowledgements by visit, branch and input prefix.

A matching image digest excludes heap objects reached through pointers, registers and some asynchronous work. The guest snapshot intends to restore those resources too. Snapshot receipts alone cannot confirm their behavior. Single-vCPU TCG and instruction counting constrain scheduling, but external UART arrival, QEMU timers, worker order and graphics can still diverge. The preview is sampled at most about five times a second during play. Neither the preview nor the cost of machine snapshots meets a demonstrated 60 fps target. Use a separate uninterrupted capture for review.
