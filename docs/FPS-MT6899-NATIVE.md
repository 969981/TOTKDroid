# MT6899 frame timing at the original image settings

The device measurements on this page were recorded on the MT6899 optimization series based on upstream `154c3d9`. After rebasing onto `2b77f91`, verification included the Android arm64 release library, a byte comparison of 4,194,304 BC1 blocks against the upstream reference encoder, and the shader, descriptor and write-back regressions.

The physical test device is an iQOO Z10 Turbo (MT6899, Mali-G720 MC7) running Tears of the Kingdom 1.4.3 in the Android monitor build. The display is 2800 × 1260. Automatic output on this model is 2400 × 1080. The original dynamic internal resolution remains active. The renderer logged a 1400 × 627 scene upscaled with SGSR 1. The game controls its shadow resolution, cascade count, point lights and far plane. Its FXAA and the full texture mip chains are enabled. Frame generation is off.

## Warm Lookout Landing square at 30 FPS

The optimized monitor APK was installed on the iQOO Z10 Turbo. The frame-rate setting was 60. Every other byte of the device's settings file matched the earlier original-quality configuration. The world scene logged 1400 × 627 with SGSR 1 output at 2400 × 1080. The game's FXAA, full texture mip chains, shadows, lights and view distance were retained. Frame generation was off.

| Series and round | Displayed frames | Walk 5 s (FPS) | Turn 5 s (FPS) | Combined FPS |
| --- | ---: | ---: | ---: | ---: |
| First, 1 | 306 | 30.400 | 30.800 | 30.600 |
| First, 2 | 315 | 31.000 | 31.994 | 31.497 |
| First, 3 | 312 | 30.800 | 31.575 | 31.188 |
| Repeat, 1 | 320 | 31.394 | 32.593 | 31.994 |
| Repeat, 2 | 314 | 30.800 | 32.000 | 31.400 |
| Repeat, 3 | 316 | 31.000 | 32.187 | 31.594 |

Each series started a new game process and used two unscored warm-up routes. The first warm-up started 90 seconds after entering the tower and the second started after 30 seconds. Within each series the suite reloaded the same Lookout Landing Skyview Tower manual slot in-game before every run, pointed the camera into the square and waited 30 seconds from entry. It verified the starting camera, held forward for five seconds, then held the right camera stick for five seconds. Each series kept one game PID and ran continuously. The unscored warm-ups averaged 27.58 and 27.30 FPS in the first series, and 27.30 and 29.50 FPS in the repeat.

The first series displayed 933 frames in 30.005 seconds (31.095 FPS). The repeat displayed 950 frames in 30.004 seconds (31.662 FPS). Across the six timed runs the skin sensor read 42.12–43.38 °C, the SoC sensor read 66.85–70.73 °C, and Android reported thermal status 1. A separate 60-second animated title measurement on the same APK displayed 3,612 frames in 60.0143 seconds (60.186 FPS).

The Vulkan recorder can queue classic render-pass commands. The renderer reuses sampled texture views and learns which passes need a vertex-stage wait or writable depth/stencil storage. Sample-only images uploaded before graphics can use a narrower wait. Render targets with one legal view format can use an immutable image format. Shader translation folds statically known zero driver constants, sizes constant-indexed uniform declarations to their actual reads and uses a 32-bit add when the guest reads only the low word. The runtime keeps the game's floating-point precision and render settings.

Set the frame-rate limit to 60 and keep the original image settings. Capture your own reference PNGs in `android/out/lookout-references/`. Use `title-final.png` for the title, `lookout-slot.png` for the selected manual slot, `lookout-loaded.png` for the tower entrance and `square-ready.png` for the outward-facing starting camera. For hot runs, add `system.png`, `reload-menu.png` and `reload-confirm.png` from the Chinese system tab, manual slot selection and load confirmation. The runner checks the slot thumbnail and timestamp against these images.

The runner places a Git ignore file in each new results directory so that screenshots, logs and per-frame records stay local. For standalone measurements in an existing directory, use `android/out/`.

```sh
python3 tools/android_bench/lookout.py android/out/my-warm-square \
  --sdk "$ANDROID_HOME" --refs android/out/lookout-references \
  --route square --hot --repeat 3
```


## Earlier 25 FPS release measurements

The monitor build with FIFO title pacing was installed as `com.totkrecompandroid.monitor`. The animated title displayed 3,607 frames in 60.0137 seconds, averaging **60.10 FPS**. Its consecutive two-second windows ranged from 57.5 to 60.5 FPS. The driver reported a 16.616 ms display cycle. The game's 60 Hz title follows the live FIFO swapchain's display sync at this refresh rate. Other refresh rates, non-FIFO presentation and interrupted presentation keep software pacing.

| Route on the installed APK | Runs (FPS) | Combined FPS | Walk / turn (FPS) |
| --- | --- | ---: | ---: |
| Out into the square, consecutive launches | 25.60, 25.90, 26.40 | **25.97** | 26.00 / 25.93 |
| Into the tower, consecutive launches | 26.80, 27.59, 27.89 | **27.43** | 29.93 / 24.93 |

The square runs displayed 779 frames in 30.001 seconds of input. The tower runs displayed 823 in 30.006 seconds. Across the square runs the skin sensor reached 44.39 °C, and Android reported thermal status 2. All six ten-second route averages exceeded 25 FPS.

## Repeatable route

Each run starts a fresh game process. The benchmark uses a private copy of the original save and confirms the Lookout Landing Skyview Tower manual slot against its thumbnail. Once the tower entrance appears, the game has 30 seconds to settle. The tower route keeps the saved heading. The square route backs down for 600 ms and recentres the camera for 140 ms before the warm-up ends. The suite checks a screenshot of the initial camera immediately before starting the timed input.

The Android input helper holds the left stick forward using the default W binding for five seconds and then turns the right stick right using keypad 6 for five seconds. Both keys are released on the phone. The two Android monotonic time intervals delimit the benchmark. The collector counts distinct actual presentation timestamps on the foreground game's SurfaceView, verifies that consecutive samples overlap, and saves a CSV, before/after screenshots, and a JSON record. The overall FPS is total presented frames divided by the combined duration of the two inputs. Real-time input means the final heading may differ between builds.

Run a series on the prepared device from the repository root. The local reference directory contains the title, manual slot, tower entrance and outward-facing camera screenshots. Each output directory must be new.

```sh
python3 tools/android_bench/lookout.py android/out/my-lookout-test \
  --sdk "$ANDROID_HOME" \
  --refs android/out/lookout-references --route square --repeat 3
```

Use `--route tower` for the saved heading or `--route title` for the animated title. A title run records 60 seconds after a 30-second warm-up. The standalone `tools/android_bench/measure.py` runs the same timed inputs against a scene that is already open. The suite requires a JDK, Android SDK build tools, Python 3 and ImageMagick. It defaults to the side-by-side monitor package. Pass `--package com.totkrecompandroid` for a regular Gradle install with the same manual save. Use `--max-start-skin 40` for a temperature-matched cold-start series. It waits on the Android home screen before each launch and records the HAL readings before launch, immediately before input, and after the sample.

## Physical comparison

| Route | Original runs (FPS) | Original combined FPS | Original walk / turn (FPS) |
| --- | --- | ---: | ---: |
| Into the tower | 20.60, 19.20, 17.90 | 19.23 | 25.33 / 13.13 |
| Out into the square | 15.80, 14.70, 14.20 | 14.90 | 16.00 / 13.80 |

The original comparison uses the earlier signed monitor APK and the same save, controls and 30-second delay. Its start screenshots were captured during the warm-up. The later suite also checks the camera immediately before input.

The preceding render-recorder build used the same gameplay recording and scheduling code. With the skin temperature at or below 40 °C before each launch, the original build displayed 158 frames in one square run (15.80 FPS, 16.80 walking and 14.80 turning). That build displayed 784 frames across three runs lasting 30.002 seconds in total. Its starting skin temperatures were 39.92, 39.75 and 39.90 °C. Each run reached roughly 42 °C by the start of the timed actions.

| Before the final title-pacing change | Individual FPS | Combined FPS | Walk / turn (FPS) |
| --- | --- | ---: | ---: |
| Into the tower, consecutive launches | 28.00, 27.70, 28.30 | 28.00 | 30.00 / 26.00 |
| Into the square, temperature-matched launches | 25.90, 26.00, 26.50 | 26.13 | 26.27 / 26.00 |
| Into the square, consecutive launches | 26.90, 25.70, 25.70 | 26.10 | 26.13 / 26.07 |
| Animated title after the tower series | 59.73 | 59.73 | 60 seconds with no input |

The three consecutive square runs began the timed input between 43.75 and 43.85 °C at the skin sensor. The slowest of those runs was 25.70 FPS.

An intermediate full-quality build averaged 26.46 FPS into the tower and 23.03 into the square across three consecutive launches per route. Its separate 60-second title sample averaged 59.86 FPS. Those results preceded the change to recording Vulkan commands on separate performance cores.

## Renderer changes

The MT6899 renderer shares compatible Vulkan descriptor and pipeline layouts, reuses descriptor update templates, retains the unchanged shader stage's bindings, and groups contiguous changed vertex bindings. The shader's dynamic uniform offsets are still supplied per stage and draw. Read-only zero uniforms and default vertex attributes share a GPU buffer. The NVN translation thread uses the 3.25 GHz prime core. Vulkan command recording runs on the three 3.0 GHz cores. The producer and recorder preserve command order and can overlap two frames of work. On this device, the default recorder spins briefly (350 µs) before sleeping, uses an 8 ms budget between render passes and lets long passes finish without an extra timed submission in the middle. Submeshes in the same physical index buffer can retain their binding by supplying `firstIndex` to the draw. The software-paced title can wait directly for the emulated vsync signal.

The software BC1-to-ASTC conversion precomputes the packed weights for five texels at a time. In five alternating single-core runs on this phone, 1,048,576 blocks took a median of 41.61 ms before and 12.19 ms after this change. All 16,777,216 output bytes matched. The host decoder also accepted a million blocks across all three modes, with identical alpha. These timings measure texture conversion alone.
