// Run on Linux with clang -D_GNU_SOURCE -D__ANDROID__ -std=gnu11 -O2 -ffunction-sections -fdata-sections \
//   tools/test_async_model_snapshot.c -Wl,--gc-sections -pthread -o /tmp/test_model && /tmp/test_model
#include <assert.h>
#include "../runtime/nvn/nvn_pool_table.h"
#include "../runtime/nvn/vulkan/async.c"

static _Alignas(4096) unsigned char heap[262144];
uint64_t g_guest_lo;
int vk_ab(const char *what) { (void)what; return -1; }
int g_game_version = 143;
static NvnPoolTable pools = NVN_POOL_TABLE_INIT;
static int pool, nested_pool;
uint64_t kernel_heap_size(void) { return sizeof heap; }
uint32_t nvn_pool_table_generation(void) { return atomic_load(&pools.gen); }
uint32_t nvn_pool_flags_at_gen(uint64_t addr, uint64_t size, uint32_t *gen) {
    return nvn_pool_table_flags_at(&pools, addr, size, gen);
}
void rt_fatal_message(const char *fmt, ...) { (void)fmt; abort(); }

int main(void) {
    g_guest_lo = (uintptr_t)heap - (HEAP_BASE - GUEST_LO);
    nvn_pool_table_upsert(&pools, &pool, HEAP_BASE, sizeof heap, NVN_POOL_FLAG_CPU_CACHED);
    _Alignas(8) uint8_t list[3 * sizeof(CmdRec) + 32] = {0};
    CmdRec *bind = (CmdRec *)list;
    bind->op = CMD_BIND_UNIFORM_BUFFERS;
    bind->size = sizeof *bind + 32;
    bind->x[1] = NVN_MODEL_SLOT - 1;
    bind->x[2] = 2;
    uint64_t range[] = {HEAP_BASE + 256, NVN_MODEL_BLOCK_BYTES};
    memcpy(bind->extra + 16, range, sizeof range);
    CmdRec *draw = (CmdRec *)(list + bind->size);
    draw->op = CMD_DRAW_ELEMENTS;
    draw->size = sizeof *draw;
    CmdRec *end = (CmdRec *)((uint8_t *)draw + draw->size);
    end->op = CMD_END;
    end->size = sizeof *end;

    memset(heap + 256, 17, NVN_MODEL_BLOCK_BYTES);
    Snap fences = {0};
    if (!getenv("LARECOMP_MODEL_SNAPSHOT") || !atoi(getenv("LARECOMP_MODEL_SNAPSHOT"))) {
        uint8_t *original = snap_list((uintptr_t)list, &fences);
        assert(!memcmp(original, list, sizeof list));
        snap_buf_put(original);
        puts("async model snapshot opt-out passed");
        return 0;
    }
    uint8_t *first = snap_list((uintptr_t)list, &fences);
    memset(heap + 256, 93, NVN_MODEL_BLOCK_BYTES);
    uint8_t *second = snap_list((uintptr_t)list, &fences);
    for (size_t i = 0; i < NVN_MODEL_BLOCK_BYTES; i++) {
        assert(first[bind->size + i] == 17);
        assert(second[bind->size + i] == 93);
    }
    const CmdRec *copied = (const CmdRec *)first;
    assert(copied->size == bind->size + NVN_MODEL_BLOCK_BYTES);
    assert(!memcmp(copied->extra, bind->extra, 32));
    assert(!memcmp(first + copied->size, draw, sizeof *draw));
    assert(((const CmdRec *)(first + copied->size + sizeof *draw))->op == CMD_END);
    snap_buf_put(first);
    snap_buf_put(second);

    bind->x[0] = 1;
    assert(!model_block_at_submit(bind));
    bind->x[0] = 0;
    bind->x[2] = 1;
    assert(!model_block_at_submit(bind));
    bind->x[2] = 2;
    bind->size -= 16;
    assert(!model_block_at_submit(bind));
    bind->size += 16;
    nvn_pool_table_upsert(&pools, &pool, HEAP_BASE, sizeof heap, NVN_POOL_FLAG_CPU_NO_ACCESS);
    assert(!model_block_at_submit(bind));
    nvn_pool_table_upsert(&pools, &pool, HEAP_BASE, sizeof heap, NVN_POOL_FLAG_CPU_UNCACHED);
    assert(model_block_at_submit(bind) == heap + 256);
    range[0] = HEAP_BASE + 4096;
    memcpy(bind->extra + 16, range, sizeof range);
    assert(model_block_at_submit(bind) == heap + 4096);
    // A conflicting pool on one page must not affect its neighbour.
    nvn_pool_table_upsert(&pools, &nested_pool, HEAP_BASE + 4096, 4096, NVN_POOL_FLAG_CPU_NO_ACCESS);
    assert(!model_block_at_submit(bind));
    range[0] = HEAP_BASE + 8192;
    memcpy(bind->extra + 16, range, sizeof range);
    assert(model_block_at_submit(bind) == heap + 8192);
    nvn_pool_table_remove(&pools, &nested_pool);
    range[0] = HEAP_BASE + 4096;
    memcpy(bind->extra + 16, range, sizeof range);
    assert(model_block_at_submit(bind) == heap + 4096);
    nvn_pool_table_upsert(&pools, &pool, HEAP_BASE, sizeof heap,
                          NVN_POOL_FLAG_PHYSICAL | NVN_POOL_FLAG_CPU_NO_ACCESS);
    nvn_pool_table_upsert(&pools, &nested_pool, HEAP_BASE + 4096, 4096,
                          NVN_POOL_FLAG_VIRTUAL | NVN_POOL_FLAG_CPU_CACHED);
    assert(model_block_at_submit(bind) == heap + 4096);
    range[0] = HEAP_BASE + 8192;
    memcpy(bind->extra + 16, range, sizeof range);
    assert(!model_block_at_submit(bind));
    nvn_pool_table_remove(&pools, &nested_pool);
    nvn_pool_table_upsert(&pools, &pool, HEAP_BASE, sizeof heap, NVN_POOL_FLAG_CPU_CACHED);
    range[0] = HEAP_BASE + sizeof heap;
    memcpy(bind->extra + 16, range, sizeof range);
    assert(!model_block_at_submit(bind));

    // A one-slot bind recorded in a called list must survive reuse of the source list and heap.
    bind->x[1] = NVN_MODEL_SLOT;
    bind->x[2] = 1;
    bind->size = sizeof *bind + sizeof range;
    range[0] = HEAP_BASE + 512;
    memcpy(bind->extra, range, sizeof range);
    end = (CmdRec *)(list + bind->size);
    memset(end, 0, sizeof *end);
    end->size = sizeof *end;
    _Alignas(8) uint8_t caller[2 * sizeof(CmdRec) + sizeof(uint64_t)] = {0};
    CmdRec *call = (CmdRec *)caller;
    call->op = CMD_CALL;
    call->size = sizeof *call + sizeof(uint64_t);
    call->x[0] = 1;
    uint64_t target = (uintptr_t)list;
    memcpy(call->extra, &target, sizeof target);
    memset(heap + 512, 73, NVN_MODEL_BLOCK_BYTES);
    uint8_t *nested = snap_list((uintptr_t)caller, &fences);
    size_t prefix = bind->size;
    memset(list, 0, sizeof list);
    memset(heap, 0, sizeof heap);
    assert(((CmdRec *)nested)->size == prefix + NVN_MODEL_BLOCK_BYTES);
    for (size_t i = 0; i < NVN_MODEL_BLOCK_BYTES; i++) assert(nested[prefix + i] == 73);
    assert(((CmdRec *)(nested + prefix + NVN_MODEL_BLOCK_BYTES))->op == CMD_END);
    snap_buf_put(nested);
    puts("async model snapshot tests passed");
}
