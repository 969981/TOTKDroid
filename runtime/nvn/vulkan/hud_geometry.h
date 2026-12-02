#pragma once

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#define TOTK_HUD_SCENE_FS 0x0dcc1cadc2817e2full
#define TOTK_HUD_FINAL_FS 0x541c3f6c644a6d2aull
#define TOTK_HUD_SCENE_VS 0x03d6a23f65b194c3ull
#define TOTK_HUD_FINAL_VS 0xd101c594e94a8db9ull

// CPU-authored fullscreen meshes observed in the TOTK 1.4.3 guest heap.
enum { TOTK_HUD_FINAL_OFFSET = 0x1aa63100, TOTK_HUD_SCENE_OFFSET = 0x1aa63150,
       TOTK_HUD_FINAL_BYTES = 64, TOTK_HUD_SCENE_BYTES = 48 };

static inline unsigned totk_hud_mesh_gpu_writes(uint64_t lo, uint64_t hi) {
    if (hi <= lo) return 0;
    unsigned writes = 0;
    if (lo < TOTK_HUD_FINAL_OFFSET + TOTK_HUD_FINAL_BYTES && hi > TOTK_HUD_FINAL_OFFSET) writes |= 1;
    if (lo < TOTK_HUD_SCENE_OFFSET + TOTK_HUD_SCENE_BYTES && hi > TOTK_HUD_SCENE_OFFSET) writes |= 2;
    return writes;
}

static inline bool totk_hud_mesh_cpu_owned(uint64_t offset, uint64_t size, bool final_copy, unsigned gpu_writes) {
    return final_copy ? offset == TOTK_HUD_FINAL_OFFSET && size == TOTK_HUD_FINAL_BYTES && !(gpu_writes & 1)
                      : offset == TOTK_HUD_SCENE_OFFSET && size == TOTK_HUD_SCENE_BYTES && !(gpu_writes & 2);
}

static inline bool totk_hud_mesh_gpu_idle(bool coherent, uint64_t last_store, uint64_t completed) {
    // Global shader stores can reach beyond their declared storage buffers.
    return coherent && last_store <= completed;
}

static inline bool totk_hud_mesh_sync_needed(bool coherent, uint64_t last_store, uint64_t visible_store) {
    return coherent && last_store > visible_store;
}

static inline bool totk_hud_may_store_direct(bool uses_heap, bool mapped, bool reports_store) {
    return uses_heap && !mapped && !reports_store;
}

static inline bool totk_hud_mesh_sync_result(uint64_t *visible_store, uint64_t *failed_frame,
                                            uint64_t store, uint64_t frame, bool finished) {
    if (finished) *visible_store = store;
    else *failed_frame = frame;
    return finished;
}

typedef struct {
    uint64_t vertex_hash, stream_hash;
    uint32_t count, instances, first, base_instance;
    int32_t base_vertex;
    uint32_t attributes, streams, constant_buffers, attribute0, attribute1, stride0, divisor0;
    const uint16_t *indices;
    const void *transform;
    bool indexed_triangles, depth_minus_one, flip_y, front_ccw;
} TotkHudGeometry;

static inline bool totk_hud_mesh_matches(uint64_t stream_hash, const uint16_t *index, uint32_t count, bool final_copy) {
    // The observed TOTK 1.4.3 scene triangle and final quad use these index patterns.
    static const uint16_t indices[] = {0, 2, 1, 1, 2, 3};
    uint64_t expected = final_copy ? 0x542774091763f1c3ull : 0x557a3b98dc08bfb7ull;
    return index && stream_hash == expected && count == (final_copy ? 6 : 3) &&
           !memcmp(index, indices, count * sizeof indices[0]);
}

static inline bool totk_hud_geometry_matches(const TotkHudGeometry *g, bool final_copy) {
    if (!g->indexed_triangles || g->instances != 1 || g->first || g->base_vertex || g->base_instance ||
        g->streams != 1 || g->attribute0 != 0x29 || g->stride0 != 16 || g->divisor0 ||
        !g->depth_minus_one || g->flip_y || !g->front_ccw ||
        !totk_hud_mesh_matches(g->stream_hash, g->indices, g->count, final_copy)) return false;
    if (final_copy) {
        // The final vertex shader takes clip coordinates from CB3 rows 2–5.
        static const float transform[] = {2, 0, 0, 0, 0, 2, 0, 0, 0, 0, 0, -1, 0, 0, 0, 1};
        return g->vertex_hash == TOTK_HUD_FINAL_VS && g->attributes == 1 && g->constant_buffers == 8 &&
               g->transform && !memcmp(g->transform, transform, sizeof transform);
    }
    return g->vertex_hash == TOTK_HUD_SCENE_VS && g->attributes == 3 && g->constant_buffers == 0 &&
           g->attribute1 == 0x18011;
}
