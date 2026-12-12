// Co-op for Tears of the Kingdom 1.4.3 (in progress). The plan is docs/ESTUDO-COOP-TOTK-2026-12-12.md; it follows
// BOTWRecompAndroid's co-op (its runtime/coop.c, a port of SavageWind-Coop's game side: github.com/Jaumjvrs/
// SavageWind-Coop, MIT, Copyright (c) 2026 Revivedx and the Savage Wind Recomp contributors). The decisions are BOTW's:
// up to 4 phones, all in sync; the world is the host's (Genshin-style); no split screen; LAN / hotspot first, the
// internet through invite codes with no server of ours.
//
// Unlike BOTW, TOTK has no co-op mod to port: every game address here is our own finding (no decompilation, no RTTI
// for the game's classes in main: only strings). Until a phase's addresses are found the phase does nothing.
//
// rt_coop_frame runs once per game frame on the game's main thread (native.c: the frame controller's step-ratio fix,
// 0x70002daa54), because guest functions must run on a guest thread.
//
// P0 (this file now): the per-frame hook, checked by a probe; the network (runtime/coop_net.c, BOTW's main, with TOTK's
//     own magics, invite prefix "TOTK-" and ports 47100 / 47101); remote players logged. Still to find in 1.4.3: the
//     player actor and its position / facing, the actor creation call, the current area.
//   TOTK_COOP_PORT=<port> hosts, TOTK_COOP_PEER=<ip>[:<port>] joins (TOTK_COOP_CODE, TOTK_COOP_NAME: coop_net.c);
//   LARECOMP_COOP_PROBE=1 logs the hook's rate and thread and the players heard of, once a second.
#include <math.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#if defined(__linux__) || defined(__ANDROID__)
#include <sys/syscall.h>
#endif

#include "coop_net.h"
#include "cpu.h"
#include "platform.h"
#include "rt.h"

static int env_on(const char *name) {
    const char *v = getenv(name);
    return v && *v && strcmp(v, "0") != 0;
}

// Co-op asked for in this run (latched at the first call: the network starts once per boot, as BOTW's).
bool rt_coop_wanted(void) {
    static int wanted = -1;
    if (wanted < 0) wanted = getenv("TOTK_COOP_PORT") || getenv("TOTK_COOP_PEER") || env_on("LARECOMP_COOP");
    return wanted;
}

static long thread_id(void) {
#if defined(__linux__) || defined(__ANDROID__)
    return (long)syscall(SYS_gettid);
#else
    return 0;
#endif
}

// The network, once: from the environment (the multiplayer menu comes in P1).
static void net_start_once(void) {
    static bool tried;
    if (tried) return;
    tried = true;
    CoopNetConfig cfg;
    if (!coop_net_env_config(&cfg)) {
        LOG("[coop] no TOTK_COOP_PORT / TOTK_COOP_PEER: the network stays off\n");
        return;
    }
    if (coop_net_start(&cfg))
        LOG("[coop] network on: %s, port %d\n", cfg.mode == COOP_MODE_HOST ? "host" : "join", cfg.port);
    else
        LOG("[coop] network not started: %s\n", coop_net_error());
}

// Once per game frame, on the game's main thread (native.c).
void rt_coop_frame(Cpu *c) {
    (void)c;
    if (g_game_version != GAME_V_143 || !rt_coop_wanted()) return;
    static int probe = -1;
    if (probe < 0) probe = env_on("LARECOMP_COOP_PROBE");
    static uint64_t frames, window_start, window_frames;
    uint64_t now = plat_now_ns();
    frames++;
    if (frames == 1) LOG("[coop] first game frame on thread %ld (TOTK 1.4.3, P0)\n", thread_id());
    net_start_once();

    // Our state (20 times a second by the network thread): nothing to send yet. P0 still has to find the player's
    // position, facing and area in 1.4.3; until then the others only learn that we are here (names, ping).
    CoopState me;
    memset(&me, 0, sizeof me);
    coop_net_set_local(&me);

    if (!window_start) window_start = now;
    window_frames++;
    if (probe && now - window_start >= 1000000000ull) {
        double s = (double)(now - window_start) / 1e9;
        uint32_t players = coop_net_players(3.0);
        uint32_t sent = 0, received = 0;
        bool peer = false;
        coop_net_stats(&sent, &received, &peer);
        LOG("[coop] probe: %.1f frames/s on thread %ld, frame %llu; me %d, players heard 0x%x, sent %u received %u\n",
            window_frames / s, thread_id(), (unsigned long long)frames, coop_net_my_id(), players, sent, received);
        window_start = now, window_frames = 0;
    }
}
