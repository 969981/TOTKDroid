// Shaders built ahead inside a command list (#242; LARECOMP_SHADER_AHEAD=1, off by default). Included from exec.c.
// A draw that waits for its shader (draw_'s keep) holds the render thread for that one build, then for its pipeline,
// then the next such draw does the same: 65 shaders one after the other in the frame a world first shows, 2 s on the
// POCO F7 Ultra with cold caches, while the compile workers have nothing to do. The list is complete when it runs
// (async.c copies it, the lists it calls inlined), so the first wait of a list reads the rest of it: the programs of
// the later draws that would wait too are queued at once, and each one's pipeline follows it on the same worker
// (ahead_prog_done). Nothing is drawn or skipped differently: a guess that is wrong costs a build, the draw finds no
// pipeline under its key and makes its own, as before.
// Pipelines only with extended dynamic state and dynamic vertex input (Turnip): the key is short enough to know from
// the list. Elsewhere the programs only.
// Threads: the scan, ahead_take and ahead_adopt run on the render thread; ahead_prog_done on the thread that finished
// the program. ahead_lock: Prog.ahead, Prog.ahead_done and the list of pipelines not in pipe_cache yet.

typedef struct AheadKey {
    struct AheadKey *next;
    PipeKey k;  // (write_mask: the channel mask, until the program says which targets it writes - ahead_make)
} AheadKey;

static pthread_mutex_t ahead_lock = PTHREAD_MUTEX_INITIALIZER;
static Pipe *ahead_pipes;       // (made ahead, not in pipe_cache yet: Pipe.anext)
static bool ahead_scanned;      // (this list's rest has been read)
static uint64_t ahead_nprog, ahead_nkey, ahead_nhit, ahead_nmiss, ahead_ndraw, ahead_ns;  // (render thread)
static _Atomic uint64_t ahead_nmade;

static bool ahead_on(void) {
    static int on = -1;
    if (on < 0) {
        const char *e = getenv("LARECOMP_SHADER_AHEAD");
        on = e && atoi(e) != 0;
        if (on) LOG("[vk] shaders built ahead in a list whose draws wait for them\n");
    }
    return on && !sync_shaders();
}

// (ahead_lock held) the pipeline of template k, listed; NULL: there is one already
static Pipe *ahead_make(const PipeKey *tk) {
    PipeKey k = *tk;
    for (uint32_t i = 0; i < 8; i++)
        if (!((k.prog->fs_out_mask >> (i * 4)) & 0xF)) k.write_mask[i] = 0;
    uint64_t ph = hash_words(0xcbf29ce484222325ull, &k, sizeof k);
    if (!ph) ph = 1;
    for (Pipe *q = ahead_pipes; q; q = q->anext)
        if (q->hash == ph) return NULL;
    Pipe *pp = calloc(1, sizeof *pp);
    if (!pp) return NULL;
    pp->k = k;
    pp->hash = ph;
    pp->ahead = true;
    pp->waited = true;
    pp->anext = ahead_pipes;
    ahead_pipes = pp;
    atomic_fetch_add_explicit(&ahead_nmade, 1, memory_order_relaxed);
    return pp;
}

// The program is made (its state not told yet: no draw can look for its pipelines before they are listed): the
// pipelines asked for with it, chained by abuild.
static void *ahead_prog_done(Prog *p) {
    Pipe *head = NULL, **tail = &head;
    pthread_mutex_lock(&ahead_lock);
    p->ahead_done = true;
    AheadKey *a = p->ahead;
    p->ahead = NULL;
    while (a) {
        AheadKey *n = a->next;
        Pipe *pp = ahead_make(&a->k);
        if (pp) *tail = pp, tail = &pp->abuild;
        free(a);
        a = n;
    }
    pthread_mutex_unlock(&ahead_lock);
    return head;
}
// (after the program's state is told) the first on this thread, the others to the workers
static void ahead_build(void *first) {
    Pipe *pp = first;
    for (Pipe *q = pp->abuild, *n; q; q = n) {
        n = q->abuild;
        q->abuild = NULL;
        pthread_once(&workers_once, start_workers);
        if (!mw_job_push(&jobs_lock, &jobs_cond, &jobs_head, &jobs_tail, build_pipeline, q, true)) build_pipeline(q);
    }
    pp->abuild = NULL;
    build_done_wake();  // (a waiting draw may take one from the queue)
    // (on the render thread - a program it took over: queued too, first in line; the draw takes the one it needs, by its key)
    if (g_render_build && mw_job_push(&jobs_lock, &jobs_cond, &jobs_head, &jobs_tail, build_pipeline, pp, true)) return;
    build_pipeline(pp);
}

// The pipeline made ahead for this very key, out of the list (NULL: none)
static Pipe *ahead_take(uint64_t ph, const PipeKey *k) {
    Pipe *hit = NULL;
    pthread_mutex_lock(&ahead_lock);
    for (Pipe **q = &ahead_pipes; *q; q = &(*q)->anext)
        if ((*q)->hash == ph && !memcmp(&(*q)->k, k, sizeof *k)) {
            hit = *q;
            *q = hit->anext;
            hit->anext = NULL;
            break;
        }
    pthread_mutex_unlock(&ahead_lock);
    return hit;
}

// The list is done: what is left goes to pipe_cache, where later draws find it and pipe_evict / vk_exec_reset free it
static void ahead_adopt(void) {
    pthread_mutex_lock(&ahead_lock);
    Pipe *l = ahead_pipes;
    ahead_pipes = NULL;
    for (Pipe *n; l; l = n) {
        n = l->anext;
        l->anext = NULL;
        VkObjectEntry *e = vk_object_slot(&pipe_cache, l->hash);
        if (!e->object) {
            l->used_s = g_exec_s, l->seq = vk_pending_seq();
            e->object = l;
        } else if (atomic_load_explicit(&l->state, memory_order_acquire)) pipe_free(l);  // (another under that hash)
        else l->anext = ahead_pipes, ahead_pipes = l;                                   // (still building: next time)
    }
    pthread_mutex_unlock(&ahead_lock);
}

// (prog_evict, before it frees any) the programs of pipelines still outside pipe_cache stay
static void ahead_hold(void) {
    ahead_adopt();
    pthread_mutex_lock(&ahead_lock);
    for (Pipe *q = ahead_pipes; q; q = q->anext) q->k.prog->used_s = g_exec_s;
    pthread_mutex_unlock(&ahead_lock);
}

// st's targets as begin_pass will bind them, into k (nothing made, nothing marked); false: not known from here
static bool ahead_targets(PipeKey *k, uint8_t detached) {
    k->ncolor = (uint32_t)st.rt.ncolor;
    k->samples = 1;
    for (int i = 0; i < st.rt.ncolor; i++) {
        NvnTexture *t = st.rt.color[i];
        if (!t) continue;
        TexBackend *b = t->backend;
        VkFormat own = vk_format(t->format), f = b ? b->format : own;
        if (!f || (b && tex_blocks(b)) || (f >= VK_FORMAT_BC1_RGB_UNORM_BLOCK && f <= VK_FORMAT_BC7_SRGB_BLOCK) || (!b && t->target == 5)) return false;
        if (st.rt.has_cview[i] && (st.rt.cview[i].setmask & 4)) {
            if (own != f) return false;
            f = vk_view_format(t, vk_format(st.rt.cview[i].format));
        }
        k->color[i] = f;
        k->samples = b ? b->samples : 1;
    }
    for (int i = 1; i < st.rt.ncolor; i++)  // (one image in two slots: begin_pass keeps the one that is written)
        for (int j = 0; j < i && k->color[i]; j++) {
            if (st.rt.color[j] != st.rt.color[i] || !k->color[j] || st.rt.has_cview[i] != st.rt.has_cview[j] ||
                (st.rt.has_cview[i] && memcmp(&st.rt.cview[i], &st.rt.cview[j], sizeof st.rt.cview[i]))) continue;
            bool wi = (st.channel_mask >> (i * 4)) & 0xF, wj = (st.channel_mask >> (j * 4)) & 0xF;
            k->color[wj || !wi ? i : j] = VK_FORMAT_UNDEFINED;
        }
    for (int i = 0; i < st.rt.ncolor; i++)
        if (detached >> i & 1) k->color[i] = VK_FORMAT_UNDEFINED;
    if (st.rt.depth && renderer_format_is_depth(st.rt.depth->format)) {
        TexBackend *b = st.rt.depth->backend;
        if (!b) return false;
        if (b->aspect & VK_IMAGE_ASPECT_DEPTH_BIT) k->depth = b->format;
        if (b->aspect & VK_IMAGE_ASPECT_STENCIL_BIT) k->stencil = b->format;
        if (!k->ncolor) k->samples = b->samples;
    }
    return true;
}

// Whether draw_ will wait for a draw in st (its keep, without rt_one_off's bookkeeping: a target it holds for has no
// depth, and those wait anyway)
static bool ahead_keeps(void) {
    if (!st.rt.ncolor) return false;
    if (!st.rt.depth || (!st.ds[0] && !st.ds[3])) if (wait_no_depth()) return true;
    for (int i = 0; i < st.rt.ncolor; i++)
        if (rt_is_persistent(st.rt.color[i])) return true;
        else if (st.rt.depth && st.rt.color[i] && st.rt.color[i]->backend) {  // (rt_small_offscreen, which may make the image)
            const NvnTexture *t = st.rt.color[i];
            if (t->width <= 512 && t->height <= 512 && ((const TexBackend *)t->backend)->rs_group == RS_NONE) return true;
        }
    return false;
}

typedef struct { NvnProgram *np; ShaderKey vkey, fkey; PipeKey k; bool pipe; } AheadDraw;
enum { AHEAD_MAX = 512 };

// The rest of the list being run, from its current record (self) or the one after: what its waiting draws need, queued.
// st is changed on the way and put back.
static void ahead_scan(bool self) {
    if (ahead_scanned || !g_cur_rec) return;
    ahead_scanned = true;
    pthread_once(&workers_once, start_workers);
    if (!g_gate_off) {  // (short of memory or mappings: no more builds at once than before - g_urgent opens the gate for these too)
        gate_refresh();
        if (atomic_load(&g_gate_slots) < g_gate_workers) return;
    }
    uint64_t t0 = plat_now_ns();
    static AheadDraw *d;
    if (!d && !(d = malloc(AHEAD_MAX * sizeof *d))) return;
    int nd = 0;
    static __typeof__(st) save;
    save = st;
    const uint64_t save_fs = g_cur_fs_hash;
    // (not where a waited-on build must stay off the shared workers: a compiler that hangs, inline_builds_ok)
    const bool save_clear = det_clear_next, pipes = g_vk.eds && g_vk.dyn_vi && inline_builds_ok();
    bool fresh = !in_pass || st.rt_dirty, known = pipes && !fresh;  // (fresh: a pass begins at the next draw or clear)
    uint8_t detached = 0;
    PipeKey pass;
    memset(&pass, 0, sizeof pass);
    if (known) {
        memcpy(pass.color, pass_color, sizeof pass.color);
        for (int i = (int)pass_ncolor; i < 8; i++) pass.color[i] = VK_FORMAT_UNDEFINED;
        pass.depth = pass_depth, pass.stencil = pass_stencil, pass.ncolor = pass_ncolor, pass.samples = pass_samples;
    }
    uint64_t p = (uint64_t)(uintptr_t)g_cur_rec, last_fs = 0;
    bool end = false, first = true;
    for (int guard = 0; guard < 1000000 && !end && nd < AHEAD_MAX; guard++) {
        CmdRec *r = (CmdRec *)(uintptr_t)p;
        const void *x = r->extra;
        const bool skip = first && !self;
        first = false;
        switch (skip ? CMD_COUNT : (int)r->op) {
        case CMD_END: case CMD_CALL: end = true; break;  // (async.c's copy has no calls)
        case CMD_JUMP: p = r->x[0]; continue;
        case CMD_BIND_PROGRAM: st.program = (NvnProgram *)(uintptr_t)r->x[0]; break;
        case CMD_BIND_BLEND: { const uint8_t *b = x; memcpy(st.blend[b[0] & 7], b, 8); break; }
        case CMD_BIND_CHANNEL_MASK: memcpy(&st.channel_mask, x, 4); break;
        case CMD_BIND_COLOR: memcpy(st.color_state, x, 4); break;
        case CMD_BIND_DEPTH_STENCIL: memcpy(st.ds, x, 8); break;
        case CMD_BIND_MULTISAMPLE: memcpy(st.ms, x, 0x18); break;
        case CMD_BIND_POLYGON: memcpy(st.poly, x, 4); break;
        case CMD_BIND_VERTEX_ATTRIB: st.nattrib = (int)r->x[0] > 16 ? 16 : (int)r->x[0]; memcpy(st.attrib, x, (size_t)st.nattrib * 4); break;
        case CMD_SET_STENCIL:
            for (int f = 0; f < 2; f++) if (((int)r->x[0] >> f & 1) && r->x[6] == 1) st.stencil_mask[f] = (uint32_t)r->x[1];
            break;
        case CMD_SET_PRIMITIVE_RESTART: st.prim_restart = r->x[0] != 0; break;
        case CMD_SET_DEPTH_CLAMP: st.depth_clamp = r->x[0] != 0; break;
        case CMD_SET_RENDER_TARGETS: {
            const struct { uint64_t tex[8]; NvnTextureView views[8]; uint8_t has_view[8]; uint64_t depth;
                           NvnTextureView dview; uint8_t has_dview; } *rt = x;
            RtState prev = st.rt;
            memset(&st.rt, 0, sizeof st.rt);
            st.rt.ncolor = (int)r->x[0] > 8 ? 8 : (int)r->x[0];
            for (int i = 0; i < st.rt.ncolor; i++) {
                st.rt.color[i] = (NvnTexture *)(uintptr_t)rt->tex[i];
                st.rt.cview[i] = rt->views[i];
                st.rt.has_cview[i] = rt->has_view[i];
            }
            st.rt.depth = (NvnTexture *)(uintptr_t)rt->depth;
            st.rt.dview = rt->dview;
            st.rt.has_dview = rt->has_dview;
            if (memcmp(&prev, &st.rt, sizeof prev)) fresh = true;
            break;
        }
        // (what ends the pass)
        case CMD_DISPATCH: case CMD_CLEAR_TEXTURE: case CMD_COPY_TEXTURE_TO_TEXTURE: case CMD_DOWNSAMPLE:
        case CMD_COPY_BUFFER_TO_TEXTURE: case CMD_COPY_TEXTURE_TO_BUFFER: fresh = true; break;
        case CMD_CLEAR_COLOR: case CMD_CLEAR_DEPTH_STENCIL: case CMD_DRAW_ARRAYS: case CMD_DRAW_ELEMENTS: {
            const bool draws = r->op == CMD_DRAW_ARRAYS || r->op == CMD_DRAW_ELEMENTS;
            if (draws && (!st.program || !(st.program->stage_mask & 1) || !(st.program->stage_mask & 2))) break;
            if (draws) last_fs = st.program->stages[1].code_addr;
            if (fresh) {
                detached = 0;
                if (det_on() && r->op != CMD_CLEAR_COLOR) {  // (as begin_pass: by the targets and the last fragment shader)
                    if (last_fs) g_cur_fs_hash = hmix(1469598103934665603ull, (const void *)(uintptr_t)(last_fs + 0x30), 0x200);
                    uint8_t present = 0;
                    for (int i = 0; i < st.rt.ncolor; i++) if (st.rt.color[i]) present |= (uint8_t)(1u << i);
                    det_clear_next = false;
                    detached = det_predict(det_key(), present, st.rt.depth != NULL);
                }
                memset(&pass, 0, sizeof pass);
                known = pipes && ahead_targets(&pass, detached);
                fresh = false;
            }
            if (!draws || !ahead_keeps()) break;
            VkPrimitiveTopology topo;
            uint8_t cls;
            const uint32_t mode = (uint32_t)r->x[0];
            const bool native = topology(mode, &topo, &cls);
            if (!native && mode != 6 && mode != 7 && mode != 9) break;
            ahead_ndraw++;
            AheadDraw *a = &d[nd];
            memset(a, 0, sizeof *a);
            a->np = st.program;
            draw_keys(&a->vkey, &a->fkey);
            a->pipe = known;
            if (known) {
                PipeKey *k = &a->k;
                *k = pass;
                for (uint32_t i = 0; i < k->ncolor; i++) {
                    if (!st.rt.color[i] || k->color[i] == VK_FORMAT_UNDEFINED) continue;
                    k->write_mask[i] = (st.channel_mask >> (i * 4)) & 0xF;
                    if (((st.color_state[0] >> i) & 1) && !rt_kind(rt_format((int)i))) {
                        k->blend_on |= (uint8_t)(1u << i);
                        memcpy(k->blend[i], st.blend[i], 8);
                    }
                }
                k->a2c = st.ms[0xC] != 0;
                k->topo_class = cls;
                k->poly_fill = st.poly[2] != 1;
                k->depth_clamp = st.depth_clamp;
                k->prim_restart = !g_vk.eds2 && st.prim_restart && native && (mode == 3 || mode == 5);
            }
            bool dup = false;
            for (int i = nd - 1; i >= 0 && !dup; i--) dup = d[i].np == a->np && !memcmp(&d[i], a, sizeof *a);
            nd += !dup;
            break;
        }
        default: break;
        }
        p += r->size;
    }
    st = save;
    g_cur_fs_hash = save_fs;
    det_clear_next = save_clear;
    // (last first: each goes to the head of its queue, so they are built in the order they are drawn in)
    for (int i = nd - 1; i >= 0; i--) {
        size_t had = prog_cache.count;
        Prog *pr = get_program(d[i].np, &d[i].vkey, &d[i].fkey, true);
        if (!pr) continue;
        ahead_nprog += prog_cache.count - had;
        if (!d[i].pipe || atomic_load_explicit(&pr->state, memory_order_acquire) == 2) continue;
        if (stuck_shader(pr->code[1])) continue;  // (its builds ran past the ceiling: not on the workers)
        ahead_nkey++;
        d[i].k.prog = pr;
        Pipe *pp = NULL;
        pthread_mutex_lock(&ahead_lock);
        if (!pr->ahead_done) {  // (still building: its pipeline follows it)
            AheadKey *a = pr->ahead;
            while (a && memcmp(&a->k, &d[i].k, sizeof a->k)) a = a->next;
            if (!a && (a = malloc(sizeof *a))) a->k = d[i].k, a->next = pr->ahead, pr->ahead = a;
        } else {
            PipeKey k = d[i].k;
            for (uint32_t c = 0; c < 8; c++) if (!((pr->fs_out_mask >> (c * 4)) & 0xF)) k.write_mask[c] = 0;
            uint64_t ph = hash_words(0xcbf29ce484222325ull, &k, sizeof k);
            if (!pw_cache_find(&pipe_cache, ph ? ph : 1)) pp = ahead_make(&k);
        }
        pthread_mutex_unlock(&ahead_lock);
        if (pp) run_job_ex(build_pipeline, pp, true);
    }
    ahead_ns += plat_now_ns() - t0;
}

static void ahead_list_end(void) {
    ahead_adopt();
    if (!ahead_scanned) return;
    ahead_scanned = false;
    static int nlog;
    if (nlog++ < 200)
        LOG("[ahead] frame %llu: so far %llu waiting draws read, %llu programs and %llu pipelines started, %llu of them drawn, %llu draws made their own; %.1f ms reading\n",
            (unsigned long long)renderer_present_count(), (unsigned long long)ahead_ndraw, (unsigned long long)ahead_nprog,
            (unsigned long long)atomic_load(&ahead_nmade), (unsigned long long)ahead_nhit, (unsigned long long)ahead_nmiss, ahead_ns / 1e6);
}
