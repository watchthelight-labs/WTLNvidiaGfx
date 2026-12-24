# NvGfx fork notes
<!-- <wtl> fork: nvgfx | author: watchthelight </wtl> -->

The `nvgfx` branch is NullMoth's 2.1.0 plus the changes in the README table. This file is the index of what the fork adds and how to switch it. The reasoning behind each change is in `notes/`.

## Branches and versions

- `main`: upstream as pulled (tags `v2.1.0` .. `v2.4.3`).
- `nvgfx-2.6.2` (current, default, booted 2026-10-27 as 2.6.2-nvgfx.1): the fork's changes on top of the upstream 2.6.2 tag, packages labelled
  `2.6.2-nvgfx.N` (REF = NullMoth's 2.6.2 pkgroot). It carries everything from `nvgfx-2.5.3` and `cache-write-async`,
  adds the HiDPI flag on scaled modes (#354), puts back app samplers that a shader's own sampler displaced (#363), and
  takes GeekAudio's translator PR #385 (MPS depthwise convolution). `nvgfx-2.5.3` (2.5.3-nvgfx.1, booted 2026-10-22)
  stays for reference.
- `nvgfx-2.4.3`: the fork's changes on top of the upstream 2.4.3 tag, packages labelled `2.4.3-nvgfx.N`
  (`package.sh` writes the label into `NVGFX-VERSION`, REF = NullMoth's 2.4.3 pkgroot). 2.4.3 brought upstream's own
  fix for the thread_call pile-up (#295, every NVRMFB callback runs one at a time) and the merged PR 294 (AIR digest
  kept on the text), so the fork's digest half is upstream's now and only the per-module memo stays ours. The branch
  also carries the boot hold fix (`nvrmholdcap`). Earlier: `nvgfx-2.4.1` (2.4.1-nvgfx.1). It carries everything from
  `nvgfx-2.3.7`: the build harness (`build/nvgfx`), the NVRM power glue (`nvrmtgp` 115 W, `nvrmgps`/`nvrmnvpcf`,
  `nvrmphysctl`), the WindowServer shader-cache fallback, the plugin work from the 2.3.7 branch (a function that calls
  through a visible or intersection function table waits for its pipeline link; the per-module work of
  newFunctionWithName is kept across libraries; the commit-time ahead pass runs on its own queue; one framebuffer-fetch
  descriptor set per pass; refused pipeline links are remembered; CPU-written IOSurfaces upload asynchronously at
  bind; a repeated setRenderPipelineState inside a pass is skipped; the render encoder keeps its sampler-variant
  choice), the Dock badge mip fill, the unbound-slot sampler, and upstream PR 273 (Leaf-lsgtky: scaled desktop modes at
  the head viewport) ahead of its merge. For the 2.4.1 base: the fork's own `_PSR` answer to `nv_acpi_get_powersource`
  is gone (2.4.1 reads the battery service itself; `nvrmgps`/`nvrmnvpcf`/`nvrmtgp` still answer notebook and battery
  from ACPI), the harness links upstream's `nv_xnu_power.cpp`, and the TGP tick refreshes the power source itself.
  Every fork hunk is marked with `<wtl>` comment tags. Older branches: `nvgfx-2.3.7` (2.3.7-nvgfx.1),
  `nvgfx-2.3.5` (2.3.5-nvgfx.1 to .3).
- `nvgfx`: our changes on top of the upstream 2.1.0 tag (`2.1.0-nvgfx.N`, last tested `2.1.0-nvgfx.20`). Kept for the
  trace tooling on `dock-trace` and as the rollback.

## Boot-args added by the fork

All default off. With none set, the only differences from upstream are the two behaviours listed below the table.

| Boot-arg | Kext | Effect |
|---|---|---|
| `nvrmtgp=1` | NVRM | at boot on AC, put the GSP in TGP mode (115 W on the RTX 5070 Laptop instead of the 50 W default) and follow the charger afterwards (`ExternalConnected` of the battery service; a machine without one counts as on AC). It also answers the notebook and battery questions from ACPI, as `nvrmgps` and `nvrmnvpcf` do |
| `nvrmgps=1` | NVRM | answer the GPS `_DSM` on the GPU node, so the RM's platform request handler finds GPS_2X |
| `nvrmnvpcf=1` | NVRM | answer the NVPCF `_DSM` on `\_SB.NPCF`, as Linux does |
| `nvrmphysctl=1` | NVRM | root-only control escape (0xE4) used by `nvgfx-smi --phys`; with it `nvgfx-smi` can send any RM control, including ones that change the GPU. Some controls carry pointers, so with it root can read and write kernel memory: for test machines only |
| `nvregdwords=<Key=Value;...>` | NVRM | NVIDIA registry options for RM (as `NVreg_RegistryDwords`). `RmGspTimeoutClassification=0` here turns off the GSP timeout classification below |
| `nvrmholdcap=<s>` | NVRM | ceiling for the boot hold while the bring-up is still running (40 to 600 s, default 120; upstream releases the hold at settle + 40 s regardless, which loses the desktop when the GSP bring-up is slow) |

## Behaviour that is on without a boot-arg

These changes on the `upstream-ports-r2` line apply to every user. Each one was compiled and tested on a host only, not run on hardware.

- GSP timeout classification (`RmGspTimeoutClassification=1`, RM's default is off). A GSP whose heartbeat is dead fails the GPU at the first RPC timeout (6 s) instead of the third. Risk: the heartbeat age comes from the GPU timer, and nothing has shown on hardware that the port reads it right. If it reads wrong, a healthy GSP can be called dead and the GPU is failed too early. Turn it off with the boot-arg `nvregdwords=RmGspTimeoutClassification=0`.
- Boot guard: NVRM counts each start in the NVRAM variable `nullmoth-nv-starts`, and two starts in a row that never lit a display turn the driver off for the next boot. The first reader of a boot keeps its answer in the registry until the next boot, so all kexts agree within one boot. To get the driver back after the guard tripped, delete the counter (`nvram -d nullmoth-nv-starts`, as root) and restart. This works from the next boot only: deleting the counter and reloading a kext in the same boot does not change the answer. The boot-arg `-nvoff` does the opposite and keeps the driver off.

Upstream's own boot-args (`nvfb`, `nvaccel`, `nvfbheads`, `nvrmacpibl`, `-nvrmnoflip`, `-nvaccelnoheadless` and the rest) are unchanged.

## Sysctls

- `debug.nvgfx_tgp_*`: TGP mode state and the last control results.

## Environment switches (plugin)

Read from `/Library/GPUBundles/nvmtl/nvrm610.conf` in release builds, since the plugin unsets `NVMTL_*` variables at load.

| Switch | Effect |
|---|---|
| `NVMTL_NO_SAMPLER_RESTORE=1` | a shader's own sampler stays in the app's sampler slot after the draw (before 2.6.2-nvgfx.1) |
| `NVMTL_NO_PSO_SKIP=1` | a repeated setRenderPipelineState inside a pass is applied again |
| `NVMTL_NO_SV_MEMO=1` | the render encoder looks its sampler variant up on every draw |
| `NVMTL_CACHE_SYNC_IO=1` | shader cache writes go back on the calling thread (before 2.5.3-nvgfx.2) |
| `NVMTL_NO_POOL_REUSE=1` | upstream switch: command pools and address pages are created and destroyed per commit instead of being kept behind the completion witness; set on the test machine since 2026-10-20 as the workaround for the per-process backend shutdown below |

## Where things are

| Path | What |
|---|---|
| `plugin/nvmtl_vk.c`, `plugin/nvmtl_vk.h` | sampler restore (#363), buffer memory types for buffer textures on Intel |
| `plugin/NVMTLObjects.m` | encoder: repeated pipeline binds skipped, sampler variant memo, heap texture swizzle |
| `plugin/NVMTLLibraryLoad.m` | shader cache fallback folder |
| `kexts/NVRM/accel/nvrm-accel.cpp` | dirty-mark accounting, parked VRAM re-wiring |
| `kexts/NVRM/nvrm_power.cpp`, `nvrm_physctl.c`, `nvrm_physctl_abi.h` | TGP mode, platform `_DSM`s, control escape |
| `kexts/NVRM/os-xnu.cpp`, `os-xnu2.cpp`, `NVRM.cpp` | the glue the harness needed to rebuild NVRM from source |
| `nvk/nvgfx/01-nv_push-opencl.patch` | one build fix on top of NullMoth's NVK patches |
| `build/nvgfx/` | build scripts, the NVRM harness, comparison tools, `package.sh` |
| `kexts/NVRMFB/fb/nvrm-fb.cpp` | scaled modes marked valid for the HiDPI list (#354) |
| `tools/nvgfx-smi`, `tools/nvgfx-burn` | GPU telemetry (and raw RM controls with `--ctrl` and `--phys`), load generator |
| `tools/nvgfx-boost` | LaunchDaemon that holds or drops the GPU boost request; `install.sh` sets `BOOST=0` in `nvrm610.conf` |
| `notes/` | the working notes behind each change |

## Measured on the test machine

RTX 5070 Laptop (`10DE:2D18`), 2560x1600 at 165 Hz, macOS 26.7.1 (25G241), OpenCore 1.0.8, package 2.1.0-nvgfx.20:

- Metal 3 device, accelerated desktop, Liquid Glass renders.
- Present path: flips latched at the panel rate (165/s), window drags about 148 fps; shipped 2.1.0 on the same machine did about 54.
- Power: 115 W enforced with `nvrmtgp=1` (VBIOS default 50 W; Windows runs the same GPU at 115 W with Dynamic Boost).
- Terminal overdraw from 2.1.0: gone since nvgfx.1.
- Geekbench 6.7.1 Metal: 103094 on 2.4.3-nvgfx.1 (2026-10-20, https://browser.geekbench.com/v6/compute/6944564);
  Background Blur completes here (upstream #292 reports a hang at that subtest on other machines).
- WindowServer CPU after boot: normal since nvgfx.20 (before: about 150 % while it re-translated every shader).
- Still wrong (2026-10-20): Terminal.app and iTerm2 froze for good three times in two hours under heavy text output.
  The plugin logged "vk: completion witness missing; disabling backend and retaining all in-flight resources" in the
  process (upstream `nvmtl_vk_submit_finish`, unchanged here), every later command buffer was nil and CoreAnimation's
  CG glyph queue waited forever. Workaround: `NVMTL_NO_POOL_REUSE=1` in nvrm610.conf (not yet proven).
- Still wrong: the Dock's blur draws as blocks (a WindowServer framebuffer-fetch problem, under investigation with the trace switches).

## Credit

All of the driver is NullMoth's work unless a commit on the `nvgfx` branch says otherwise. The full upstream history is kept here unchanged. Bug reports and fixes that apply to everyone go to NullMoth first.

Required Notice: Copyright (c) 2026 NullMoth Systems (https://nullmothsystems.com)

Distributed under the PolyForm Noncommercial License 1.0.0 (`LICENSE`, https://polyformproject.org/licenses/noncommercial/1.0.0): noncommercial use only. Third-party parts keep their own terms, listed in `NOTICE`.
