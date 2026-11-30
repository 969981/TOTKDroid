#!/usr/bin/env python3
"""Execute the actual C upload-cache helpers on the PC via WebAssembly (no device).
Requires Python, Node.js and the Android NDK's clang/ld.lld. Pass its bin directory as argv[1].
The allocator, submission counter and arena allocator are test doubles; no Vulkan calls are executed.
"""
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / 'build' / 'optimization-tests'
OUT.mkdir(parents=True, exist_ok=True)
BIN = pathlib.Path(sys.argv[1])
textures = (ROOT / 'runtime/nvn/vulkan/textures.c').read_text()
execution = (ROOT / 'runtime/nvn/vulkan/exec.c').read_text()
texture_helpers = textures[textures.index('static uint8_t *upload_scratch;'):textures.index('uint64_t prof_tex_checks,')]
arena_helper = execution[execution.index('static uint64_t ga_load_copy('):execution.index('static int gres_need(')]
back_queue = execution[execution.index('typedef struct { const uint8_t *src; uint64_t addr, len, seq;'):
                       execution.index('// One 256-byte block of the arena')]
preamble = r"""
typedef unsigned long long uint64_t;
typedef unsigned int uint32_t;
typedef unsigned int size_t;
typedef unsigned int uintptr_t;
typedef unsigned char uint8_t;
typedef _Bool bool;
#define true 1
#define false 0
#define NULL ((void *)0)
static unsigned char heap[2 << 20];
static unsigned used;
static int fail_alloc;
void *memcpy(void *to, const void *from, size_t size) {
    for (unsigned i = 0; i < size; i++) ((uint8_t *)to)[i] = ((const uint8_t *)from)[i];
    return to;
}
int memcmp(const void *a, const void *b, size_t size) {
    for (unsigned i = 0; i < size; i++) if (((const uint8_t *)a)[i] != ((const uint8_t *)b)[i]) return 1;
    return 0;
}
void *realloc(void *old, size_t n) {
    if (fail_alloc || used + n + 16 > sizeof heap) return NULL;
    unsigned *header = (unsigned *)(heap + used);
    *header = n;
    void *next = header + 1;
    if (old) memcpy(next, old, ((unsigned *)old)[-1] < n ? ((unsigned *)old)[-1] : n);
    used = (used + n + 19) & ~15u;
    return next;
}
void abort(void) { __builtin_trap(); }
char *getenv(const char *name) { return NULL; }
int atoi(const char *s) { return 0; }
#define LOG(...) ((void)0)
static uint64_t SDL_GetTicksNS(void) { return 0; }
static void ga_wrote(uint64_t offset, uint64_t size) {}
typedef int pthread_mutex_t;
#define PTHREAD_MUTEX_INITIALIZER 0
static void pthread_mutex_lock(int *locked) { if ((*locked)++) abort(); }
static void pthread_mutex_unlock(int *locked) { if (--(*locked)) abort(); }
typedef struct { uint64_t data_hash; } TexBackend;
static uint8_t guest[2048], arena[4096];
#define HEAP_BASE ((uintptr_t)guest)
static uint8_t *ga_ptr = arena;
typedef struct { uint64_t lo, hi; bool live; } GaRes;
static GaRes ga_res[3];
static int ga_nres = 3;
static uint64_t gres_gen;
#define UINT64_MAX (~0ull)
static uint64_t gcopy_gen, seq = 1, top;
static uint64_t vk_pending_seq(void) { return seq; }
static uint64_t ga_ring(uint64_t n) {
    if (top + n > sizeof arena) return ~0ull;
    uint64_t off = top; top += n; return off;
}
"""
tests = r"""
#define CHECK(c) do { count++; if (!(c)) return count; } while (0)
int test(void) {
    int count = 0;
    TexBackend b = {123};
    uint8_t pixels[64] = {1, 2, 3};
    CHECK(!texture_unchanged(&b, pixels, sizeof pixels));
    CHECK(texture_unchanged(&b, pixels, sizeof pixels));
    pixels[37] = 9;
    CHECK(!texture_unchanged(&b, pixels, sizeof pixels));
    b.data_hash++;
    CHECK(!texture_unchanged(&b, pixels, sizeof pixels));
    CHECK(texture_unchanged(&b, pixels, sizeof pixels));
    texture_snapshot_forget(&b);
    CHECK(!texture_unchanged(&b, pixels, sizeof pixels));
    CHECK(!texture_unchanged(&b, pixels, (1u << 20) + 1));
    CHECK(!texture_unchanged(&b, pixels, 0));
    fail_alloc = 1;
    CHECK(!texture_unchanged(&b, pixels, 32));
    fail_alloc = 0;
    CHECK(texture_unchanged(&b, pixels, sizeof pixels));
    uint8_t *scratch = texture_scratch(64);
    scratch[13] = 42;
    CHECK(texture_scratch(16) == scratch);
    CHECK(texture_scratch(256)[13] == 42);
    CHECK(texture_scratch(128) == upload_scratch);

    guest[0] = 1;
    uint64_t a = ga_load_copy(0, 64);
    CHECK(a == 0 && top == 64 && arena[a] == 1);
    CHECK(ga_load_copy(0, 64) == a && top == 64);
    guest[63] = 7;
    uint64_t bcopy = ga_load_copy(0, 64);
    CHECK(bcopy != a && arena[bcopy + 63] == 7 && arena[a + 63] == 0);
    seq++;
    uint64_t c = ga_load_copy(0, 64);
    CHECK(c != bcopy);
    gcopy_gen++;
    uint64_t d = ga_load_copy(0, 64);
    CHECK(d != c);
    CHECK(ga_load_copy(0, 64) == d);
    top = sizeof arena;
    guest[20]++;
    CHECK(ga_load_copy(0, 64) == ~0ull);
    CHECK(arena[d + 20] == 0);
    guest[20]--;
    CHECK(ga_load_copy(0, 64) == d);

    uint32_t word_seq[16] = {0};
    GcBack back = {.src = arena, .addr = 16, .len = 64, .seq = 1, .shadow = guest, .wseq = word_seq};
    queue_resident_back(back);
    queue_resident_back(back);
    CHECK(gc_nback == 1 && gc_lock == 0 && gc_back[0].wseq == word_seq);
    back.seq++;
    queue_resident_back(back);
    CHECK(gc_nback == 2);
    back.len /= 2;
    queue_resident_back(back);
    CHECK(gc_nback == 3);
    back.len *= 2;
    queue_resident_back(back);
    CHECK(gc_nback == 4);  // an intervening, partially overlapping write must keep its place
    GcBack other = {arena + 128, 128, 64, back.seq, guest + 128};
    queue_resident_back(other);
    queue_resident_back(back);
    CHECK(gc_nback == 5);  // a disjoint write does not prevent reuse
    back.src++;
    queue_resident_back(back);
    CHECK(gc_nback == 6 && gc_lock == 0);
    for (int i = gc_nback; i < GC_BACK_MAX; i++) {
        back.seq++;
        queue_resident_back(back);
    }
    CHECK(gc_nback == GC_BACK_MAX);
    back.seq++;
    queue_resident_back(back);
    CHECK(gc_nback == GC_BACK_MAX && gc_lock == 0);

    ga_res[0] = (GaRes){1024, 2048, true};
    ga_res[1] = (GaRes){256, 512, true};
    CHECK(!gres_lookup(0)->slot && gres_lookup(0)->end == 256);
    CHECK(gres_lookup(256)->slot == &ga_res[1] && gres_lookup(256)->end == 512);
    CHECK(!gres_lookup(512)->slot && gres_lookup(512)->end == 1024);
    CHECK(gres_lookup(2048)->end == UINT64_MAX);
    ga_res[1].live = false;
    ga_res[2] = (GaRes){0, 1024, true};
    gres_gen++;
    CHECK(gres_lookup(0)->slot == &ga_res[2] && gres_lookup(0)->end == 1024);
    CHECK(gres_lookup(256)->slot == &ga_res[2]);
    return 0;
}
"""
source = OUT / 'upload_caches.c'
source.write_text(preamble + texture_helpers + arena_helper + back_queue + tests)
subprocess.run([shutil.which('clang', path=str(BIN)), '-target', 'wasm32', '-ffreestanding', '-fno-builtin', '-O2', '-c', str(source), '-o', str(OUT / 'upload_caches.o')], check=True)
subprocess.run([shutil.which('ld.lld', path=str(BIN)), '-flavor', 'wasm', '--no-entry', '--export=test', str(OUT / 'upload_caches.o'), '-o', str(OUT / 'upload_caches.wasm')], check=True)
runner = OUT / 'upload_caches.cjs'
runner.write_text("const fs = require('fs'); WebAssembly.instantiate(fs.readFileSync(process.argv[2]), {}).then(({instance}) => { const failure = instance.exports.test(); if (failure) throw new Error('Upload cache check ' + failure + ' failed'); console.log('Upload cache and write-back queue checks passed'); }).catch(e => { console.error(e); process.exitCode = 1; });")
subprocess.run(['node', str(runner), str(OUT / 'upload_caches.wasm')], check=True)
