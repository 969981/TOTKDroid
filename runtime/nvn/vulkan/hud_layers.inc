// Included after post_pass: uses the renderer's private GPU state without exposing
// it as a second public rendering API. All capture/replay work stays on the GPU.
#if defined(__ANDROID__) && defined(TOTK_LSFG)
enum { HUD_SCENE = 7, HUD_BLACK = 8, HUD_WHITE = 9, HUD_ENCODED = 10, HUD_COMPOSITED = 11 };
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
    TexBackend *scene, *black, *white;
    HudGpuDraw final;
    VkDescriptorSetLayout fragment_layout;
    VkBindingInfo bindings[MAX_BIND];
    int nbindings;
    VkSampler sampler;
    VkFormat final_format;
    uint64_t frame, split_frames, fallback_frames;
    bool prepared;
} hud;

static bool hud_capture_on(void) {
    static int enabled = -1;
    static int fg_override = -1;
    if (enabled < 0) {
        const char *e = getenv("LARECOMP_LSFG_HUD");
        enabled = e && atoi(e) != 0;
        const char *fg = getenv("LARECOMP_LSFG");
        if (fg) fg_override = atoi(fg) != 0;
        if (enabled) LOG("[lsfg-hud] experimental GPU HUD separation enabled\n");
    }
    return enabled && g_game_version == 143 && (fg_override < 0 ? g_settings.lsfg : fg_override);
}
static void hud_capture_reset(void) { memset(&hud, 0, sizeof hud); }
static bool hud_capture_tracking(void) {
    return hud.target && (hud.policy.phase == HUD_LAYER_COLLECTING || hud.policy.phase == HUD_LAYER_READY);
}
static void hud_invalidate_target(NvnTexture *t) {
    // Once the generated outputs have been recorded, recycling the original
    // scene is harmless. Writes to the final display image still invalidate.
    if (hud.prepared && t == hud.target) return;
    if (t && (hud.target == t || hud.output == t))
        hud_layer_invalidate(&hud.policy, (uint64_t)(uintptr_t)hud.target);
}

// Rendering/pipeline barriers do not preserve dynamic state. Bind every captured
// value, including dynamic vertex input, rather than trusting the state filter.
static void hud_replay(VkCommandBuffer cb, const HudGpuDraw *d) {
    const __typeof__(ss) *s = &d->state;
    rpCmdBindPipeline(cb, VK_PIPELINE_BIND_POINT_GRAPHICS, s->pipe);
    if (g_vk.dyn_vi) rpCmdSetVertexInput(cb, d->vi.nb, d->vi.vb, d->vi.na, d->vi.va);
    rpCmdSetDepthTestEnable(cb, s->dt);
    rpCmdSetDepthWriteEnable(cb, s->dw);
    rpCmdSetDepthCompareOp(cb, s->dop);
    rpCmdSetStencilTestEnable(cb, s->sten);
    rpCmdSetCullMode(cb, s->cull);
    rpCmdSetFrontFace(cb, s->ff);
    rpCmdSetPrimitiveTopology(cb, s->topo);
    if (g_vk.eds2) {
        rpCmdSetPrimitiveRestartEnable(cb, s->pre);
        rpCmdSetDepthBiasEnable(cb, s->dbe);
    }
    rpCmdSetDepthBias(cb, s->db[1], s->db[2], s->db[0]);
    rpCmdSetBlendConstants(cb, s->bc);
    rpCmdSetViewport(cb, 0, 1, &s->vp);
    rpCmdSetScissor(cb, 0, 1, &s->sc);
    rpCmdBindDescriptorSets(cb, VK_PIPELINE_BIND_POINT_GRAPHICS, s->layout, 0, 2, s->sets, s->ndyn, s->dyn);
    for (uint32_t i = 0; i < 17; i++) if (d->streams & (1u << i))
        rpCmdBindVertexBuffers(cb, i, 1, &s->vb[i], &s->vo[i]);
    if (d->indexed) {
        rpCmdBindIndexBuffer(cb, s->ib, s->io, s->it);
        rpCmdDrawIndexed(cb, d->count, d->inst, 0, d->base_vertex, d->base_inst);
    } else rpCmdDraw(cb, d->count, d->inst, d->first, d->base_inst);
}
static void hud_render_into(VkCommandBuffer cb, TexBackend *dst, const HudGpuDraw *draw, VkFormat format) {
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
        VK_CHECK(vkCreateImageView(g_vk.dev, &info, NULL, &view));
    } else view = vk_image_view(dst, VK_IMAGE_VIEW_TYPE_2D, format, 0, 1, 0, 1, identity, VK_IMAGE_ASPECT_COLOR_BIT);
    VkRenderingAttachmentInfo ca = {.sType = VK_STRUCTURE_TYPE_RENDERING_ATTACHMENT_INFO,
        .imageView = view, .imageLayout = VK_IMAGE_LAYOUT_GENERAL,
        .loadOp = VK_ATTACHMENT_LOAD_OP_LOAD, .storeOp = VK_ATTACHMENT_STORE_OP_STORE};
    VkRenderingInfo ri = {.sType = VK_STRUCTURE_TYPE_RENDERING_INFO,
        .renderArea = {{0, 0}, {dst->width, dst->height}}, .layerCount = 1,
        .colorAttachmentCount = 1, .pColorAttachments = &ca};
    vk_begin_rendering(cb, &ri, &format, VK_FORMAT_UNDEFINED, VK_SAMPLE_COUNT_1_BIT);
    hud_replay(cb, draw);
    vk_end_rendering(cb);
    if (temporary) vk_defer_view(view);
    ss_forget();
}

static bool hud_simple_draw(Prog *pr, Pipe *pp) {
    if (pp->k.ncolor != 1 || pp->k.samples != VK_SAMPLE_COUNT_1_BIT ||
        pp->k.depth != VK_FORMAT_UNDEFINED || pp->k.stencil != VK_FORMAT_UNDEFINED ||
        ss.dt || ss.dw || ss.sten || nfeedback || ninplace || pp->k.a2c ||
        !hud_layer_replay_memory(pr->vi->uses_gmem | pr->fi->uses_gmem,
                                pr->vi->uses_gmem_store | pr->fi->uses_gmem_store)) return false;
    for (int i = 0; i < pr->fi->ntex; i++)
        if (pr->fi->tex[i].is_image || shader_texture_object(1, &pr->fi->tex[i]) == hud.target) return false;
    for (int i = 0; i < pr->vi->ntex; i++)
        if (pr->vi->tex[i].is_image || shader_texture_object(0, &pr->vi->tex[i]) == hud.target) return false;
    if (pp->k.blend_on & 1) {
        const uint8_t *b = pp->k.blend[0];
        if (!hud_layer_affine_blend(b[1], b[2], b[5])) return false;
    }
    return true;
}

static void hud_after_draw(Prog *pr, Pipe *pp, const VkDynVi *vi, const VkDescriptorImageInfo *textures,
                           bool indexed, uint32_t count, uint32_t inst, uint32_t first,
                           int32_t base_vertex, uint32_t base_inst) {
    if (!hud_capture_on()) return;
    uint64_t frame = renderer_present_count();
    if (hud.frame != frame) {
        hud.frame = frame;
        hud.policy = (HudLayerState){0};
        hud.target = hud.output = NULL;
        hud.prepared = false;
    }
    NvnTexture *target = st.rt.ncolor == 1 ? st.rt.color[0] : NULL;
    if (!target) {
        for (int i = 0; i < st.rt.ncolor; i++) hud_invalidate_target(st.rt.color[i]);
        return;
    }
    if (hud.policy.phase == HUD_LAYER_READY && target == hud.output) {
        hud_invalidate_target(target);
        return;
    }
    if (target != hud.target && g_cur_fs_hash != 0x0dcc1cadc2817e2full &&
        g_cur_fs_hash != 0x541c3f6c644a6d2aull) return;
    HudGpuDraw draw = {.state = ss, .vi = *vi, .streams = g_vk.dyn_vi ? vi->used_streams : pp->k.used_streams,
        .count = count, .inst = inst, .first = first, .base_inst = base_inst,
        .base_vertex = base_vertex, .indexed = indexed};

    // Verified in Odin 3 captures: this draw composites scene+bloom, immediately
    // followed by NPC labels and the stamina wheel in the SAME rendering pass.
    if (g_cur_fs_hash == 0x0dcc1cadc2817e2full && vk_texture_scale_group(target) == RS_OUT &&
        target->format == 0x3f && count <= 6 && !st.rt.depth && !(pp->k.blend_on & 1) &&
        st.viewport[0][0] == 0 && st.viewport[0][1] == 0 &&
        st.viewport[0][2] == target->width && st.viewport[0][3] == target->height) {
        TexBackend *b = target->backend;
        if (!b || b->layers != 1 || b->levels != 1 || b->samples != 1) return;
        vk_end_pass();
        hud.target = target;
        hud.prepared = false;
        hud.scene = post_image(HUD_SCENE, b->width, b->height, b->format);
        hud.black = post_image(HUD_BLACK, b->width, b->height, b->format);
        hud.white = post_image(HUD_WHITE, b->width, b->height, b->format);
        VkCommandBuffer cb = vk_cmd();
        vk_full_barrier(cb);
        VkImageCopy copy = {.srcSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1},
            .dstSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1}, .extent = {b->width, b->height, 1}};
        vkCmdCopyImage(cb, b->image, VK_IMAGE_LAYOUT_GENERAL, hud.scene->image, VK_IMAGE_LAYOUT_GENERAL, 1, &copy);
        VkImageSubresourceRange range = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
        VkClearColorValue black = {{0, 0, 0, 0}}, white = {{1, 1, 1, 1}};
        vkCmdClearColorImage(cb, hud.black->image, VK_IMAGE_LAYOUT_GENERAL, &black, 1, &range);
        vkCmdClearColorImage(cb, hud.white->image, VK_IMAGE_LAYOUT_GENERAL, &white, 1, &range);
        hud_layer_scene(&hud.policy, frame, (uint64_t)(uintptr_t)target);
        return;
    }

    // Keep the game's actual output conversion shader, vertex buffers and
    // uniforms. Only its one source image will be replaced for generated frames.
    if (g_cur_fs_hash == 0x541c3f6c644a6d2aull && hud.policy.phase == HUD_LAYER_COLLECTING) {
        static bool logged;
        if (!logged) {
            logged = true;
            LOG("[lsfg-hud] final copy: target NVN %#x view Vulkan %d, textures %d, source matches %d, blend %#x\n",
                target->format, pp->k.color[0], pr->fi->ntex,
                pr->fi->ntex == 1 && shader_texture_object(1, &pr->fi->tex[0]) == hud.target, pp->k.blend_on);
        }
    }
    if (g_cur_fs_hash == 0x541c3f6c644a6d2aull && hud.policy.phase == HUD_LAYER_COLLECTING &&
        target->format == 0x25 && (pp->k.color[0] == VK_FORMAT_R8G8B8A8_UNORM || pp->k.color[0] == VK_FORMAT_R8G8B8A8_SRGB) &&
        hud_layer_output_size(hud.target->width, hud.target->height, target->width, target->height) &&
        pr->fi->ntex == 1 && !st.rt.depth && pp->k.samples == VK_SAMPLE_COUNT_1_BIT &&
        shader_texture_object(1, &pr->fi->tex[0]) == hud.target &&
        pp->k.ncolor == 1 && !ss.dt && !ss.sten && !(pp->k.blend_on & 1)) {
        if (hud_layer_finish(&hud.policy, frame, (uint64_t)(uintptr_t)hud.target, vk_pending_seq())) {
            hud.final = draw;
            hud.output = target;
            hud.fragment_layout = pr->set_layout[1];
            hud.nbindings = pr->nbinds;
            memcpy(hud.bindings, pr->binds, (size_t)pr->nbinds * sizeof pr->binds[0]);
            hud.sampler = textures[0].sampler;
            hud.final_format = pp->k.color[0];
            // exec_list submits at the end of each NVN list, before present.
            // Generate now while the final copy's transient bindings are live.
            vk_end_pass();
            vk_fg_prepare(target->backend);
            hud.prepared = true;
        }
        return;
    }
    if (target != hud.target || hud.policy.phase != HUD_LAYER_COLLECTING) {
        if (target == hud.target) hud_invalidate_target(target);
        return;
    }
    bool supported = hud_simple_draw(pr, pp);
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
    // Reuse the already snapshotted Vulkan buffers/descriptors now: recording
    // them for later would outlive transient allocations from earlier submits.
    vk_end_pass();
    VkCommandBuffer cb = vk_cmd();
    hud_render_into(cb, hud.black, &draw, hud.black->format);
    hud_render_into(cb, hud.white, &draw, hud.white->format);
}

TexBackend *vk_hud_scene(TexBackend *presented) {
    if (!presented || !hud_capture_on()) return NULL;
    bool ready = hud_layer_ready(&hud.policy, renderer_present_count(), vk_pending_seq()) &&
                 hud.output && hud.output->backend == presented && hud.scene &&
                 hud.scene->width == presented->width && hud.scene->height == presented->height;
    if (!ready) hud.fallback_frames++;
    else hud.split_frames++;
    if (renderer_present_count() % 120 == 0)
        LOG("[lsfg-hud] frame %llu: split %llu fallback %llu, UI draws %u, phase %d\n",
            (unsigned long long)renderer_present_count(), (unsigned long long)hud.split_frames,
            (unsigned long long)hud.fallback_frames, hud.policy.draws, hud.policy.phase);
    if (!ready) return NULL;
    TexBackend *encoded = post_image(HUD_ENCODED, presented->width, presented->height, VK_FORMAT_R8G8B8A8_UNORM);
    VkImageView src[1] = {post_view(hud.scene)};
    const float pc[8] = {0};
    post_pass(vk_cmd(), "hud_encode.frag", src, 1, encoded, pc, false);
    return encoded;
}

bool vk_hud_present_ready(TexBackend *presented) {
    return hud_layer_present_ready(&hud.policy, renderer_present_count()) &&
           hud.output && hud.output->backend == presented;
}

bool vk_hud_compose(TexBackend *generated) {
    if (!hud_layer_ready(&hud.policy, renderer_present_count(), vk_pending_seq())) return false;
    TexBackend *linear = post_image(HUD_COMPOSITED, generated->width, generated->height, hud.scene->format);
    VkImageView src[3] = {post_view(generated), post_view(hud.black), post_view(hud.white)};
    const float pc[8] = {0};
    VkCommandBuffer cb = vk_cmd();
    post_pass(cb, "hud_compose.frag", src, 3, linear, pc, false);

    VkDescriptorSet fragment = vk_alloc_set(hud.fragment_layout);
    VkCopyDescriptorSet copies[MAX_BIND];
    uint32_t n = 0;
    bool input_found = false;
    for (int i = 0; i < hud.nbindings; i++) {
        const VkBindingInfo *b = &hud.bindings[i];
        if (b->set != 1) continue;
        copies[n++] = (VkCopyDescriptorSet){.sType = VK_STRUCTURE_TYPE_COPY_DESCRIPTOR_SET,
            .srcSet = hud.final.state.sets[1], .srcBinding = b->binding,
            .dstSet = fragment, .dstBinding = b->binding, .descriptorCount = 1};
        if (b->binding == 32 && b->type == VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER) input_found = true;
    }
    if (!input_found) return false;
    // Vulkan executes writes before copies in one update call: use two calls so
    // copying the old set cannot overwrite our replacement image descriptor.
    vkUpdateDescriptorSets(g_vk.dev, 0, NULL, n, copies);
    VkDescriptorImageInfo ii = {hud.sampler, post_view(linear), VK_IMAGE_LAYOUT_GENERAL};
    VkWriteDescriptorSet w = {.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, .dstSet = fragment,
        .dstBinding = 32, .descriptorCount = 1, .descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,
        .pImageInfo = &ii};
    vkUpdateDescriptorSets(g_vk.dev, 1, &w, 0, NULL);
    HudGpuDraw final = hud.final;
    final.state.sets[1] = fragment;
    hud_render_into(cb, generated, &final, hud.final_format);
    return true;
}
#else
static void hud_capture_reset(void) {}
static bool hud_capture_tracking(void) { return false; }
static void hud_invalidate_target(NvnTexture *t) { (void)t; }
static void hud_after_draw(Prog *p, Pipe *pp, const VkDynVi *v, const VkDescriptorImageInfo *t,
                           bool ix, uint32_t n, uint32_t inst, uint32_t first, int32_t base, uint32_t bi) {
    (void)p; (void)pp; (void)v; (void)t; (void)ix; (void)n; (void)inst; (void)first; (void)base; (void)bi;
}
TexBackend *vk_hud_scene(TexBackend *presented) { (void)presented; return NULL; }
bool vk_hud_compose(TexBackend *generated) { (void)generated; return false; }
bool vk_hud_present_ready(TexBackend *presented) { (void)presented; return false; }
#endif
