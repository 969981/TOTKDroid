#!/usr/bin/env python3
"""Validate the TOTK 1.4.3 fullscreen draw admission used by HUD capture."""
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class HudGeometryTest(unittest.TestCase):
    def test_observed_fullscreen_draws_and_partial_draws(self):
        source = r'''
#include <assert.h>
#include "hud_geometry.h"
int main(void) {
    const uint16_t indices[] = {0, 2, 1, 1, 2, 3};
    const float fullscreen[] = {2, 0, 0, 0, 0, 2, 0, 0, 0, 0, 0, -1, 0, 0, 0, 1};
    TotkHudGeometry scene = {.vertex_hash = 0x03d6a23f65b194c3ull, .stream_hash = 0x557a3b98dc08bfb7ull,
        .count = 3, .instances = 1, .attributes = 3, .streams = 1, .attribute0 = 0x29,
        .attribute1 = 0x18011, .stride0 = 16, .indices = indices, .indexed_triangles = true,
        .depth_minus_one = true, .front_ccw = true};
    TotkHudGeometry final = {.vertex_hash = 0xd101c594e94a8db9ull, .stream_hash = 0x542774091763f1c3ull,
        .count = 6, .instances = 1, .attributes = 1, .streams = 1, .constant_buffers = 8,
        .attribute0 = 0x29, .stride0 = 16, .indices = indices, .transform = fullscreen,
        .indexed_triangles = true, .depth_minus_one = true, .front_ccw = true};
    assert(totk_hud_geometry_matches(&scene, false));
    assert(totk_hud_geometry_matches(&final, true));
    assert(!totk_hud_geometry_matches(&scene, true));
    assert(!totk_hud_geometry_matches(&final, false));

    TotkHudGeometry partial = final;
    partial.count = 3;  /* one triangle of the game's two-triangle copy */
    assert(!totk_hud_geometry_matches(&partial, true));
    partial = final;
    partial.base_vertex = 1;
    assert(!totk_hud_geometry_matches(&partial, true));
    partial = final;
    partial.vertex_hash = scene.vertex_hash;
    assert(!totk_hud_geometry_matches(&partial, true));
    const float translated[] = {2, 0, 0, 0.1f, 0, 2, 0, 0, 0, 0, 0, -1, 0, 0, 0, 1};
    partial = final;
    partial.transform = translated;
    assert(!totk_hud_geometry_matches(&partial, true));
    partial = final;
    partial.indices = (uint16_t[]){0, 2, 1, 0, 2, 1};
    assert(!totk_hud_geometry_matches(&partial, true));
    partial = scene;
    partial.streams = 2;
    assert(!totk_hud_geometry_matches(&partial, false));
    partial = scene;
    partial.stream_hash++;
    assert(!totk_hud_geometry_matches(&partial, false));
    partial = scene;
    partial.indexed_triangles = false;
    assert(!totk_hud_geometry_matches(&partial, false));
    partial = scene;
    partial.divisor0 = 1;  /* one vertex per instance makes the triangle degenerate */
    assert(!totk_hud_geometry_matches(&partial, false));
    partial = final;
    partial.depth_minus_one = false;  /* the game's clip Z of -1 must be converted for Vulkan */
    assert(!totk_hud_geometry_matches(&partial, true));
    partial = final;
    partial.front_ccw = false;  /* culling removes the quad */
    assert(!totk_hud_geometry_matches(&partial, true));
    partial = final;
    partial.flip_y = true;
    assert(!totk_hud_geometry_matches(&partial, true));

    /* Unknown direct ranges stay in the original renderer, even with no tracked writes. */
    assert(!totk_hud_mesh_cpu_owned(0x1aa63154, 48, false, 0));
    assert(totk_hud_mesh_cpu_owned(0x1aa63150, 48, false, 0));
    assert(totk_hud_mesh_cpu_owned(0x1aa63100, 64, true, 0));
    unsigned written = totk_hud_mesh_gpu_writes(0x1aa63113, 0x1aa63119);
    assert(!totk_hud_mesh_cpu_owned(0x1aa63100, 64, true, written));
    assert(totk_hud_mesh_cpu_owned(0x1aa63150, 48, false, written));
    written |= totk_hud_mesh_gpu_writes(0x1aa63178, 0x1aa63190);
    assert(!totk_hud_mesh_cpu_owned(0x1aa63150, 48, false, written));
    assert(totk_hud_mesh_gpu_idle(true, 110, 110));
    assert(!totk_hud_mesh_gpu_idle(true, 110, 109));
    assert(!totk_hud_mesh_gpu_idle(false, 110, 110));
    assert(!totk_hud_mesh_sync_needed(false, 110, 100));
    assert(!totk_hud_mesh_sync_needed(true, 0, 0));
    assert(!totk_hud_mesh_sync_needed(true, 110, 110));
    assert(totk_hud_mesh_sync_needed(true, 111, 110));
    assert(totk_hud_may_store_direct(true, false, false));
    assert(!totk_hud_may_store_direct(false, false, false));
    assert(!totk_hud_may_store_direct(true, true, false));
    assert(!totk_hud_may_store_direct(true, false, true));
    uint64_t visible = 100, failed_frame = UINT64_MAX;
    assert(!totk_hud_mesh_sync_result(&visible, &failed_frame, 110, 1, false));
    assert(visible == 100 && failed_frame == 1);
    assert(totk_hud_mesh_sync_result(&visible, &failed_frame, 113, 2, true));
    assert(visible == 113 && failed_frame == 1);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='totk-hud-geometry-') as directory:
            src, binary = Path(directory) / 'test.c', Path(directory) / 'test'
            src.write_text(source)
            subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-I',
                            str(ROOT / 'runtime/nvn/vulkan'), str(src), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True)


if __name__ == '__main__':
    unittest.main()
