// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Replays binary cases from stdin. Each database lives in an exact-size
// allocation so the address sanitizer catches any read past its end.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif
#include "ArtPower/Rpmh.h"

static void need(void *p, size_t n) { if (n && fread(p, 1, n, stdin) != n) abort(); }
static uint32_t word(void) { uint32_t v; need(&v, 4); return v; }

static void commands(unsigned n, const struct ArtCommand *c)
{
    // A refused request must leave the caller's buffer alone.
    for (unsigned i = n; i < ART_VRM_COMMANDS; ++i)
        if (c[i].address != 0xa5a5a5a5 || c[i].value != 0xa5a5a5a5) abort();
    printf("%u", n);
    for (unsigned i = 0; i < n; ++i) printf(" %x:%x", c[i].address, c[i].value);
    putchar('\n');
}

int main(void)
{
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
#endif
    int op;
    while ((op = getchar()) != EOF) {
        struct ArtCommand out[ART_VRM_COMMANDS];
        memset(out, 0xa5, sizeof(out));
        if (op == 'f') {
            const uint32_t bytes = word(), length = word();
            uint8_t *db = malloc(bytes ? bytes : 1);
            char *name = malloc(length + 1);
            need(db, bytes);
            need(name, length);
            name[length] = 0;
            struct ArtResource r, before;
            memset(&r, 0xa5, sizeof(r));
            memcpy(&before, &r, sizeof(r));
            const unsigned status = art_cmd_db_find(db, bytes, name, &r);
            if (status && memcmp(&before, &r, sizeof(r))) abort();
            printf("%u", status);
            if (!status) {
                printf(" %x %u %u", r.address, r.kind, r.level_count);
                for (unsigned i = 0; i < ART_ARC_LEVELS; ++i)
                    if (i < r.level_count) printf(" %u", r.levels[i]);
                    else if (r.levels[i]) abort();
                if (r.kind == ART_BCM) printf(" %u %u %u", r.unit, r.width, r.domain);
                else if (r.unit || r.width || r.domain) abort();
            }
            putchar('\n');
            free(db);
            free(name);
            continue;
        }
        struct ArtResource r = {0};
        r.address = word();
        r.kind = (uint8_t)word();
        r.level_count = (uint8_t)word();
        for (unsigned i = 0; i < ART_ARC_LEVELS; ++i) r.levels[i] = (uint16_t)word();
        if (op == 'v') {
            struct ArtRail rail;
            rail.min_uv = word();
            rail.max_uv = word();
            rail.regulator = (enum ArtRegulator)word();
            const uint32_t uv = word(), mode = word();
            commands(art_vrm_on(&r, &rail, uv, (enum ArtMode)mode, out), out);
        } else if (op == 'o') {
            commands(art_vrm_off(&r, out), out);
        } else if (op == 'c') {
            commands(art_buffer_on(&r, out), out);
        } else if (op == 'a') {
            const uint32_t low = word(), high = word(), level = word();
            commands(art_arc_vote(&r, low, high, level, out), out);
        } else if (op == 'b') {
            const uint32_t average = word(), peak = word();
            commands(art_bcm_vote(&r, average, peak, out), out);
        } else {
            abort();
        }
    }
    struct ArtResource r = {0};
    struct ArtRail rail = {0};
    struct ArtCommand out;
    const uint8_t db[1] = {0};
    if (art_cmd_db_find(0, 0, "a", &r) != ART_DB_ARGUMENT ||
        art_cmd_db_find(db, 1, 0, &r) != ART_DB_ARGUMENT ||
        art_cmd_db_find(db, 1, "a", 0) != ART_DB_ARGUMENT ||
        art_vrm_on(0, &rail, 1000, ART_MODE_NONE, &out) ||
        art_vrm_on(&r, 0, 1000, ART_MODE_NONE, &out) || art_vrm_on(&r, &rail, 1000, ART_MODE_NONE, 0) ||
        art_bcm_vote(0, 1, 1, &out) || art_bcm_vote(&r, 1, 1, 0) ||
        art_vrm_off(0, &out) || art_vrm_off(&r, 0) || art_buffer_on(0, &out) || art_buffer_on(&r, 0) ||
        art_arc_vote(0, 0, 0, 0, &out) || art_arc_vote(&r, 0, 0, 0, 0)) abort();
    return ferror(stdout) || fflush(stdout);
}
