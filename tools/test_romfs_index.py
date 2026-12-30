#!/usr/bin/env python3
"""The index cache of a game folder used in place (romfs_build.c scan_cached): a start with the folder unchanged reads the
index, any change it can see scans again, and the image is the same either way. Usage: test_romfs_index.py [--cc cc]"""
import argparse
import os
import shutil
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parents[1]
p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--cc', default='cc')
args = p.parse_args()
out = root / 'build' / 'romfs-index-tests'
shutil.rmtree(out, ignore_errors=True)
out.mkdir(parents=True)

(out / 't.c').write_text(r'''
#include "romfs_build.c"
int main(int argc, char **argv) {
    if (argc == 3 && !strcmp(argv[1], "path")) { printf("%d\n", idx_trusted_path(argv[2])); return 0; }
    bool hit = false;
    char why[256] = "";
    RomfsVirtual *v = romfs_virtual_open(argv[1], &hit, why, sizeof why);
    if (!v) { printf("fail %s\n", why); return 1; }
    uint64_t n = romfs_virtual_size(v), h = 1469598103934665603ull;
    uint8_t *b = malloc(n);
    if (romfs_virtual_read(v, b, n, 0) != (int64_t)n) { printf("%s read-error\n", hit ? "hit" : "scan"); return 0; }
    for (uint64_t i = 0; i < n; i++) h = (h ^ b[i]) * 0x100000001B3ull;
    printf("%s %llu %016llx\n", hit ? "hit" : "scan", (unsigned long long)n, (unsigned long long)h);
    romfs_virtual_close(v);
    return 0;
}
''')
exe = out / 't'
subprocess.run([args.cc, '-O1', '-g', '-fsanitize=address,undefined', '-I', str(root / 'runtime'), str(out / 't.c'), str(root / 'runtime/romfs_sums.c'), '-o', str(exe), '-lpthread'], check=True)

game = out / 'romfs'
for i in range(400):
    f = game / f'd{i % 7}' / f's{i % 3}' / f'f{i}.bin'
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(bytes([i & 255]) * (i * 13 % 997 + 1))


def run(cache='1', *a):
    env = dict(os.environ)
    env.pop('LARECOMP_ROMFS_IDX_CACHE', None)
    if cache is not None:
        env['LARECOMP_ROMFS_IDX_CACHE'] = cache
    return subprocess.run([str(exe), *(a or [str(game)])], cwd=out, env=env, check=True, capture_output=True, text=True).stdout.split()


index = out / 'cache' / 'romfs_index.bin'
bad = []


def expect(what, how):
    got, ref = run(), run('0')  # (0: always a scan, the truth)
    ok = got[0] == how and got[1:] == ref[1:] and ref[0] == 'scan'
    print('ok  ' if ok else 'FAIL', what, got[0])
    if not ok:
        bad.append(what)


expect('first start', 'scan')
expect('nothing changed', 'hit')
(game / 'd1/s1/new.bin').write_bytes(b'x' * 50)
expect('a file added deep in the folder', 'scan')
expect('nothing changed since', 'hit')
(game / 'd1/s1/new.bin').unlink()
expect('a file removed', 'scan')
(game / 'd2/s2').rename(game / 'd2/s9')
expect('a folder renamed', 'scan')
f = next((game / 'd3/s0').iterdir())
f.write_bytes(bytes(reversed(f.read_bytes())) or b'q')
expect('a file rewritten in place, same size (read live)', 'hit')
blob = index.read_bytes()
index.write_bytes(blob[:len(blob) // 2])
expect('an index cut short', 'scan')
b = bytearray(index.read_bytes())
b[len(b) // 2] ^= 0x5A
index.write_bytes(bytes(b))
g, ref = run(), run('0')
print('note', 'one byte of the index changed:', g[0], 'same image' if g[1:] == ref[1:] else 'other image')
index.unlink()
run()
f.write_bytes(b'z' * 5000)  # (another size without touching the folder: noticed at its first read, scanned at the next start)
run()
expect('a file rewritten with another size, the start after', 'scan')
for path, want in (('/storage/emulated/0/x/romfs', '1'), ('/data/user/0/a', '1'), ('/storage/1A2B-3C4D/romfs', '0'), ('/mnt/media_rw/x', '0')):
    if run(None, 'path', path) != [want]:
        bad.append(path)
index.unlink(missing_ok=True)
run(None)
if index.exists():
    bad.append('no switch, a folder outside the own storage: an index was written')
print('FAIL ' + ', '.join(bad) if bad else 'PASS')
raise SystemExit(bool(bad))
