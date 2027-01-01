// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include "ArtPower/Bandwidth.h"

int main(void)
{
    struct ArtRsc rsc = {0};
    struct ArtBandwidth *b = calloc(1, sizeof(*b));
    uint8_t *db = 0;
    require(!art_bandwidth_open(0, &rsc, db, 0) && !art_bandwidth_open(b, 0, db, 0) &&
            !art_bandwidth_set(0, 0, 1, 1) && !art_bandwidth_set(b, 0, 1, 1) &&
            !art_bandwidth_release(0) && !art_bandwidth_release(b));
    char op;
    while (scanf(" %c", &op) == 1) {
        unsigned status = 0;
        if (op == 'o') {
            const struct ArtIo io = bridge(number());
            const size_t bytes = number();
            db = malloc(bytes);
            for (size_t i = 0; i < bytes; ++i) db[i] = (uint8_t)number();
            require(art_rsc_open(&rsc, &io) == ART_RSC_OK);
            status = art_bandwidth_open(b, &rsc, db, bytes);
            if (status) require(!art_bandwidth_open(b, &rsc, db, bytes));
            free(db);
        } else if (op == 's') {
            const unsigned path = number();
            const uint32_t average = number();
            status = art_bandwidth_set(b, path, average, number());
        } else if (op == 'e') {
            status = art_bandwidth_release(b);
        } else {
            abort();
        }
        printf("= %x\n", status);
        fflush(stdout);
    }
    free(b);
    return 0;
}
