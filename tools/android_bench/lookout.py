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

from measure import PACKAGE, collect, prepare_dex, temperatures

ACTIVITY = "com.totkrecompandroid.TOTKRecompAndroidActivity"
REFERENCES = {
    "title": ("title-final.png", "128x46+316+137"),
    "slot": ("lookout-slot.png", "201x34+268+59"),
    "entrance": ("lookout-loaded.png", "240x125+264+88"),
    "square": ("square-ready.png", "220x90+245+60"),
}


def crop(path, region):
    return subprocess.check_output(["magick", str(path), "-resize", "760x", "-crop", region, "+repage",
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for this series")
    parser.add_argument("--refs", required=True, type=Path, help="Directory with title, manual slot and tower reference screenshots")
    parser.add_argument("--route", choices=("tower", "square", "title"), default="square")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--sdk", type=Path, default=os.getenv("ANDROID_HOME") or os.getenv("ANDROID_SDK_ROOT"))
    parser.add_argument("--serial")
    parser.add_argument("--package", default=PACKAGE, help="Android package containing the game and save")
    parser.add_argument("--max-start-skin", type=float, help="Wait in Android before each cold launch until the thermal HAL reports this skin temperature or lower")

    args = parser.parse_args()
    if not args.sdk or args.repeat < 1:
        parser.error("Supply an Android SDK and a positive repeat count")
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

    def check_start(path):
        scene = "square" if args.route == "square" else "entrance"
        if not matches(scene, refs[scene], crop(path, REFERENCES[scene][1])):
            raise RuntimeError("Starting camera does not match the " + scene + " reference")

    args.output.mkdir(parents=True, exist_ok=False)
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
            for i in range(args.repeat):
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
                screen = tmp / "screen.png"
                save_created = True
                visible = wait_for_scene(adb, "title", refs, screen)
                prefix = args.output / (args.route + "-" + str(i + 1))
                if args.route == "title":
                    result = collect(adb, package, None, prefix, still=60, deadline=visible + 30)
                else:
                    # The title defaults to Continue and the save list highlights the newest manual slot.
                    # Verify the slot's thumbnail and timestamp before accepting it.
                    time.sleep(.9)
                    shell("cmd input keyboard keyevent --duration 140 KEYCODE_K")
                    wait_for_scene(adb, "slot", refs, screen)
                    shell("cmd input keyboard keyevent --duration 140 KEYCODE_K")
                    time.sleep(1)
                    shell("cmd input keyboard keyevent --duration 140 KEYCODE_K")
                    visible = wait_for_scene(adb, "entrance", refs, screen)
                    if args.route == "square":
                        time.sleep(2)
                        shell("cmd input keyboard keyevent --duration 600 KEYCODE_S && "
                              "cmd input keyboard keyevent --duration 140 KEYCODE_1")
                    result = collect(adb, package, remote_dex, prefix, deadline=visible + 30, check_start=check_start)
                tags = ("[vk-cap] gpu ", "[post] scene ", "[totk] rendering:", "[totk] stage placement:",
                        "[vk] t=", "[vk] async:", "[vk] title FIFO", "[replay]", "[android] replay thread on",
                        "[android] render thread on")
                lines = shell("cat " + shlex.quote(log)).splitlines()
                prefix.with_suffix(".log").write_text("\n".join(line for line in lines if line.startswith(tags)) + "\n")
                result["thermal_before_launch"] = before_launch
                prefix.with_suffix(".json").write_text(json.dumps(result, indent=2) + "\n")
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
