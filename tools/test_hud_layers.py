#!/usr/bin/env python3
"""Host checks for the HUD capture's real lifecycle and blend admission policy."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class HudLayersTest(unittest.TestCase):
    def test_capture_policy(self):
        header = ROOT / 'runtime/nvn/vulkan/hud_layer_policy.h'
        self.assertTrue(header.exists(), 'HUD capture lifecycle has not been implemented')
        code = r'''
#include <assert.h>
#include "hud_layer_policy.h"
int main(void) {
    HudLayerState s = {0};
    assert(!hud_layer_ready(&s, 1, 10));
    hud_layer_scene(&s, 1, 100);
    hud_layer_draw(&s, 1, 200, false); /* minimap's offscreen pass is independent */
    hud_layer_draw(&s, 1, 100, true);  /* early stamina */
    hud_layer_draw(&s, 1, 100, true);  /* late hearts/minimap */
    assert(hud_layer_finish(&s, 1, 100, 10));
    assert(hud_layer_ready(&s, 1, 10));
    assert(hud_layer_present_ready(&s, 1)); /* prepared GPU outputs survive a submit */
    assert(!hud_layer_present_ready(&s, 2));
    assert(!hud_layer_ready(&s, 2, 10)); /* never reuse a previous frame */
    assert(!hud_layer_ready(&s, 1, 11)); /* descriptor pool may have been retired */
    hud_layer_invalidate(&s, 100);
    assert(!hud_layer_ready(&s, 1, 10));
    assert(!hud_layer_present_ready(&s, 1)); /* later mutations cancel prepared output */
    hud_layer_scene(&s, 2, 100);
    assert(!hud_layer_finish(&s, 2, 100, 11)); /* no HUD: use normal presentation */
    hud_layer_draw(&s, 2, 100, false); /* unsupported destination-dependent blend */
    hud_layer_draw(&s, 2, 100, true);
    assert(!hud_layer_finish(&s, 2, 100, 11));
    hud_layer_scene(&s, 3, 100);
    hud_layer_draw(&s, 3, 100, true);
    assert(!hud_layer_finish(&s, 3, 200, 12)); /* unrelated final copy */
    assert(hud_layer_finish(&s, 3, 100, 12));
    hud_layer_scene(&s, 4, 300); /* new frame/target must discard old layers */
    assert(!hud_layer_ready(&s, 3, 12));
    assert(hud_layer_affine_blend(5, 6, 1)); /* ordinary alpha */
    assert(hud_layer_affine_blend(5, 2, 1)); /* additive glow */
    assert(hud_layer_affine_blend(2, 6, 1)); /* premultiplied alpha */
    assert(hud_layer_affine_blend(9, 5, 1)); /* game's multiplicative HUD panes */
    assert(!hud_layer_affine_blend(7, 6, 1)); /* destination alpha */
    assert(!hud_layer_affine_blend(5, 6, 4)); /* min: not affine */
    assert(!hud_layer_affine_blend(5, 6, 2)); /* negative/subtractive output */
    /* The NPC/font vertex shader reads glyph instances from guest GPU memory.
       Immediate replay reuses the same bindings; only stores have side effects. */
    assert(hud_layer_replay_memory(1, 0));
    assert(hud_layer_replay_memory(3, 0));
    assert(!hud_layer_replay_memory(1, 1));
    assert(!hud_layer_replay_memory(0, 2));
    assert(hud_layer_output_size(1920, 1080, 1920, 1080));
    assert(!hud_layer_output_size(1920, 1080, 72, 72)); /* same copy shader, minimap downsample */
    assert(!hud_layer_output_size(1920, 1080, 1920, 540));
    assert(!hud_layer_output_size(0, 0, 0, 0));
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='totk-hud-tests-') as directory:
            source = Path(directory) / 'test.c'
            binary = Path(directory) / 'test'
            source.write_text(code)
            subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                            '-I', str(header.parent), str(source), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True)


if __name__ == '__main__':
    unittest.main()
