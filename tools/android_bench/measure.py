"""Measure 5 s forward + 5 s right turn using guest-visible keys and actual SurfaceFlinger presentation times."""
import argparse
import bisect
import csv
import json
import os
import re
import shlex
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

PACKAGE = "com.totkrecompandroid.monitor"


def prepare_result_dir(directory, *, require_new=False):
    try:
        directory.mkdir(parents=True)
    except FileExistsError:
        if require_new or not directory.is_dir():
            raise
    else:
        # A new result directory can contain a player's save thumbnail and device logs.
        (directory / ".gitignore").write_text("*\n", encoding="ascii")


def prepare_dex(sdk, dest):
    def version(path):
        return tuple(int(s) for s in re.findall(r"\d+", path.name))
    platforms = [p for p in (sdk / "platforms").glob("android-*") if (p / "android.jar").is_file()]
    build_tools = [p for p in (sdk / "build-tools").iterdir() if (p / "d8").is_file()]
    android_jar = max(platforms, key=version) / "android.jar"
    d8 = max(build_tools, key=version) / "d8"
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        source = Path(__file__).with_name("LookoutRoute.java")
        subprocess.run(["javac", "--release", "8", "-cp", str(android_jar), "-d", tmp, str(source)], check=True)
        subprocess.run([str(d8), "--min-api", "30", "--lib", str(android_jar), "--output", str(dest),
                        str(Path(tmp) / "LookoutRoute.class")], check=True)


def temperatures(shell):
    try:
        report = shell("dumpsys thermalservice")
    except (subprocess.SubprocessError, OSError):
        return {}
    current = report.partition("Current temperatures from HAL:")[2].split("Current cooling devices", 1)[0]
    readings = {name: float(value) for value, name in
                re.findall(r"Temperature\{mValue=([\d.]+), mType=\d+, mName=(SOC|SKIN|BATTERY),", current)}
    status = re.search(r"(?m)^Thermal Status: (\d+)", report)
    if status:
        readings["thermal_status"] = int(status.group(1))
    return readings


def collect(adb, pkg, dex, prefix, still=0, deadline=None, check_start=None):
    def shell(cmd):
        return subprocess.check_output(adb + ["shell", cmd], text=True, timeout=12).strip()

    def screenshot(suffix):
        with prefix.with_name(prefix.name + suffix).open("wb") as stream:
            subprocess.run(adb + ["exec-out", "screencap", "-p"], stdout=stream, check=True)

    if not re.fullmatch(r"[a-zA-Z0-9_.]+", pkg):
        raise ValueError("Invalid package")
    pid = shell("pidof -s " + pkg)
    if not pid or pkg + "/" not in shell("dumpsys activity activities | grep topResumedActivity | head -1"):
        raise RuntimeError("Game is not in the foreground")
    matches = []
    for line in shell("dumpsys SurfaceFlinger --list").splitlines():
        if "SurfaceView[" + pkg + "/" in line and "(BLAST)" in line:
            matches.append(line.partition("{")[-1].split(" parentId=")[0].rstrip("}"))
    def history(name):
        lines = shell("dumpsys SurfaceFlinger --latency " + shlex.quote(name)).splitlines()
        batch = {}
        for line in lines[1:]:
            if not line.strip():
                continue
            desired, actual, ready = map(int, line.split())
            if 0 < actual < 2**63 - 1 and desired > 0 and ready > 0:
                batch[actual] = (desired, ready)
        return batch

    if len(matches) > 1:
        # A replaced activity may leave its old BLAST layer in the list. Only the
        # current game surface continues to acquire actual presentation timestamps.
        latest = {name: max(history(name), default=0) for name in matches}
        for _ in range(4):
            time.sleep(.25)
            current = {name: max(history(name), default=0) for name in matches}
            advancing = [name for name in matches if current[name] > latest[name]]
            if len(advancing) == 1:
                matches = advancing
                break
            latest = current
    if len(matches) != 1:
        raise RuntimeError("Expected one presenting game buffer layer: " + str(matches))
    layer = matches[0]
    stamps = {}
    previous = set()

    def sample():
        nonlocal previous
        batch = history(layer)
        if not batch:
            return
        if previous and not previous.intersection(batch):
            raise RuntimeError("SurfaceFlinger history gap")
        previous = set(batch)
        stamps.update(batch)

    prepare_result_dir(prefix.parent)
    if deadline is not None:
        time.sleep(max(0, deadline - time.monotonic() - 1.5))
    initial_temperatures = temperatures(shell)
    screenshot("-start.png")
    if check_start:
        check_start(prefix.with_name(prefix.name + "-start.png"))
    if deadline is not None:
        time.sleep(max(0, deadline - time.monotonic()))
    sample()
    if not previous:
        raise RuntimeError("No displayed game frames")
    if still:
        start = max(stamps)
        timeout = time.monotonic() + still + 20
        while max(stamps) < start + int(still * 1e9):
            if time.monotonic() > timeout:
                raise TimeoutError("No fresh game frame")
            time.sleep(.3)
            sample()
        order = sorted(stamps)
        end = order[bisect.bisect_left(order, start + int(still * 1e9))]
        phases = [("stationary", start, end)]
    else:
        process = subprocess.Popen(adb + ["shell", "CLASSPATH=" + shlex.quote(dex) +
                                         " app_process /system/bin LookoutRoute"],
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            timeout = time.monotonic() + 30
            while process.poll() is None:
                if time.monotonic() > timeout:
                    raise TimeoutError("The input driver did not finish the two phases")
                time.sleep(.25)
                sample()
            message = process.communicate()[0]
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
        match = re.search(r"^route_ms (\d+) (\d+) (\d+) (\d+)$", message, re.M)
        if process.returncode or not match:
            raise RuntimeError("Input driver failed: " + message)
        start, walked, turned, end = (int(n) * 1000000 for n in match.groups())
        phases = [("walk", start, walked), ("turn", turned, end)]
        for _, begin, finish in phases:
            if not 4.99e9 <= finish - begin <= 5.1e9:
                raise RuntimeError("Incorrect input duration")
        time.sleep(.35)
        sample()
    if not min(stamps) <= start < end <= max(stamps):
        raise RuntimeError("Input and presentation clocks did not overlap")
    if pid != shell("pidof -s " + pkg):
        raise RuntimeError("Game restarted during measurement")
    ordered = sorted(stamps)
    result = {}
    for label, begin, finish in phases:
        frames = bisect.bisect_right(ordered, finish) - bisect.bisect_right(ordered, begin)
        result[label] = {"start_ns": begin, "end_ns": finish, "frames": frames,
                         "seconds": (finish - begin) / 1e9, "fps": round(frames * 1e9 / (finish - begin), 3)}
    frame_count = sum(d["frames"] for d in result.values())
    elapsed = sum(d["seconds"] for d in result.values())
    record = {"package": pkg, "pid": pid, "layer": layer, "frames": frame_count, "seconds": elapsed,
              "fps": round(frame_count / elapsed, 3), "phases": result,
              "thermal_before": initial_temperatures, "thermal_after": temperatures(shell)}
    with prefix.with_suffix(".csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["actual_present_ns", "desired_present_ns", "ready_ns", "phase"])
        for actual in ordered:
            for label, begin, finish in phases:
                if begin < actual <= finish:
                    writer.writerow([actual, *stamps[actual], label])
    prefix.with_suffix(".json").write_text(json.dumps(record, indent=2) + "\n")
    screenshot("-end.png")
    print(prefix.name, json.dumps(record, ensure_ascii=False), flush=True)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prefix", type=Path, help="Output path prefix for timestamps, summary and screenshots")
    parser.add_argument("--sdk", type=Path, default=os.getenv("ANDROID_HOME") or os.getenv("ANDROID_SDK_ROOT"))
    parser.add_argument("--serial")
    parser.add_argument("--package", default=PACKAGE)
    parser.add_argument("--still", type=float, default=0, help="Measure a stationary view for this many seconds")
    args = parser.parse_args()
    if not args.sdk:
        parser.error("Specify --sdk or ANDROID_HOME")
    adb = [str(args.sdk / "platform-tools/adb")]
    if args.serial:
        adb += ["-s", args.serial]
    if args.still:
        collect(adb, args.package, None, args.prefix, args.still)
        return
    prepare_result_dir(args.prefix.parent)
    with tempfile.TemporaryDirectory(dir=args.prefix.parent) as tmp:
        jar = Path(tmp) / "lookout.jar"
        prepare_dex(args.sdk, jar)
        remote = "/data/local/tmp/totkdroid-route-" + uuid.uuid4().hex + ".jar"
        try:
            subprocess.run(adb + ["push", str(jar), remote], check=True)
            subprocess.run(adb + ["shell", "chmod 444 " + remote], check=True)
            collect(adb, args.package, remote, args.prefix)
        finally:
            subprocess.run(adb + ["shell", "rm -f " + remote], check=False)


if __name__ == "__main__":
    main()
