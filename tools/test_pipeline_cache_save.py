"""Fault-inject the pipeline cache's save (runtime/nvn/vulkan/device.c pcache_save) on the host.
Usage: python tools/test_pipeline_cache_save.py   (needs a C compiler; CC picks it)
"""
from pathlib import Path
import os
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root / 'runtime/nvn/vulkan/device.c').read_text(encoding='utf-8')
start = source.index('#define PCACHE_FILE ')
function = source[start:source.index('// (one save at a time', start)]
prefix = r'''
#define VK_NO_PROTOTYPES
#include <vulkan/vulkan_core.h>
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "nvn/vulkan/device_compat.h"
static struct { VkDevice dev; VkPipelineCache pcache; } g_vk;
static int queries, allocations, opens, renames, removes, syncs, closes;
static int fail_alloc, fail_open, fail_write, fail_flush, fail_sync, fail_close, fail_rename;
static size_t cache_size, grows, written;
static void *test_malloc(size_t n) { allocations++; return fail_alloc ? NULL : malloc(n); }
static FILE *test_open(const char *a, const char *b) { (void)b; opens++; assert(!strcmp(a, "cache/vk_pipelines.bin.tmp")); if (fail_open) errno = EACCES; return fail_open ? NULL : tmpfile(); }
static size_t test_write(const void *p, size_t a, size_t n, FILE *f) { (void)p; (void)a; (void)f; written = n; return fail_write ? n / 2 : n; }
static int test_flush(FILE *f) { (void)f; return fail_flush ? (errno = ENOSPC, EOF) : 0; }
static int test_sync(int fd) { (void)fd; syncs++; return fail_sync ? (errno = EIO, -1) : 0; }
static int test_close(FILE *f) { closes++; int r = fclose(f); return fail_close ? (errno = ENOSPC, EOF) : r; }
static int test_rename(const char *a, const char *b) {  // (only a whole file, already on the storage, takes the old one's place)
    assert(syncs == 1 && closes == 1 && !strcmp(a, "cache/vk_pipelines.bin.tmp") && !strcmp(b, "cache/vk_pipelines.bin"));
    renames++; return fail_rename ? (errno = EACCES, -1) : 0;
}
static int test_remove(const char *a) { assert(!strcmp(a, "cache/vk_pipelines.bin.tmp")); removes++; return 0; }  // (never the old file)
static int test_mkdir(const char *a, int b) { (void)a; (void)b; return 0; }
static VkResult test_get(VkDevice d, VkPipelineCache c, size_t *n, void *p) {
    (void)d; (void)c; queries++;
    if (!p) { *n = cache_size; return VK_SUCCESS; }
    cache_size += grows;  // (pipelines made since the size was asked)
    if (*n < cache_size) return VK_INCOMPLETE;
    *n = cache_size; memset(p, 0, *n); return VK_SUCCESS;
}
#define vkGetPipelineCacheData test_get
#define malloc test_malloc
#define fopen test_open
#define fwrite test_write
#define fflush test_flush
#define fsync test_sync
#define fclose test_close
#define rename test_rename
#define remove test_remove
#define mkdir test_mkdir
#define LOG(...) ((void)0)
'''
suffix = r'''
static void reset(void) {
    queries = allocations = opens = renames = removes = syncs = closes = 0;
    fail_alloc = fail_open = fail_write = fail_flush = fail_sync = fail_close = fail_rename = 0;
    cache_size = 64, grows = written = 0;
    g_vk.pcache = (VkPipelineCache)(uintptr_t)1;
}
int main(void) {
    const size_t mb = 1024 * 1024;
    reset(); g_vk.pcache = VK_NULL_HANDLE; assert(!pcache_save() && !queries);
    reset(); fail_alloc = 1; assert(!pcache_save() && queries == 1 && !opens);
    reset(); cache_size = VK_BACKEND_PIPELINE_CACHE_MAX + 1; assert(!pcache_save() && !allocations && !opens);
    reset(); cache_size = 70 * mb; assert(pcache_save() == 70 * mb && written == 70 * mb && renames == 1 && !removes);  // (past the old 64 MB)
    reset(); cache_size = 70 * mb; grows = 3 * mb; assert(pcache_save() == 73 * mb && renames == 1);  // (grew between the calls)
    reset(); cache_size = 70 * mb; grows = 9 * mb; assert(!pcache_save() && !opens);  // (too much: next time)
    int *fail[] = {&fail_open, &fail_write, &fail_flush, &fail_sync, &fail_close, &fail_rename};
    for (unsigned i = 0; i < sizeof fail / sizeof *fail; i++) {
        reset(); *fail[i] = 1;
        assert(!pcache_save() && closes == (i > 0) && removes == (i > 0) && renames == (fail[i] == &fail_rename));
    }
    setenv("LARECOMP_VK_NO_PIPELINE_CACHE", "1", 1); reset(); assert(!pcache_save() && !queries);
    assert(vk_backend_cache_save_limit(NULL, true, 3700) == 64 * mb && vk_backend_cache_save_limit(NULL, false, 5500) == 128 * mb);
    assert(vk_backend_cache_save_limit("", false, 7400) == 192 * mb && vk_backend_cache_save_limit(NULL, false, 0) == 192 * mb);
    assert(vk_backend_cache_save_limit("20", false, 11000) == 20 * mb && vk_backend_cache_save_limit("0", false, 11000) == 192 * mb);
    assert(vk_backend_cache_save_limit("99999999999", true, 3700) == VK_BACKEND_PIPELINE_CACHE_MAX);  // (never one the next start drops)
    puts("PASS");
    return 0;
}
'''
with tempfile.TemporaryDirectory() as tmp:
    c, exe = Path(tmp) / 'test.c', Path(tmp) / 'test'
    c.write_text(prefix + function + suffix, encoding='utf-8')
    subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu11', '-O1', '-Wall', '-Wextra', '-Werror', f'-I{root / "runtime"}',
                    f'-I{root / "android/deps/out/include"}', str(c), '-o', str(exe)], check=True)
    sys.exit(subprocess.run([str(exe)]).returncode)
