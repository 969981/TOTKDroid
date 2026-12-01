# MT6899 performance on the iQOO Z10 Turbo

The device measurements on this page were recorded on the MT6899 optimization series based on upstream `154c3d9`.

This page records the earlier reduced-detail profile. The native-quality branch has its own default settings and physical measurements. [Original-quality benchmark](FPS-MT6899-NATIVE.md)

Tears of the Kingdom 1.4.3 was tested on a physical iQOO Z10 Turbo running Android 16 with the stock Mali-G720 MC7 r49p1 driver. The phone was on USB power. The side-by-side monitor package `com.totkrecompandroid.monitor` was launched normally, with automatic frame rate, dynamic internal resolution, SGSR 1 and frame generation off.

| Scene | Seconds | Displayed frames | Average FPS | Two-second FPS range |
| --- | ---: | ---: | ---: | ---: |
| Animated title with Continue selected | 90.00 | 5,402 | 60.02 | 59.5–60.5 |
| First minute after the tower entrance appeared | 60.03 | 1,841 | 30.67 | 29.5–37.0 |
| Lookout Landing Skyview Tower entrance, no input | 120.01 | 3,673 | 30.61 | 28.0–38.0 |
| Walking off the pad and panning across the settlement | 60.01 | 1,506 | 25.09 | 20.5–28.5 |
| Continuing to walk and turn in the streamed-in square | 60.02 | 1,671 | 27.84 | 21.0–30.5 |

The manual save was the Lookout Landing Skyview Tower slot. The first-minute sample includes streaming after the loading screen. The two-minute tower sample starts at the saved viewpoint with no touch input. Gameplay, weather and NPCs continue during the sample. The next two one-minute samples include touch movement and camera turns, first on leaving the tower and then in the already-visible square. All samples use the same installed APK and manual save. On the first trip into the rainy square, 11 of 30 two-second windows fell below 25 FPS. Before the title changes, the native present counter averaged 29.36 FPS on the mural. The original tower viewpoint averaged 17.84 FPS after the title changes and before the field tuning.

## Rendering settings

On MT6899, automatic output with dynamic internal resolution uses up to 1080 lines on the title and 720 lines in the world. On this 2800 × 1260 display that gives 2400 × 1080 and 1600 × 720 output. The internal scene can fall to 1200 × 538 and 800 × 358 respectively, then SGSR 1 upscales it. Explicit output sizes are available in Video. The tested setup uses one sun shadow cascade, 256-pixel sun shadow maps, one shadow-casting point light at a time and a 5 km far-plane cap.

In the automatic world profile, software-decoded BC textures with mipmaps and dimensions of at least 512 × 512 start at their second mip when they are sampled 2D materials. Choosing a fixed resolution or disabling RAM saving restores the normal mip selection at the next launch. The texture converter packs the ASTC weights in words. On this phone, 1,048,576 synthetic BC1 blocks produced byte-identical ASTC output for all three BC1 modes. The median single-core conversion time across three runs fell from 666.32 ms to 67.81 ms.

## Measurement

The final figures use the actual-present timestamps from the game's foreground SurfaceView in Android SurfaceFlinger. The collector polls the 128-entry latency history, requires an overlapping sample between polls, and counts distinct presentation timestamps. FPS is the displayed frame count divided by elapsed presentation time. Two-second ranges use adjacent, non-overlapping wall-clock windows. The baseline native counters and final display timestamps are recorded separately.
