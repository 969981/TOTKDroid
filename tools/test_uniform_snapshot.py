#!/usr/bin/env python3
"""Exercise the actual snapshot retirement functions with a completed-submission counter."""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root / 'runtime/nvn/vulkan/exec.c').read_text()
start = source.index('static void retire_uniform_copy(uint64_t done) {')
end = source.index('\n}', source.index('static void finish_uniform_copy(void) {', start)) + 2
functions = source[start:end]
harness = """
#include <assert.h>
#include <stdint.h>
#include <pthread.h>
#include <stdatomic.h>
#include <string.h>
static uint8_t gpu[304], guest[304];
static struct { void *mapped; int memory; uint64_t dst, size; _Atomic uint64_t seq; } uniform_copy;
static struct { int vma; } g_vk;
static pthread_mutex_t uniform_copy_lock = PTHREAD_MUTEX_INITIALIZER;
static int invalidations, writes, waits;
static const char *wait_why;
static void retire_uniform_copy(uint64_t done);
static void vmaInvalidateAllocation(int vma, int mem, int off, uint64_t size) {
    assert(off == 0 && size == sizeof gpu); invalidations++;
}
static void plat_write_prepare(uint64_t address, uint64_t size) {
    assert(address == (uintptr_t)guest && size == sizeof guest); writes++;
}
static void vk_wait_seq(uint64_t seq) { waits++; retire_uniform_copy(seq); }
""" + functions + """
static void *signal_done(void *value) { retire_uniform_copy((uintptr_t)value); return NULL; }
int main(void) {
    uniform_copy.dst = (uintptr_t)guest; uniform_copy.size = sizeof gpu; uniform_copy.mapped = gpu;
    for (int i = 0; i < 304; i++) gpu[i] = (uint8_t)(i * 13 + 1);
    uniform_copy.seq = 71;
    retire_uniform_copy(70);
    assert(writes == 0 && invalidations == 0 && guest[0] == 0);
    pthread_t threads[8];
    for (int i = 0; i < 8; i++) assert(!pthread_create(&threads[i], NULL, signal_done, (void *)(uintptr_t)71));
    for (int i = 0; i < 8; i++) pthread_join(threads[i], NULL);
    assert(writes == 1 && invalidations == 1 && !uniform_copy.seq && !memcmp(guest, gpu, sizeof gpu));
    finish_uniform_copy();
    assert(waits == 0);
    uniform_copy.seq = 72; gpu[8]++;
    finish_uniform_copy();
    assert(waits == 1 && writes == 2 && invalidations == 2 && !memcmp(guest, gpu, sizeof gpu));
}
"""
with tempfile.TemporaryDirectory() as tmp:
    f = Path(tmp) / 'snapshot.c'
    exe = Path(tmp) / 'snapshot'
    f.write_text(harness)
    subprocess.run(['cc', '-std=c11', '-pthread', '-fsanitize=address,undefined', str(f), '-o', str(exe)], check=True)
    subprocess.run([str(exe)], check=True)
