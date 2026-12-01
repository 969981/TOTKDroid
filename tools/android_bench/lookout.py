"""Repeat the fixed Lookout Landing route on the monitor APK with its default game controls."""
import argparse
import json
import os
import re
import shlex
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from measure import PACKAGE, collect, prepare_dex, prepare_result_dir, temperatures

ACTIVITY = "com.totkrecompandroid.TOTKRecompAndroidActivity"
REFERENCES = {
    "title": ("title-final.png", "128x46+316+137"),
    "slot": ("lookout-slot.png", "201x34+268+59"),
    "entrance": ("lookout-loaded.png", "240x125+264+88"),
    "square": ("square-ready.png", "220x90+245+60"),
}


class CameraMismatch(RuntimeError):
    pass


def crop(path, region, width=760):
    return subprocess.check_output(["magick", str(path), "-resize", f"{width}x", "-crop", region, "+repage",
                                    "-colorspace", "sRGB", "-depth", "8", "rgb:-"])


def matches(scene, expected, actual):
    if len(expected) != len(actual) or not expected:
        return False
    if scene == "title":
        mask = [i for i in range(0, len(expected), 3) if min(expected[i:i + 3]) > 230]
        return bool(mask) and sum(min(actual[i:i + 3]) > 230 for i in mask) > .84 * len(mask)
    tolerance = {"slot": 9, "entrance": 23, "square": 9}[scene]
    return sum(abs(a - b) for a, b in zip(expected, actual)) < tolerance * len(expected)


def wait_for_scene(adb, scene, refs, screenshot):
    deadline = time.monotonic() + 160
    hits = 0
    while time.monotonic() < deadline:
        with screenshot.open("wb") as image:
            subprocess.run(adb + ["exec-out", "screencap", "-p"], stdout=image, timeout=12, check=True)
        actual = crop(screenshot, REFERENCES[scene][1])
        hits = hits + 1 if matches(scene, refs[scene], actual) else 0
        if hits >= (2 if scene == "entrance" else 1):
            return time.monotonic()
        time.sleep(.65)
    raise RuntimeError("Game screen did not match the reference for " + scene)


# The Chinese system menu has separate save and load rows. Only confirm after
# verifying the selected manual slot and its timestamp in both load screens.
RELOAD = {
    "system": ("system.png", "82x56+79+137", 22),
    "manual": ("reload-menu.png", "175x26+216+36", 10),
    "confirm": ("reload-confirm.png", "173x34+212+93", 12),
}


def reload_manual(adb, shell, refs, screen):
    def key(name):
        shell("cmd input keyboard keyevent --duration 140 KEYCODE_" + name)

    def capture():
        with screen.open("wb") as image:
            subprocess.run(adb + ["exec-out", "screencap", "-p"], stdout=image, timeout=12, check=True)

    def visible(name):
        _, region, tolerance = RELOAD[name]
        actual, expected = crop(screen, region, 610), refs[name]
        return len(expected) == len(actual) and sum(abs(a - b) for a, b in zip(actual, expected)) < tolerance * len(expected)

    def highlighted(region):
        rgb = crop(screen, region, 610)
        return sum(r > 155 and g > 110 and r > b + 45 for r, g, b in zip(rgb[::3], rgb[1::3], rgb[2::3]))

    key("ENTER")
    time.sleep(.6)
    for _ in range(10):
        capture()
        if visible("system"):
            break
        key("E")
        time.sleep(.4)
    else:
        raise RuntimeError("Could not find the system tab")

    if highlighted("90x21+75+64") > highlighted("90x21+75+88"):
        key("DPAD_DOWN")
        time.sleep(.25)
    key("K")
    time.sleep(.65)
    capture()
    if not visible("manual"):
        raise RuntimeError("Could not verify the reference manual slot")
    key("K")
    time.sleep(.7)
    capture()
    if not visible("confirm"):
        raise RuntimeError("Could not verify the manual load confirmation")
    key("DPAD_UP")  # The confirmation defaults to Cancel.
    time.sleep(.25)
    key("K")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for this series")
    parser.add_argument("--refs", required=True, type=Path, help="Directory with title, manual slot and tower reference screenshots")
    parser.add_argument("--route", choices=("tower", "square", "title"), default="square")
    parser.add_argument("--hot", action="store_true", help="Warm up with two square routes, then reload the manual save in the same game process for every timed run")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--sdk", type=Path, default=os.getenv("ANDROID_HOME") or os.getenv("ANDROID_SDK_ROOT"))
    parser.add_argument("--serial")
    parser.add_argument("--package", default=PACKAGE, help="Android package containing the game and save")
    parser.add_argument("--max-start-skin", type=float, help="Wait in Android before each cold launch until the thermal HAL reports this skin temperature or lower")

    args = parser.parse_args()
    if not args.sdk or args.repeat < 1:
        parser.error("Supply an Android SDK and a positive repeat count")
    if args.hot and (args.route != "square" or args.max_start_skin is not None):
        parser.error("--hot requires the square route and continuous on-device warm-up")
    package = args.package
    if not re.fullmatch(r"[a-zA-Z0-9_.]+", package):
        parser.error("Invalid Android package")
    adb = [str(args.sdk / "platform-tools/adb")]
    if args.serial:
        adb += ["-s", args.serial]

    def shell(command):
        return subprocess.check_output(adb + ["shell", command], text=True, timeout=30).strip()

    if shell("am get-started-user-state 0") != "RUNNING_UNLOCKED":
        raise RuntimeError("Unlock the phone before starting this benchmark")
    scenes = ["title"] if args.route == "title" else ["title", "slot", "entrance"]
    if args.route == "square":
        scenes.append("square")
    refs = {scene: crop(args.refs / REFERENCES[scene][0], REFERENCES[scene][1]) for scene in scenes}

    if args.hot:
        refs.update({k: crop(args.refs / name, roi, 610) for k, (name, roi, _) in RELOAD.items()})

    def check_start(path):
        scene = "square" if args.route == "square" else "entrance"
        if not matches(scene, refs[scene], crop(path, REFERENCES[scene][1])):
            raise CameraMismatch("Starting camera does not match the " + scene + " reference")

    prepare_result_dir(args.output, require_new=True)
    token = uuid.uuid4().hex
    folder = "lookout-bench-" + token
    remote_dex = "/data/local/tmp/lookout-" + token + ".jar"
    files = "/sdcard/Android/data/" + package + "/files/"
    log = files + folder + ".log"
    records = []
    save_created = False
    with tempfile.TemporaryDirectory(dir=args.output) as tmp:
        tmp = Path(tmp)
        try:
            if args.route != "title":
                jar = tmp / "route.jar"
                prepare_dex(args.sdk, jar)
                subprocess.run(adb + ["push", str(jar), remote_dex], check=True)
                shell("chmod 444 " + remote_dex)
            warmups = 2 if args.hot else 0
            screen = tmp / "screen.png"
            session_pid = None
            for i in range(warmups + args.repeat):
                if i < warmups:
                    prefix = args.output / f"warmup-{i + 1}"
                else:
                    prefix = args.output / f"{args.route}-{i - warmups + 1}"
                if args.hot and i:
                    if session_pid != shell("pidof -s " + package):
                        raise RuntimeError("The game restarted between warm runs")
                    reload_manual(adb, shell, refs, screen)
                else:
                    shell("am force-stop " + package)
                    before_launch = temperatures(shell)
                    if args.max_start_skin is not None:
                        until = time.monotonic() + 600
                        while before_launch.get("SKIN", float("inf")) > args.max_start_skin:
                            if "SKIN" not in before_launch or time.monotonic() > until:
                                raise RuntimeError("The device did not reach the requested starting skin temperature")
                            time.sleep(10)
                            before_launch = temperatures(shell)
                    env = "LARECOMP_NO_LAUNCHER=1,LARECOMP_SAVE_DIR=" + folder + ",LARECOMP_SAVE_SEED=save,LARECOMP_LOG_FILE=" + log
                    shell("am start -W -n " + package + "/" + ACTIVITY + " --es env " + shlex.quote(env))
                    save_created = True
                    visible = wait_for_scene(adb, "title", refs, screen)
                    session_pid = shell("pidof -s " + package)
                    if args.route != "title":
                        time.sleep(.9)
                        shell("cmd input keyboard keyevent --duration 140 KEYCODE_K")
                        wait_for_scene(adb, "slot", refs, screen)
                        shell("cmd input keyboard keyevent --duration 140 KEYCODE_K")
                        time.sleep(1)
                        shell("cmd input keyboard keyevent --duration 140 KEYCODE_K")
                if args.route == "title":
                    result = collect(adb, package, None, prefix, still=60, deadline=visible + 30)
                else:
                    settle = 90 if args.hot and i == 0 else 30
                    # A first-time shader build can swallow the initial movement input.
                    # Retry placement only before the first unscored warm-up.
                    attempts = 2 if args.hot and i == 0 else 1
                    for attempt in range(attempts):
                        visible = wait_for_scene(adb, "entrance", refs, screen)
                        if args.route == "square":
                            time.sleep(2)
                            shell("cmd input keyboard keyevent --duration 600 KEYCODE_S && "
                                  "cmd input keyboard keyevent --duration 140 KEYCODE_1")
                        try:
                            result = collect(adb, package, remote_dex, prefix, deadline=visible + settle, check_start=check_start)
                            break
                        except CameraMismatch:
                            if attempt + 1 == attempts:
                                raise
                            reload_manual(adb, shell, refs, screen)
                    if result["pid"] != session_pid:
                        raise RuntimeError("The game restarted after loading the save")
                    result.update(save="Lookout Landing Skyview Tower manual", seconds_after_entrance=settle, same_process=args.hot)
                tags = ("[vk-cap] gpu ", "[post] scene ", "[totk] rendering:", "[totk] stage placement:",
                        "[vk] t=", "[vk] async:", "[vk] title FIFO", "[replay]", "[android] replay thread on",
                        "[android] render thread on")
                lines = shell("cat " + shlex.quote(log)).splitlines()
                failures = ("GLSL compile failed", "graphics pipeline failed", "VK_ERROR_DEVICE_LOST")
                if any(failure in line for line in lines for failure in failures):
                    raise RuntimeError("A shader compilation, pipeline or device error occurred")
                prefix.with_suffix(".log").write_text("\n".join(line for line in lines if line.startswith(tags)) + "\n")
                result["thermal_before_launch"] = before_launch
                prefix.with_suffix(".json").write_text(json.dumps(result, indent=2) + "\n")
                if i >= warmups:
                    records.append(result)
        finally:
            shell("am force-stop " + package)
            # Both temporary names contain only this invocation's fresh UUID.
            shell("rm -f " + shlex.quote(log) + " " + remote_dex)
            if save_created and shell("test -d " + shlex.quote(files + folder) + " && echo yes || true"):
                shell("am start -W -n " + package + "/" + ACTIVITY + " --es env LARECOMP_CLEAN_BENCH_SAVE=" + folder)
                for _ in range(20):
                    if not shell("test -d " + shlex.quote(files + folder) + " && echo yes || true"):
                        break
                    time.sleep(.25)
                else:
                    print("The game could not remove its temporary save " + folder, flush=True)
    total = sum(record["frames"] for record in records)
    seconds = sum(record["seconds"] for record in records)
    summary = {"route": args.route, "repeat": len(records), "frames": total, "seconds": seconds,
               "fps": round(total / seconds, 3), "runs": [record["fps"] for record in records]}
    if args.hot:
        summary["warmup_runs"] = warmups
        summary["all_above_30"] = all(r["frames"] > 30 * r["seconds"] for r in records)
    summary["phases"] = {}
    for label in records[0]["phases"]:
        phases = [record["phases"][label] for record in records]
        frames = sum(phase["frames"] for phase in phases)
        duration = sum(phase["seconds"] for phase in phases)
        summary["phases"][label] = {"frames": frames, "seconds": duration, "fps": round(frames / duration, 3)}
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
