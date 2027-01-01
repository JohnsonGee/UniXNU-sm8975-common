// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include <inttypes.h>
#include "bridge.h"
#include "ArtCore/Scm.h"

// One write with the eight registers, then one read for each of them.
static void monitor_call(void *context, uint64_t x[8])
{
    if (context != &cookie) abort();
    printf("w");
    for (unsigned i = 0; i < 8; ++i) printf(" %" PRIx64, x[i]);
    puts("");
    for (unsigned i = 0; i < 8; ++i) {
        printf("r %x\n", i);
        fflush(stdout);
        if (scanf("%" SCNx64, &x[i]) != 1) abort();
    }
}

static uint64_t wide(void)
{
    uint64_t v;
    if (scanf("%" SCNx64, &v) != 1) abort();
    return v;
}

static void arguments(void)
{
    const struct ArtMonitor monitor = {&cookie, monitor_call, pause_once};
    const struct ArtMonitor bad[] = {{&cookie, 0, pause_once}, {&cookie, monitor_call, 0}};
    struct ArtScm scm = {0};
    require(!art_scm_open(0, &monitor) && !art_scm_open(&scm, 0));
    for (unsigned i = 0; i < 2; ++i) {
        scm.open = scm.x[0] = scm.x[1] = true;
        require(!art_scm_open(&scm, &bad[i]) && !scm.open && !scm.x[0] && !scm.x[1]);
    }
    for (unsigned i = 0; i < 2; ++i) {
        struct ArtScm *s = i ? &scm : 0;
        require(!art_pas_supported(s, 1) && !art_pas_init_image(s, 1, 0x1000));
        require(!art_pas_mem_setup(s, 1, 0x1000, 1) && !art_pas_auth_and_reset(s, 1));
        require(!art_pas_shutdown(s, 1) && !art_scm_gpu_aperture(s, 1));
        if (s) s->x[0] = (uint64_t)-4;  // from a call before it closed
        require(art_scm_gpu_registers(s, 1) == ART_SCM_FAILED);
    }
}

int main(void)
{
    arguments();
    struct ArtScm scm = {0};
    char op;
    while (scanf(" %c", &op) == 1) {
        uint32_t ok;
        if (op == 'o') {
            const struct ArtMonitor monitor = {&cookie, monitor_call, pause_once};
            ok = art_scm_open(&scm, &monitor);
        } else {
            const uint32_t processor = number();
            const uint64_t first = op == 'i' || op == 'm' ? wide() : 0, second = op == 'm' ? wide() : 0;
            if (op == 's') ok = art_pas_supported(&scm, processor);
            else if (op == 'i') ok = art_pas_init_image(&scm, processor, first);
            else if (op == 'm') ok = art_pas_mem_setup(&scm, processor, first, second);
            else if (op == 'a') ok = art_pas_auth_and_reset(&scm, processor);
            else if (op == 'x') ok = art_pas_shutdown(&scm, processor);
            else if (op == 'g') ok = art_scm_gpu_registers(&scm, processor);
            else if (op == 'c') ok = art_scm_gpu_aperture(&scm, processor);
            else abort();
        }
        printf("= %x %" PRIx64 " %" PRIx64 "\n", ok, scm.x[0], scm.x[1]);
        fflush(stdout);
    }
    return 0;
}
