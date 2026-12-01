// Capture is valid only for one original frame and its final copy's submission.
#pragma once
#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint64_t frame, target, seq;
    uint32_t draws;
    enum { HUD_LAYER_NONE, HUD_LAYER_COLLECTING, HUD_LAYER_READY, HUD_LAYER_INVALID } phase;
} HudLayerState;

static inline void hud_layer_scene(HudLayerState *s, uint64_t frame, uint64_t target) {
    *s = (HudLayerState){.frame = frame, .target = target, .phase = HUD_LAYER_COLLECTING};
}
static inline void hud_layer_invalidate(HudLayerState *s, uint64_t target) {
    if (s->target == target) s->phase = HUD_LAYER_INVALID;
}
static inline void hud_layer_draw(HudLayerState *s, uint64_t frame, uint64_t target, bool supported) {
    if (s->target != target || s->phase == HUD_LAYER_NONE) return;
    if (s->frame != frame || s->phase != HUD_LAYER_COLLECTING || !supported) s->phase = HUD_LAYER_INVALID;
    else s->draws++;
}
static inline bool hud_layer_finish(HudLayerState *s, uint64_t frame, uint64_t source, uint64_t seq) {
    if (s->phase != HUD_LAYER_COLLECTING || s->frame != frame || s->target != source || !s->draws) return false;
    s->seq = seq;
    s->phase = HUD_LAYER_READY;
    return true;
}
static inline bool hud_layer_ready(const HudLayerState *s, uint64_t frame, uint64_t seq) {
    return s->phase == HUD_LAYER_READY && s->frame == frame && s->seq == seq;
}
static inline bool hud_layer_present_ready(const HudLayerState *s, uint64_t frame) {
    return s->phase == HUD_LAYER_READY && s->frame == frame;
}
// NVN factors: ZERO, ONE, SRC_COLOR, SRC_ALPHA and DST_COLOR; ADD only.
// These give C_out = contribution + transmission * C_background.
static inline bool hud_layer_affine_blend(uint8_t src, uint8_t dst, uint8_t op) {
    return op == 1 && (src == 1 || src == 2 || src == 3 || src == 5 || src == 9) &&
           (dst == 1 || dst == 2 || dst == 3 || dst == 5 || dst == 6);
}
static inline bool hud_layer_replay_memory(unsigned reads, unsigned stores) {
    (void)reads;  // Read-only instance/glyph buffers are reused immediately.
    return !stores;
}
static inline bool hud_layer_output_size(uint32_t scene_w, uint32_t scene_h, uint32_t out_w, uint32_t out_h) {
    return scene_w && scene_h && scene_w == out_w && scene_h == out_h;
}
