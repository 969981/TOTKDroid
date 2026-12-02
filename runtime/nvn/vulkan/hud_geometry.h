#pragma once

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#define TOTK_HUD_SCENE_FS 0x0dcc1cadc2817e2full
#define TOTK_HUD_FINAL_FS 0x541c3f6c644a6d2aull

typedef struct {
    uint64_t vertex_hash, stream_hash;
    uint32_t count, instances, first, base_instance;
    int32_t base_vertex;
    uint32_t attributes, streams, constant_buffers, attribute0, attribute1, stride0;
    const uint16_t *indices;
    const void *transform;
    bool indexed_triangles;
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
        g->streams != 1 || g->attribute0 != 0x29 || g->stride0 != 16 ||
        !totk_hud_mesh_matches(g->stream_hash, g->indices, g->count, final_copy)) return false;
    if (final_copy) {
        // The final vertex shader takes clip coordinates from CB3 rows 2–5.
        static const float transform[] = {2, 0, 0, 0, 0, 2, 0, 0, 0, 0, 0, -1, 0, 0, 0, 1};
        return g->vertex_hash == 0xd101c594e94a8db9ull && g->attributes == 1 && g->constant_buffers == 8 &&
               g->transform && !memcmp(g->transform, transform, sizeof transform);
    }
    return g->vertex_hash == 0x03d6a23f65b194c3ull && g->attributes == 3 && g->constant_buffers == 0 &&
           g->attribute1 == 0x18011;
}
