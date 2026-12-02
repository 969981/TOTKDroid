// Included after post_pass: uses the renderer's private GPU state without exposing
// it as a second public rendering API. All capture/replay work stays on the GPU.
#if defined(__ANDROID__) && defined(TOTK_LSFG)
#include "lsfg/lsfg.h"
enum { HUD_ENCODED = POST_HUD_FIRST, HUD_DECODED_FIRST = HUD_ENCODED + 1 };
_Static_assert(HUD_DECODED_FIRST + LSFG_MAX_GENERATIONS <= POST_IMAGES, "HUD post images exceed storage");
typedef struct {
    __typeof__(ss) state;
    VkDynVi vi;
    uint32_t streams, count, inst, first, base_inst;
    int32_t base_vertex;
    bool indexed;
} HudGpuDraw;
static struct {
    HudLayerState policy;
    NvnTexture *target, *output;
    VkExtent2D extent;
    VkFormat format;
    VkImage target_image, output_image;
    TexBackend *encoded[LSFG_MAX_GENERATIONS], *decoded[LSFG_MAX_GENERATIONS];
    int generations;
    uint64_t frame, split_frames, fallback_frames;
    bool prepared;
} hud;

static void hud_capture_reset(void) { memset(&hud, 0, sizeof hud); }
static bool hud_capture_tracking(void) {
    return hud.target && (hud.policy.phase == HUD_LAYER_COLLECTING || hud.policy.phase == HUD_LAYER_READY) &&
           hud.frame == renderer_present_count();
}
static bool hud_matches_texture(NvnTexture *t, NvnTexture *target, VkImage image) {
    if (!t || !image) return false;
    const TexBackend *b = t->backend;
    if (t == target || (b && b->image == image)) return true;
    for (int i = 0; i < naliases; i++)
        if (aliases[i].dst == t && aliases[i].simg == image && alias_valid(&aliases[i])) return true;
    return false;
}
static void hud_invalidate_target(NvnTexture *t) {
    if (!t || !hud_capture_tracking()) return;
    // Once the generated outputs have been recorded, recycling the original
    // scene is harmless. Writes to the final display image still invalidate.
    if (hud_matches_texture(t, hud.output, hud.output_image) ||
        (!hud.prepared && hud_matches_texture(t, hud.target, hud.target_image)))
        hud_layer_invalidate(&hud.policy, (uint64_t)(uintptr_t)hud.target);
}

static void hud_invalidate_storage_images(int stage, ShaderInfo *info) {
    if (!hud_capture_tracking()) return;
    for (int i = 0; i < info->ntex; i++)
        if (info->tex[i].is_image) hud_invalidate_target(shader_texture_object(stage, &info->tex[i]));
}

// The caller has drained queued draw commands. Record all replay state and the
// draw directly in the same command stream as its render pass.
static void hud_replay(VkCommandBuffer cb, const HudGpuDraw *d) {
    const __typeof__(ss) *s = &d->state;
    vkCmdBindPipeline(cb, VK_PIPELINE_BIND_POINT_GRAPHICS, s->pipe);
    if (g_vk.dyn_vi) vkCmdSetVertexInputEXT(cb, d->vi.nb, d->vi.vb, d->vi.na, d->vi.va);
    if (g_vk.eds) {
        vkCmdSetDepthTestEnable(cb, s->dt);
        vkCmdSetDepthWriteEnable(cb, s->dw);
        vkCmdSetDepthCompareOp(cb, s->dop);
        vkCmdSetStencilTestEnable(cb, s->sten);
        vkCmdSetCullMode(cb, s->cull);
        vkCmdSetFrontFace(cb, s->ff);
        vkCmdSetPrimitiveTopology(cb, s->topo);
    }
    if (g_vk.eds2) {
        vkCmdSetPrimitiveRestartEnable(cb, s->pre);
        vkCmdSetDepthBiasEnable(cb, s->dbe);
    }
    vkCmdSetDepthBias(cb, s->db[1], s->db[2], s->db[0]);
    vkCmdSetBlendConstants(cb, s->bc);
    vkCmdSetViewport(cb, 0, 1, &s->vp);
    vkCmdSetScissor(cb, 0, 1, &s->sc);
    vkCmdBindDescriptorSets(cb, VK_PIPELINE_BIND_POINT_GRAPHICS, s->layout, 0, 2, s->sets, s->ndyn, s->dyn);
    for (uint32_t i = 0; i < 17; i++) if (d->streams & (1u << i))
        vkCmdBindVertexBuffers(cb, i, 1, &s->vb[i], &s->vo[i]);
    if (d->indexed) {
        vkCmdBindIndexBuffer(cb, s->ib, s->io, s->it);
        vkCmdDrawIndexed(cb, d->count, d->inst, 0, d->base_vertex, d->base_inst);
    } else vkCmdDraw(cb, d->count, d->inst, d->first, d->base_inst);
}
static bool hud_render_into(VkCommandBuffer cb, TexBackend *dst, const HudGpuDraw *draw, VkFormat format) {
    vk_full_barrier(cb);
    const VkComponentMapping identity = {0};
    VkImageView view;
    bool temporary = format != dst->format;
    if (temporary) {
        // LSFG's UNORM image has STORAGE usage. Its sRGB view is an attachment
        // only: sRGB storage views are unsupported even on mutable images.
        VkImageViewUsageCreateInfo usage = {.sType = VK_STRUCTURE_TYPE_IMAGE_VIEW_USAGE_CREATE_INFO,
            .usage = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT};
        VkImageViewCreateInfo info = {.sType = VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO, .pNext = &usage,
            .image = dst->image, .viewType = VK_IMAGE_VIEW_TYPE_2D, .format = format,
            .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}};
        VkResult result = vkCreateImageView(g_vk.dev, &info, NULL, &view);
        if (result != VK_SUCCESS) {
            LOG("[lsfg-hud] final color view creation failed: %d\n", result);
            return false;
        }
    } else view = vk_image_view(dst, VK_IMAGE_VIEW_TYPE_2D, format, 0, 1, 0, 1, identity, VK_IMAGE_ASPECT_COLOR_BIT);
    if (!view) return false;
    VkRenderingAttachmentInfo ca = {.sType = VK_STRUCTURE_TYPE_RENDERING_ATTACHMENT_INFO,
        .imageView = view, .imageLayout = VK_IMAGE_LAYOUT_GENERAL,
        .loadOp = VK_ATTACHMENT_LOAD_OP_LOAD, .storeOp = VK_ATTACHMENT_STORE_OP_STORE};
    VkRenderingInfo ri = {.sType = VK_STRUCTURE_TYPE_RENDERING_INFO,
        .renderArea = {{0, 0}, {dst->width, dst->height}}, .layerCount = 1,
        .colorAttachmentCount = 1, .pColorAttachments = &ca};
    if (!vk_begin_rendering(cb, &ri, &format, VK_FORMAT_UNDEFINED, VK_SAMPLE_COUNT_1_BIT)) {
        if (temporary) vkDestroyImageView(g_vk.dev, view, NULL);
        return false;
    }
    hud_replay(cb, draw);
    vk_end_rendering(cb);
    if (temporary) vk_defer_view(view);
    ss_forget();
    return true;
}

static bool hud_simple_draw(Prog *pr, Pipe *pp, bool final_copy) {
    if (pp->k.ncolor != 1 || pp->k.samples != VK_SAMPLE_COUNT_1_BIT ||
        pp->k.depth != VK_FORMAT_UNDEFINED || pp->k.stencil != VK_FORMAT_UNDEFINED ||
        ss.dt || ss.dw || ss.sten || nfeedback || ninplace || pp->k.a2c ||
        !hud_layer_replay_memory(pr->vi->uses_gmem | pr->fi->uses_gmem,
                                pr->vi->uses_gmem_store | pr->fi->uses_gmem_store)) return false;
    for (int i = 0; i < pr->fi->ntex; i++)
        if (pr->fi->tex[i].is_image || (!final_copy && hud_matches_texture(shader_texture_object(1, &pr->fi->tex[i]),
                                                                       hud.target, hud.target_image))) return false;
    for (int i = 0; i < pr->vi->ntex; i++)
        if (pr->vi->tex[i].is_image || hud_matches_texture(shader_texture_object(0, &pr->vi->tex[i]),
                                                         hud.target, hud.target_image)) return false;
    return true;
}

static bool hud_fullscreen(const TexBackend *b) {
    return ss.vp.x == 0 && ss.vp.y == (float)b->height &&
           ss.vp.width == (float)b->width && ss.vp.height == -(float)b->height &&
           ss.sc.offset.x == 0 && ss.sc.offset.y == 0 &&
           ss.sc.extent.width == b->width && ss.sc.extent.height == b->height;
}

static const void *hud_transient_bytes(VkBuffer buffer, VkDeviceSize offset, uint64_t size) {
    for (int i = 0; i < nchunks; i++)
        if (chunks[i].buf == buffer && offset <= chunks[i].used && size <= chunks[i].used - offset)
            return chunks[i].ptr + offset;
    return NULL;
}

static bool hud_boundary_fullscreen(const Prog *pr, const Pipe *pp, const VkDynVi *vi, const void *indices,
                                    bool indexed, uint32_t count, uint32_t inst, uint32_t first,
                                    int32_t base_vertex, uint32_t base_inst, bool final_copy) {
    if (!hud_record_boundary || !indexed || !indices || ss.it != VK_INDEX_TYPE_UINT16 ||
        ss.topo != VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST || ss.cull != VK_CULL_MODE_BACK_BIT ||
        !pp->k.poly_fill || st.poly[1] != 1 || st.prim_restart) return false;
    uint64_t size = final_copy ? TOTK_HUD_FINAL_BYTES : TOTK_HUD_SCENE_BYTES;
    const void *vertices = hud_transient_bytes(ss.vb[0], ss.vo[0], size);
    if (!vertices) return false;
    const void *matrix = NULL;
    if (final_copy && hud_boundary_cb3.range >= 0x60)
        matrix = hud_transient_bytes(hud_boundary_cb3.buffer, hud_boundary_cb3.offset + 0x20, 0x40);
    const TotkHudGeometry shape = {
        .vertex_hash = hud_shader_hash(pr->code[0]),
        .stream_hash = hmix(1469598103934665603ull, vertices, size),
        .count = count, .instances = inst, .first = first, .base_vertex = base_vertex, .base_instance = base_inst,
        .attributes = pr->vi->attr_mask, .streams = g_vk.dyn_vi ? vi->used_streams : pp->k.used_streams,
        .constant_buffers = pr->vi->cbuf_mask, .attribute0 = st.attrib[0], .attribute1 = st.attrib[1],
        .stride0 = st.stream[0][0], .divisor0 = g_vk.dyn_vi ? vi->divisor[0] : pp->k.divisor[0],
        .indices = indices, .transform = matrix, .indexed_triangles = true, .depth_minus_one = pr->vkey.depth_minus_one,
        .flip_y = pr->vkey.flip_y, .front_ccw = ss.ff == VK_FRONT_FACE_COUNTER_CLOCKWISE,
    };
    return totk_hud_geometry_matches(&shape, final_copy);
}

TexBackend *vk_hud_encode(TexBackend *scene) {
    TexBackend *encoded = post_image(HUD_ENCODED, scene->width, scene->height, VK_FORMAT_R8G8B8A8_UNORM);
    if (!encoded) return NULL;
    VkImageView src[1] = {post_view(scene)};
    const float pc[8] = {0};
    return post_pass(vk_cmd(), "hud_encode.frag", src, 1, encoded, pc, false, true) ? encoded : NULL;
}

static void hud_begin_scene(TexBackend *scene) {
    hud.generations = vk_fg_hud_generate(scene, hud.encoded);
    if (hud.generations < 0) {
        hud_invalidate_target(hud.target);
        return;
    }
    if (!hud.generations) return;
    for (int i = 0; i < hud.generations; i++) {
        hud.decoded[i] = post_image(HUD_DECODED_FIRST + i, scene->width, scene->height, scene->format);
        if (hud.decoded[i]) continue;
        for (int j = 0; j < i; j++) post_image_discard(hud.decoded[j]);
        hud_invalidate_target(hud.target);
        return;
    }
    const VkImageView original = post_view(scene);
    const float pc[8] = {0};
    for (int i = 0; i < hud.generations; i++) {
        VkImageView src[2] = {post_view(hud.encoded[i]), original};
        if (!post_pass(vk_cmd(), "hud_decode.frag", src, 2, hud.decoded[i], pc, false, true)) {
            hud_invalidate_target(hud.target);
            return;
        }
    }
}

static bool hud_copy_source(Prog *pr, const VkDescriptorImageInfo *texture) {
    if (pr->fi->ntex != 1 || pr->fi->tex[0].type != TEXTYPE_2D || pr->fi->tex[0].is_image ||
        shader_texture_object(1, &pr->fi->tex[0]) != hud.target || scene_up.t == hud.target) return false;
    TexBackend *scene = hud.target->backend;
    if (!scene || scene->image != hud.target_image || !texture->sampler || !texture->imageView) return false;
    if (texture->imageView == post_view(scene)) return true;
    // A B10G11R11 view with alpha explicitly set to one also reads the same texels.
    const VkComponentMapping rgb_one = {VK_COMPONENT_SWIZZLE_R, VK_COMPONENT_SWIZZLE_G,
                                        VK_COMPONENT_SWIZZLE_B, VK_COMPONENT_SWIZZLE_ONE};
    return texture->imageView == vk_image_view(scene, VK_IMAGE_VIEW_TYPE_2D, scene->format,
                                               0, 1, 0, 1, rgb_one, VK_IMAGE_ASPECT_COLOR_BIT);
}

static bool hud_finish_draw(Prog *pr, VkSampler sampler, HudGpuDraw draw, VkFormat format) {
    const uint32_t scene_binding = 32;  // the final fragment shader's only image
    VkCopyDescriptorSet copies[MAX_BIND];
    uint32_t ncopy = 0;
    bool has_scene = false;
    for (int i = 0; i < pr->nbinds; i++) {
        const VkBindingInfo *b = &pr->binds[i];
        if (b->set != 1) continue;
        if (b->binding == scene_binding && b->type == VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER) {
            has_scene = true;
            continue;
        }
        copies[ncopy++] = (VkCopyDescriptorSet){.sType = VK_STRUCTURE_TYPE_COPY_DESCRIPTOR_SET,
            .srcSet = draw.state.sets[1], .srcBinding = b->binding, .dstBinding = b->binding, .descriptorCount = 1};
    }
    if (!has_scene || !hud.generations) return has_scene;
    uint64_t seq = vk_pending_seq();
    vk_end_pass();
    if (seq != vk_pending_seq()) return false;
    VkCommandBuffer cb = vk_cmd();
    for (int i = 0; i < hud.generations; i++) {
        VkImageView source = post_view(hud.decoded[i]);
        if (!source) return false;
        VkDescriptorSet fragment = alloc_set(pr->set_layout[1], true);
        if (!fragment) return false;
        for (uint32_t j = 0; j < ncopy; j++) copies[j].dstSet = fragment;
        VkDescriptorImageInfo image = {sampler, source, VK_IMAGE_LAYOUT_GENERAL};
        VkWriteDescriptorSet write = {.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, .dstSet = fragment,
            .dstBinding = scene_binding, .descriptorCount = 1, .descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,
            .pImageInfo = &image};
        vkUpdateDescriptorSets(g_vk.dev, 1, &write, ncopy, copies);
        draw.state.sets[1] = fragment;
        if (!hud_render_into(cb, hud.encoded[i], &draw, format)) return false;
    }
    vk_full_barrier(cb);  // final attachment writes are sampled by presentation
    return true;
}

static void hud_after_draw(Prog *pr, Pipe *pp, const VkDynVi *vi, const VkDescriptorImageInfo *textures,
                           const void *indices, uint32_t writes, bool indexed, uint32_t count, uint32_t inst, uint32_t first,
                           int32_t base_vertex, uint32_t base_inst) {
    if (g_game_version != GAME_V_143 || !vk_fg_hud_enabled()) return;
    uint64_t frame = renderer_present_count();
    if (hud_failed_sync_frame == frame) return;
    if (hud.frame != frame) {
        hud.frame = frame;
        hud.policy = (HudLayerState){0};
        hud.target = hud.output = NULL;
        hud.target_image = hud.output_image = VK_NULL_HANDLE;
        hud.generations = 0;
        hud.prepared = false;
    }
    hud_invalidate_storage_images(0, pr->vi);
    hud_invalidate_storage_images(1, pr->fi);
    NvnTexture *target = st.rt.ncolor == 1 ? st.rt.color[0] : NULL;
    if (!target) {
        for (int i = 0; i < st.rt.ncolor; i++) if (writes & (1u << i)) hud_invalidate_target(st.rt.color[i]);
        return;
    }
    if (!(writes & 1)) return;
    // Verified in Odin 3 captures: this draw composites scene+bloom, immediately
    // followed by NPC labels and the stamina wheel in the SAME rendering pass.
    if (g_cur_fs_hash == TOTK_HUD_SCENE_FS && vk_texture_scale_group(target) == RS_OUT &&
        target->format == 0x3f && !st.rt.depth && !(pp->k.blend_on & 1) &&
        (pp->k.write_mask[0] & 7) == 7 &&
        st.viewport[0][0] == 0 && st.viewport[0][1] == 0 &&
        st.viewport[0][2] == target->width && st.viewport[0][3] == target->height) {
        if (hud.target) {
            // Feeding two scene composites from one original into LSFG would advance history twice.
            hud_layer_invalidate(&hud.policy, (uint64_t)(uintptr_t)hud.target);
            return;
        }
        TexBackend *b = target->backend;
        if (!b || b->layers != 1 || b->levels != 1 || b->samples != 1 || b->format != VK_FORMAT_B10G11R11_UFLOAT_PACK32 ||
            b->format != pp->k.color[0] || !hud_fullscreen(b) || pr->fi->uses_discard ||
            !hud_boundary_fullscreen(pr, pp, vi, indices, indexed, count, inst, first, base_vertex, base_inst, false)) return;
        vk_end_pass();
        hud.target = target;
        hud.target_image = b->image;
        hud.extent = (VkExtent2D){b->width, b->height};
        hud.format = b->format;
        hud_layer_scene(&hud.policy, frame, (uint64_t)(uintptr_t)target);
        hud_begin_scene(b);
        return;
    }
    if (hud.prepared) {
        hud_invalidate_target(target);
        return;
    }
    if (hud.policy.phase != HUD_LAYER_COLLECTING) return;
    bool final_copy = g_cur_fs_hash == TOTK_HUD_FINAL_FS;
    TexBackend *dst = target->backend;
    if (!dst || (target != hud.target && !final_copy)) return;
    HudGpuDraw draw = {.state = ss, .vi = *vi, .streams = g_vk.dyn_vi ? vi->used_streams : pp->k.used_streams,
        .count = count, .inst = inst, .first = first, .base_inst = base_inst,
        .base_vertex = base_vertex, .indexed = indexed};

    // Keep the game's actual output conversion shader, vertex buffers and
    // uniforms. Only its one source image will be replaced for generated frames.
    if (final_copy && target != hud.target &&
        target->format == 0x25 && (pp->k.color[0] == VK_FORMAT_R8G8B8A8_UNORM || pp->k.color[0] == VK_FORMAT_R8G8B8A8_SRGB) &&
        hud_layer_output_size(hud.target->width, hud.target->height, target->width, target->height) &&
        hud_layer_output_size(hud.extent.width, hud.extent.height, dst->width, dst->height) &&
        dst->layers == 1 && dst->levels == 1 && pp->k.write_mask[0] == 0xF && hud_fullscreen(dst) && !pr->fi->uses_discard &&
        !st.rt.depth && !(pp->k.blend_on & 1) && hud_simple_draw(pr, pp, true) && hud_copy_source(pr, textures)) {
        if (hud.policy.draws && hud_boundary_fullscreen(pr, pp, vi, indices, indexed, count, inst, first, base_vertex, base_inst, true) &&
            hud_finish_draw(pr, textures[0].sampler, draw, pp->k.color[0]) &&
            hud_layer_finish(&hud.policy, frame, (uint64_t)(uintptr_t)hud.target, vk_pending_seq())) {
            hud.output = target;
            hud.output_image = dst->image;
            hud.prepared = true;
            vk_fg_hud_finish(dst);
        } else hud_invalidate_target(hud.target);
        return;
    }
    if (target != hud.target) {
        hud_invalidate_target(target);
        return;
    }
    bool supported = dst->image == hud.target_image && pp->k.color[0] == hud.format &&
                     hud_simple_draw(pr, pp, false);
    hud_layer_draw(&hud.policy, frame, (uint64_t)(uintptr_t)target, supported);
    if (!supported) {
        static uint64_t seen[16];
        static int nseen;
        bool known = false;
        for (int i = 0; i < nseen; i++) known |= seen[i] == g_cur_fs_hash;
        if (!known && nseen < 16) {
            seen[nseen++] = g_cur_fs_hash;
            const uint8_t *b = pp->k.blend[0];
            LOG("[lsfg-hud] reject fs %016llx: colors %u samples %u depth %d stencil %d dt/dw/st %u/%u/%u "
                "feedback %d/%d a2c %u gmem read %d/%d store %d/%d blend %u: %u/%u op %u\n",
                (unsigned long long)g_cur_fs_hash, pp->k.ncolor, pp->k.samples, pp->k.depth, pp->k.stencil,
                ss.dt, ss.dw, ss.sten, nfeedback, ninplace, pp->k.a2c,
                pr->vi->uses_gmem, pr->fi->uses_gmem, pr->vi->uses_gmem_store, pr->fi->uses_gmem_store,
                pp->k.blend_on, b[1], b[2], b[5]);
        }
        return;
    }
    if (!hud.generations) return;  // capture still has to validate while the pacer warms up
    uint64_t seq = vk_pending_seq();
    vk_end_pass();
    if (seq != vk_pending_seq()) {
        hud_invalidate_target(target);
        return;
    }
    VkCommandBuffer cb = vk_cmd();
    for (int i = 0; i < hud.generations; i++) {
        if (!hud_render_into(cb, hud.decoded[i], &draw, hud.format)) {
            hud_invalidate_target(target);
            return;
        }
    }
}

bool vk_hud_present_ready(TexBackend *presented) {
    return presented && hud.prepared && presented->image == hud.output_image &&
           hud_failed_sync_frame != renderer_present_count() &&
           hud_layer_present_ready(&hud.policy, renderer_present_count()) &&
           hud_layer_output_size(hud.extent.width, hud.extent.height, presented->width, presented->height);
}

void vk_hud_report(bool ready, int generated) {
    if (ready) hud.split_frames++;
    else hud.fallback_frames++;
    uint64_t frame = renderer_present_count();
    if (frame % 120 == 0)
        LOG("[lsfg-hud] frame %llu: split %llu fallback %llu, UI draws %u, phase %d, generated %d\n",
            (unsigned long long)frame, (unsigned long long)hud.split_frames,
            (unsigned long long)hud.fallback_frames, hud.frame == frame ? hud.policy.draws : 0,
            hud.frame == frame ? hud.policy.phase : HUD_LAYER_NONE, generated);
}

#else
static void hud_capture_reset(void) {}
static void hud_invalidate_target(NvnTexture *t) { (void)t; }
static void hud_invalidate_storage_images(int stage, ShaderInfo *info) { (void)stage; (void)info; }
static void hud_after_draw(Prog *p, Pipe *pp, const VkDynVi *v, const VkDescriptorImageInfo *t,
                           const void *indices, uint32_t writes, bool ix, uint32_t n, uint32_t inst, uint32_t first,
                           int32_t base, uint32_t bi) {
    (void)p; (void)pp; (void)v; (void)t; (void)indices; (void)writes;
    (void)ix; (void)n; (void)inst; (void)first; (void)base; (void)bi;
}
#endif
