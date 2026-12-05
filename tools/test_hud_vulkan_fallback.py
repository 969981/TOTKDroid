#!/usr/bin/env python3
"""Run the production C branches with injected Vulkan errors and swapchain recreation."""
from pathlib import Path
import argparse
import os
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def function(source, signature):
    start = source.index(signature)
    opening = source.index("{", start)
    depth = 1
    for i, char in enumerate(source[opening + 1:], start=opening + 1):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[start:i + 1]
    raise ValueError(f"Unclosed function {signature}")


def run(name, production, fixture, common, vulkan_headers):
    with tempfile.TemporaryDirectory(prefix="lsfg-final-") as tmp:
        src, binary = Path(tmp)/"test.c", Path(tmp)/"test"
        src.write_text(fixture.replace("/* PRODUCTION */", production))
        command = [os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Wno-unused-parameter", "-Werror"]
        if vulkan_headers:
            command.extend(["-idirafter", str(vulkan_headers)])
        command.extend(["-I", str(common), str(src), "-o", str(binary)])
        subprocess.run(command, check=True)
        subprocess.run([str(binary)], check=True)
    print(f"PASS {name}", flush=True)

post_fixture = r"""
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <assert.h>
#include <vulkan/vulkan_core.h>
#include "policy.h"
typedef struct { uint32_t width, height; VkFormat format; } TexBackend;
typedef struct { unsigned cur_pool, npools; VkDescriptorPool pools[16]; } Sub;
static Sub state;
static Sub *sub(void) { return &state; }
static struct { VkDevice dev; } g_vk;
static unsigned pools_created, allocations, begins, active, draw_calls, descriptor_writes;
static unsigned fail_input, fail_view, fail_pipeline, fail_begin, fail_sampler, force_exhaust;
static unsigned fail_pipeline_attempt, pipeline_attempts;
static VkResult pool_result, alloc_result;
static VkDescriptorSetLayout post_set_layout = (VkDescriptorSetLayout)4;
static VkDescriptorSetLayout original_set_layout = (VkDescriptorSetLayout)6;
static VkDescriptorPool partial_pool = (VkDescriptorPool)9;
static VkPipelineLayout post_layout = (VkPipelineLayout)5;
#define VK_CHECK(r) do { if ((r) != VK_SUCCESS) abort(); } while (0)
#define FATAL(...) abort()
enum { DT_ALLOC_SET };
static uint64_t drvt_t0(void) { return 0; }
static void drvt_add(int kind, uint64_t time) {}
VKAPI_ATTR VkResult VKAPI_CALL vkCreateDescriptorPool(VkDevice dev, const VkDescriptorPoolCreateInfo *info,
                  const VkAllocationCallbacks *callbacks, VkDescriptorPool *pool) {
    pools_created++;
    *pool = (VkDescriptorPool)(uintptr_t)(100+pools_created);
    return pool_result;
}
VKAPI_ATTR VkResult VKAPI_CALL vkAllocateDescriptorSets(VkDevice dev, const VkDescriptorSetAllocateInfo *info, VkDescriptorSet *set) {
    allocations++;
    if (info->descriptorPool == partial_pool && *info->pSetLayouts == post_set_layout) return VK_ERROR_OUT_OF_POOL_MEMORY;
    if (force_exhaust) {
        const VkResult errors[] = {VK_SUCCESS, VK_ERROR_OUT_OF_POOL_MEMORY, VK_ERROR_FRAGMENTED_POOL};
        return errors[force_exhaust--];
    }
    *set = (VkDescriptorSet)(uintptr_t)(50+allocations);
    return alloc_result;
}
static VkPipeline post_pipeline(const char *name, VkFormat format, bool optional) {
    pipeline_attempts++;
    return fail_pipeline || pipeline_attempts == fail_pipeline_attempt ? VK_NULL_HANDLE : (VkPipeline)1;
}
static VkImageView post_view(TexBackend *tex) { return fail_view ? VK_NULL_HANDLE : (VkImageView)2; }
static VkSampler vk_default_sampler(bool linear) { return (VkSampler)3; }
static VkSampler vk_try_default_sampler(bool linear) { return fail_sampler ? VK_NULL_HANDLE : vk_default_sampler(linear); }
static void vk_full_barrier(VkCommandBuffer cb) {}
static bool vk_begin_rendering(VkCommandBuffer cb, const VkRenderingInfo *ri, const VkFormat *formats,
                               VkFormat depth, VkSampleCountFlagBits samples) {
    begins++;
    assert(!active && ri->pColorAttachments->imageView);
    if (fail_begin) return false;
    active = 1;
    return true;
}
static void vk_end_rendering(VkCommandBuffer cb) { assert(active); active = 0; }
static void ss_forget(void) {}
VKAPI_ATTR void VKAPI_CALL vkUpdateDescriptorSets(VkDevice dev, uint32_t n, const VkWriteDescriptorSet *writes,
                uint32_t ncopy, const VkCopyDescriptorSet *copies) {
    descriptor_writes++;
    for (uint32_t i=0; i<n; i++) {
        assert(writes[i].dstSet && writes[i].pImageInfo->imageView && writes[i].pImageInfo->sampler);
    }
}
VKAPI_ATTR void VKAPI_CALL vkCmdBindPipeline(VkCommandBuffer cb, VkPipelineBindPoint pt, VkPipeline p) {
    assert(active && p);
}
VKAPI_ATTR void VKAPI_CALL vkCmdBindDescriptorSets(VkCommandBuffer cb, VkPipelineBindPoint pt, VkPipelineLayout p,
    uint32_t first, uint32_t count, const VkDescriptorSet *sets, uint32_t ndyn, const uint32_t *dyn) {
    assert(active && *sets);
}
VKAPI_ATTR void VKAPI_CALL vkCmdSetViewport(VkCommandBuffer cb, uint32_t first, uint32_t n, const VkViewport *vp) {}
VKAPI_ATTR void VKAPI_CALL vkCmdSetScissor(VkCommandBuffer cb, uint32_t first, uint32_t n, const VkRect2D *sc) {}
VKAPI_ATTR void VKAPI_CALL vkCmdPushConstants(VkCommandBuffer cb, VkPipelineLayout layout, VkShaderStageFlags flags,
    uint32_t offset, uint32_t size, const void *pc) {}
VKAPI_ATTR void VKAPI_CALL vkCmdDraw(VkCommandBuffer cb, uint32_t nv, uint32_t ni, uint32_t first, uint32_t inst) {
    assert(active);
    draw_calls++;
}
/* PRODUCTION */
static void test_scene_invalidation(void);
static void check_partial_pool(unsigned current, unsigned count) {
    state = (Sub){.cur_pool = current, .npools = count};
    state.pools[current] = partial_pool;
    unsigned prior_creates = pools_created;
    pool_result = VK_ERROR_OUT_OF_HOST_MEMORY;
    assert(!alloc_set(post_set_layout, true));
    /* The original set needs fewer samplers and still fits at the saved cursor. */
    assert(state.cur_pool == current && state.npools == count);
    assert(pools_created == prior_creates + (count < 16));
    assert(vk_alloc_set(original_set_layout));
    assert(state.cur_pool == current && state.npools == count);
    pool_result = VK_SUCCESS;
}
static void check_post_failure(unsigned *injected, bool attempted_begin) {
    TexBackend target = {1920, 1080, VK_FORMAT_R8G8B8A8_UNORM};
    const float constants[8] = {0};
    VkImageView view = injected == &fail_input ? VK_NULL_HANDLE : (VkImageView)7;
    unsigned prior_draws = draw_calls, prior_begins = begins, prior_writes = descriptor_writes;
    if (injected) *injected = 1;
    assert(!post_pass(VK_NULL_HANDLE, "hud_encode.frag", &view, 1, &target, constants, false, true));
    assert(draw_calls == prior_draws && !active && descriptor_writes == prior_writes);
    assert(begins == prior_begins + attempted_begin);
    if (injected) *injected = 0;
    alloc_result = pool_result = VK_SUCCESS;
    view = (VkImageView)7;
    assert(post_pass(VK_NULL_HANDLE, "hud_encode.frag", &view, 1, &target, constants, false, true));
    assert(draw_calls == prior_draws + 1 && !active);
    assert(post_pass(VK_NULL_HANDLE, "ordinary", &view, 1, &target, constants, false, false));
    assert(draw_calls == prior_draws + 2 && !active);
}
int main(void) {
    pool_result = VK_ERROR_OUT_OF_HOST_MEMORY;
    check_post_failure(NULL, false);
    assert(state.cur_pool == 0 && state.npools == 1);
    alloc_result = VK_ERROR_OUT_OF_DEVICE_MEMORY;
    check_post_failure(NULL, false);
    assert(state.cur_pool == 0 && state.npools == 1);
    check_post_failure(&fail_input, false);
    check_post_failure(&fail_view, false);
    check_post_failure(&fail_pipeline, false);
    check_post_failure(&fail_sampler, false);
    check_post_failure(&fail_begin, true);
    test_scene_invalidation();
    check_partial_pool(15, 16);
    check_partial_pool(0, 1);
    state = (Sub){0};
    force_exhaust = 2; /* retire a fragmented pool and an exhausted pool, then retry */
    assert(alloc_set(post_set_layout, true));
    assert(state.cur_pool == 0 && state.npools == 3);
    state.cur_pool = state.npools = 16;
    unsigned before = pools_created;
    assert(!alloc_set(post_set_layout, true));
    assert(state.cur_pool == 16 && state.npools == 16 && pools_created == before);
    return 0;
}
"""

target_fixture = r"""
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <assert.h>
#include <vulkan/vulkan_core.h>
typedef struct { uint32_t width, height; VkFormat format; VkImage image; } TexBackend;
typedef struct { int unused; } HudGpuDraw;
static struct { VkDevice dev; } g_vk;
static bool fail_view, fail_begin, active;
static unsigned begins, draws, deferred, destroyed;
#define LOG(...) ((void)0)
static void vk_full_barrier(VkCommandBuffer cb) {}
static VkImageView vk_image_view(TexBackend *dst, VkImageViewType type, VkFormat fmt, unsigned x, unsigned y,
                                 unsigned z, unsigned w, VkComponentMapping sw, VkImageAspectFlags flags) {
    return fail_view ? VK_NULL_HANDLE : (VkImageView)1;
}
VKAPI_ATTR VkResult VKAPI_CALL vkCreateImageView(VkDevice dev, const VkImageViewCreateInfo *info,
    const VkAllocationCallbacks *callbacks, VkImageView *view) {
    if (fail_view) return VK_ERROR_OUT_OF_DEVICE_MEMORY;
    *view = (VkImageView)2;
    return VK_SUCCESS;
}
VKAPI_ATTR void VKAPI_CALL vkDestroyImageView(VkDevice dev, VkImageView view, const VkAllocationCallbacks *callbacks) {
    assert(!active && view == (VkImageView)2);
    destroyed++;
}
static void vk_defer_view(VkImageView view) { assert(!active && view == (VkImageView)2); deferred++; }
static bool vk_begin_rendering(VkCommandBuffer cb, const VkRenderingInfo *ri, const VkFormat *formats,
                               VkFormat depth, VkSampleCountFlagBits samples) {
    begins++;
    assert(!active && ri->pColorAttachments->imageView);
    if (fail_begin) return false;
    active = true;
    return true;
}
static void vk_end_rendering(VkCommandBuffer cb) { assert(active); active = false; }
static void ss_forget(void) {}
static void hud_replay(VkCommandBuffer cb, const HudGpuDraw *draw) { assert(active); draws++; }
/* PRODUCTION */
int main(void) {
    TexBackend target = {1920, 1080, VK_FORMAT_R8G8B8A8_UNORM, (VkImage)1};
    HudGpuDraw draw = {0};
    fail_view = true;
    assert(!hud_render_into(VK_NULL_HANDLE, &target, &draw, VK_FORMAT_R8G8B8A8_UNORM));
    assert(!hud_render_into(VK_NULL_HANDLE, &target, &draw, VK_FORMAT_R8G8B8A8_SRGB));
    assert(!begins && !draws && !destroyed && !deferred);
    fail_view = false;
    fail_begin = true;
    assert(!hud_render_into(VK_NULL_HANDLE, &target, &draw, VK_FORMAT_R8G8B8A8_SRGB));
    assert(begins == 1 && !draws && destroyed == 1 && !deferred);
    assert(!hud_render_into(VK_NULL_HANDLE, &target, &draw, VK_FORMAT_R8G8B8A8_UNORM));
    assert(begins == 2 && !draws && destroyed == 1 && !deferred);
    fail_begin = false;
    assert(hud_render_into(VK_NULL_HANDLE, &target, &draw, VK_FORMAT_R8G8B8A8_SRGB));
    assert(begins == 3 && draws == 1 && destroyed == 1 && deferred == 1);
    return 0;
}
"""

swap_fixture = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <vulkan/vulkan_core.h>
#define __ANDROID__
#define BOTW_LSFG
#define __ATOMIC_RELAXED 0
static bool surface_lost, split = true, changed, captured, acquired;
static unsigned scenario, acquires, resets, invalidations, generated, original;
static uint64_t swapchain_generation, total_frames, vs_period, g_present_at;
static uint64_t original_generation;
static void *window;
typedef struct { uint32_t width, height; } TexBackend;
static struct { VkSwapchainKHR swapchain; VkExtent2D sc_extent; } g_vk;
static bool SDL_GetWindowSizeInPixels(void *win, int *w, int *h) { *w = g_vk.sc_extent.width; *h = g_vk.sc_extent.height; return true; }
static uint64_t SDL_GetTicksNS(void) { return 0; }
static uint64_t plat_now_ns(void) { return 2; }
static bool vk_fg_hud_enabled(uint64_t frame) { return split; }
static void vk_fg_hud_reset(void) { resets++; }
static void vk_hud_invalidate_frame(void) { captured = false; invalidations++; }
static void recreate(void) {
    changed = true;
    swapchain_generation++;
    g_vk.sc_extent = (VkExtent2D){1024, 720};
    /* A driver may recycle the same handle. Check the epoch even in this case. */
}
static bool vk_frame_begin(const float black[4]) {
    assert(!acquired);
    acquires++;
    if (scenario == 1 && !changed) recreate();
    if ((scenario == 4 && acquires == 3) || (scenario == 5 && acquires == 1)) recreate();
    if (scenario == 3 && acquires == 1) return false;
    acquired = true;
    return true;
}
static int vk_fg_frame(TexBackend *b, TexBackend **out, uint64_t *hold, uint64_t vsync) {
    out[0] = out[1] = b;
    *hold = 16;
    return captured && scenario != 5 ? 2 : 0;
}
static VkCommandBuffer vk_cmd(void) { return VK_NULL_HANDLE; }
static void vk_present_draw(VkCommandBuffer cb, TexBackend *b, float vx, float vy, float vw, float vh, const float *pv) {
    assert(acquired);
    generated++;
}
static void menu_render(void *cb, unsigned w, unsigned h) {}
static void vk_frame_end(const char *capture) {
    assert(acquired);
    acquired = false;
    g_present_at = 0;
    if (scenario == 2 && !changed) recreate();
}
/* PRODUCTION */
static void reset(unsigned next, bool hud) {
    scenario = next;
    split = hud;
    changed = acquired = surface_lost = false;
    captured = true;
    acquires = resets = invalidations = generated = original = 0;
    swapchain_generation = 1;
    g_vk.sc_extent = (VkExtent2D){1920,1080};
    g_vk.swapchain = (VkSwapchainKHR)1;
}
int main(void) {
    reset(0, true); simulate();
    assert(acquires == 3 && generated == 2 && original == 1 && original_generation == 1 && !resets);
    reset(1, true); simulate();
    assert(acquires == 1 && generated == 0 && original == 1 && original_generation == 2 && resets == 1 && invalidations == 1);
    assert(g_vk.sc_extent.width == 1024 && !g_present_at);
    reset(2, true); simulate();
    assert(acquires == 2 && generated == 1 && original == 1 && original_generation == 2 && resets == 1 && invalidations == 1);
    reset(3, true); simulate();
    assert(acquires == 2 && generated == 0 && original == 1 && resets == 1 && invalidations == 1);
    reset(4, true); simulate();
    assert(acquires == 3 && generated == 2 && original == 1 && original_generation == 2 && resets == 1 && invalidations == 1);
    reset(5, true); simulate();
    assert(acquires == 1 && generated == 0 && original == 1 && original_generation == 2 && resets == 1 && invalidations == 1);
    reset(1, false); simulate();
    assert(acquires == 3 && generated == 2 && original == 1 && !resets && !invalidations);
    return 0;
}
"""


scene_fixture = r'''
typedef struct NvnTexture { int unused; } NvnTexture;
static NvnTexture target;
static struct {
    HudLayerState policy;
    NvnTexture *target, *scene;
    TexBackend *encoded[3], *decoded[3], *generated[3], *intermediate[3];
    VkImageView srgb[3];
    VkImage scene_image;
    uint32_t width, height;
    int generations, count;
    uint64_t frame, hold;
} hud;
enum { HUD_ENCODED, HUD_DECODED_FIRST, HUD_GENERATED };
static TexBackend images[5];
static TexBackend *post_image(int slot, uint32_t w, uint32_t h, VkFormat f) {
    TexBackend *image = &images[slot];
    *image = (TexBackend){w, h, f};
    return image;
}
static VkCommandBuffer vk_cmd(void) { return VK_NULL_HANDLE; }
'''
totk_scene_fixture = r'''
static void post_image_discard(TexBackend *image) {}
static void hud_invalidate_target(NvnTexture *texture) {
    hud_layer_invalidate(&hud.policy, (uint64_t)(uintptr_t)texture);
}
'''
botw_scene_fixture = r'''
static void vk_end_pass(void) {}
static void vk_hud_invalidate_frame(void) {
    hud_layer_invalidate(&hud.policy, (uint64_t)(uintptr_t)hud.scene);
}
static int vk_fg_hud_prepare(TexBackend *encoded, TexBackend **outputs, VkImageView *views, uint64_t *hold) {
    outputs[0] = encoded;
    return 1;
}
'''
totk_generation_fixture = r'''
static int vk_fg_hud_generate(TexBackend *scene, TexBackend **outputs) {
    outputs[0] = vk_hud_encode(scene);
    return outputs[0] ? 1 : -1;
}
'''
test_scene = r'''
static void test_scene_invalidation(void) {
    TexBackend scene = {1920, 1080, VK_FORMAT_R8G8B8A8_UNORM};
    for (unsigned fail = 1; fail <= 2; fail++) {
        hud.policy = (HudLayerState){0};
        hud.frame++;
        fail_pipeline_attempt = pipeline_attempts + fail;
        /* Call the real capture hook, before any compatibility pass, descriptor or draw. */
        /* SCENE */
        assert(hud.policy.phase == HUD_LAYER_INVALID);
        assert(hud_layer_input(true, hud_layer_present_ready(&hud.policy, hud.frame)) == HUD_INPUT_ORIGINAL_ONLY);
        assert(!active);
    }
    fail_pipeline_attempt = 0;
    hud.policy = (HudLayerState){0};
    hud.frame++;
    /* SCENE */
    assert(hud.policy.phase == HUD_LAYER_COLLECTING);
    assert(!active);
}
'''
def test_project(root, vulkan_headers):
    root = root.resolve()
    name = root.name
    vk = root/"runtime/nvn/vulkan"
    common = root/"runtime/lsfg_hud_common"
    api = (vk/"exec.c").read_text()
    allocator = function(api, "static VkDescriptorSet alloc_set(")
    ordinary = function(api, "VkDescriptorSet vk_alloc_set(")
    pass_code = function(api, "static bool post_pass(")

    layers = (vk/"hud_layers.inc").read_text()
    totk = "static bool hud_render_into(" in layers
    if totk:
        layer_code = (scene_fixture + totk_scene_fixture + function(layers, "TexBackend *vk_hud_encode(") +
                      totk_generation_fixture + function(layers, "static void hud_begin_scene("))
        scene_call = """
        hud.target = &target;
        hud_layer_scene(&hud.policy, hud.frame, (uint64_t)(uintptr_t)hud.target);
        hud_begin_scene(&scene);
"""
        fixture = post_fixture
        if os.getenv("INJECT_MUTATION") == "missed-begin":
            pass_code = pass_code.replace("&& optional) return false;", "&& false) return false;")
    else:
        layer_code = scene_fixture + botw_scene_fixture + function(layers, "static void hud_start_scene(")
        scene_call = "        hud_start_scene(&target, &scene);"
        fixture = post_fixture.replace("uint32_t width, height; VkFormat format; }", "uint32_t width, height; VkFormat format; VkImage image; }").replace(
            "1920, 1080, VK_FORMAT_R8G8B8A8_UNORM};", "1920, 1080, VK_FORMAT_R8G8B8A8_UNORM, (VkImage)1};").replace(
            "static uint64_t drvt_t0(void) { return 0; }\n", "").replace("static void drvt_add(int kind, uint64_t time) {}\n", "")
        layer_code = layer_code.replace("(TexBackend){w, h, f};", "(TexBackend){w, h, f, (VkImage)1};")
    scene_test = test_scene.replace("/* SCENE */", scene_call)
    if not totk:
        scene_test = scene_test.replace("1920, 1080, VK_FORMAT_R8G8B8A8_UNORM};", "1920, 1080, VK_FORMAT_R8G8B8A8_UNORM, (VkImage)1};")
    run(f"{name} optional descriptor / view / pipeline / sampler / begin",
        "\n".join((allocator, ordinary, pass_code, layer_code, scene_test)), fixture, common, vulkan_headers)
    if totk:
        code = function((vk/"hud_layers.inc").read_text(), "static bool hud_render_into(")
        run("TOTK cached and temporary attachment cleanup", code, target_fixture, common, vulkan_headers)
    else:
        source = (vk/"device.c").read_text()
        helper = function(source, "static bool hud_layout_current(")
        partial = source[source.index("    static const float black[4]", source.index("static bool hud_layout_current(")):]
        partial = partial[:partial.index("    uint64_t nd = ")]
        placement_end = source.index("} FgPlacement;") + len("} FgPlacement;")
        placement_start = source.rindex("typedef struct {", 0, placement_end)
        fixture_body = """
static void simulate(void) {
    TexBackend game = {1920,1080}, *b = &game;
""" + partial.replace("        extern int vk_fg_frame(TexBackend *game, TexBackend **gen, uint64_t *hold_ns, uint64_t vsync_ns);\n", "").replace(
            "    static FgPlacement fg_place;",
            "    FgPlacement fg_place = {.ok=true, .swapchain=g_vk.swapchain, .generation=swapchain_generation, .game_width=1920, .game_height=1080};").replace(
            "    uint64_t t0 = SDL_GetTicksNS();\n", "    (void)SDL_GetTicksNS();\n") + """
    if (have) {
        assert(acquired);
        if (scenario == 4 || scenario == 5) assert(!g_present_at);
        original++;
        original_generation = swapchain_generation;
        vk_frame_end(NULL);
    }
}
"""
        if os.getenv("INJECT_MUTATION") == "stale-acquire":
            fixture_body = fixture_body.replace(
                "if (split && !hud_layout_current(&fg_place, b)) {\n                // The acquired image",
                "if (false) {\n                // The acquired image")
        run("BOTW preflight to successful acquire / generated present epoch changes",
            source[placement_start:placement_end] + "\n" + helper + "\n" + fixture_body, swap_fixture, common, vulkan_headers)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, action="append",
                        help="TOTKDroid or BOTWRecompAndroid checkout. Repeat to run both.")
    parser.add_argument("--vulkan-headers", type=Path,
                        help="Include directory containing vulkan/vulkan_core.h, if absent from the host compiler.")
    options = parser.parse_args()
    for project in options.project_root or [ROOT]:
        test_project(project, options.vulkan_headers)
