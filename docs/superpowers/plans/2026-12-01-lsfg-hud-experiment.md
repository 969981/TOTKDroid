# LSFG HUD separation experiment

> Experimental work explicitly requested on a local branch. Implement inline; retain the existing renderer as the default and fallback.

**Goal:** Feed LSFG a scene without the stamina wheel, NPC labels, hearts or minimap, then composite the current original HUD over generated scenes.

**Architecture:** Recognize the observed TOTK 1.4.3 scene composite and final copy shaders. Snapshot the scene immediately after the composite draw. Replay each subsequent eligible UI draw immediately onto black and white float targets, preserving its GPU bindings. Their difference measures background transmission, including additive draws. Encode the clean float scene reversibly into LSFG's RGBA8 input; decode generated scenes and combine with the HUD in linear space. Replay the game's final copy/conversion shader with a replacement input into each generated output, preserving its color conversion.

**Constraints:** Opt in with `LARECOMP_LSFG_HUD=1`; no extra engine updates; no CPU image readback in the render path; same-frame capture only; unsupported blend/depth/feedback/target mutation invalidates the capture and falls back. No APK replacement or save deletion for verification.

**Review focus:** early stamina draws share a pass with the scene; UI interleaves offscreen minimap passes; additive blending; transient descriptor lifetime across submissions; resized targets, missing composite, and menus must fall back.

- [x] Add host tests for capture lifecycle, invalidation, safe blend rules and frame freshness; observe failure before implementation. Compile the real encoding/composition shaders on Odin 3.
- [x] Implement policy helpers and shaders; run the tests and LSFG scheduling smoke checks.
- [x] Add immediate GPU UI capture and saved final-copy draw replay; connect scene input and generated output handling to framegen and present.
- [x] Cross-compile the Android native library using the installed toolchain and the existing APK's dependency libraries, restoring required headers locally.
- [x] Review resource lifetime/state handling, validate an isolated test APK on Odin 3, and record actual results and limitations.

Ruling: use the current directory on a new local branch, as requested; do not create an additional worktree. No subagents: the instructed haiku/sonnet/opus models are not available in this session.

Implementation findings:

- Font vertex shaders read glyph instances from GPU memory; read-only access is replayable immediately. Stores remain disallowed.
- The game's final output view is `VK_FORMAT_R8G8B8A8_SRGB` over an RGBA8 image. Generated outputs need mutable format and an attachment-only sRGB view; the storage view stays UNORM.
- Every NVN list is submitted by `vk_execute_now` before presentation. Generate and composite inside the final-copy hook, and cache only finished image references for present. Never extend transient descriptor lifetime implicitly.
- Generic copy shader `541c3f6c644a6d2a` also downsamples to 72x72; require the final target to match the scene extent.
- HUD blend `DST_COLOR / SRC_ALPHA` is affine too. The background coefficient can exceed one, so it must not be clamped to one.
- After generated outputs have been recorded, clearing/recycling the original scene does not invalidate them; modifying the final display image still does.

Validation and build notes:

- Host policy regression test: `python tools/test_hud_layers.py`.
- Android native library: CMake/Ninja cross-build with NDK `30.0.16248370`, CMake `3.30.4`, API 30; dependencies from the installed 0.5.2-beta APK and pinned headers. Build artifacts/logs are in ignored `build/hud-build/`.
- Both GLSL shaders compile through the installed shaderc on Odin 3. A production LSFG pacer smoke test covers 2x, 4x and recovery after a long frame.
- The existing `test_descriptor_plan.py` fails on both this branch and unmodified base `11e5108`: its generated fixture omits `VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER_DYNAMIC` and `CBPATCH_BUFFER_INDEX`. This unrelated test was not changed.
- Ordinary Gradle packaging was blocked by the wrapper distribution download timing out. The isolated device test APK reuses the installed APK's Java/resources, replaces the freshly built native libraries, and changes only its manifest package/label/version before signing. It installs as `com.totkrecompandroid.hudtest` / `TOTKDroid HUD Test`; the source Gradle build also supports `-PtotkHudTest=true` for a side-by-side debug build.
- Test game modules, settings, DLL and driver are copies. The test save is seeded into `/data/user/0/com.totkrecompandroid.hudtest/files/hud-save`; original saves are not used for writes.
- Odin 3 / Turnip Gen8 V39, original 30 FPS and LSFG 2x: from frame 960 (`split 485, fallback 476`) through frame 3840 (`split 3365, fallback 476`), every original world frame used the split input. The overlay showed approximately 30 -> 60 FPS. A 600 ms sprint produced a visible, intact stamina wheel; this screenshot alone does not establish motion quality over time.
- Opening inventory switched to fallback (`phase 0`), displayed the menu successfully, and did not crash. Screenshots, signed isolated APK and logs are under `build/hud-build/` (ignored).

Experimental limits: only the observed TOTK 1.4.3 composite/copy signatures are recognized; unsupported render states fall back. HUD content/position still updates at the game's original rate. The reversible bounded encoding is quantized to RGBA8, and float black/white accumulation has finite precision; color/edge artifacts and extra GPU cost need broader visual/performance testing.
