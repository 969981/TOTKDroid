#!/system/bin/sh
# After opening the game: adb shell -T sh -s < android/monitor_soc.sh
# For a side-by-side build, add its package after -s --. The sampler exits with the game.
set -eu
package=${1:-com.totkrecompandroid}
case "$package" in *[!A-Za-z0-9._]*|'') echo "Invalid package name" >&2; exit 1;; esac
pid=$(pidof -s "$package") || { echo "Open $package first" >&2; exit 1; }
cd "/sdcard/Android/data/$package/files"
sample=".monitor-soc-$pid"
lock="/data/local/tmp/totkdroid-soc-$pid.lock"
exec 9>"$lock"
flock -n 9 9>&9 || { echo "Temperature sampling already active for PID $pid"; exit 0; }
rm -f "$sample"

# A new shell releases adb's pipes while keeping the lock for this game process.
sh -s -- "$package" "$pid" "$sample" "$lock" 9>&9 >/dev/null 2>&1 <<'SAMPLER' &
set -eu
package=$1 pid=$2 sample=$3 lock=$4
trap 'rm -f "$sample" "$sample.tmp" "$lock"' EXIT
while [ "$(pidof -s "$package")" = "$pid" ]; do
    temp=$(dumpsys -t 2 thermalservice | awk '
        /^Current temperatures from HAL:/ { hal=1; next }
        hal && /^[^[:space:]]/ { exit }
        hal && /mType=13,/ {
            sub(/^.*mValue=/, ""); sub(/,.*/, "")
            if ($0 ~ /^[0-9]+([.][0-9]+)?$/ && $0+0 > 0 && $0+0 <= 150) print
            exit
        }')
    if [ -n "$temp" ]; then
        read -r uptime idle < /proc/uptime
        printf '%s %s %s\n' "$pid" "$uptime" "$temp" > "$sample.tmp"
        chmod o+r "$sample.tmp" && mv -f "$sample.tmp" "$sample"
    elif [ ! -f "$sample" ]; then
        exit 1
    fi
    sleep 3
done
SAMPLER
worker=$!
while [ ! -s "$sample" ] && kill -0 "$worker" 2>/dev/null; do sleep 0.1; done
[ -s "$sample" ] || { echo "No SoC temperature from the thermal HAL" >&2; exit 1; }
echo "Sampling the SoC temperature for $package (PID $pid)"
