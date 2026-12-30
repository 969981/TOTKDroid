// One pipeline compile at a time on Arm's older drivers (device.c).
//
// Arm's shader compiler (libGLES_mali.so, cmpbe_v2_compile_multiple_shaders) holds a lock of its own while it compiles
// a pipeline's stages, but frees what they left after it lets go of it, and compiles a single stage (every compute
// shader) without it. The game crashed in there on the Redmi Note 12 Pro+ (Mali-G68, r32p1) with empty shader caches,
// several of our threads building pipelines: 6 of 25 runs of 2 min, 5 times in that clean-up (LLVM's value handles) and
// once in the middle of a compile. With one vkCreate*Pipelines at a time: 0 of 20 (28/12/2026). The same shaders
// compiled by five threads outside the game did not crash (11,000 compiles), so what else it takes is not known.
// A build that a draw waits for goes before the others: without that the waits of those 2 min grew from 50 to 60 s,
// with it to 54 s.
//
// By default on Arm's own driver up to r32. Not on newer ones: not seen there, and a compile that hangs for good (r49p1,
// #193) would hold every other one. LARECOMP_COMPILE_LOCK=1 / 0: on / off on any driver.
#pragma once
#include <stdbool.h>

void vk_compile_begin(bool waited);  // waited: a draw waits for this one
bool vk_compile_try(void);  // (never waits: false while another compile runs; true: vk_compile_end after it)
void vk_compile_end(void);
