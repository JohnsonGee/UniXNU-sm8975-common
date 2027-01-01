// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include "ArtPower/Rsc.h"

static void arguments(void)
{
    struct ArtRsc rsc = {0};
    const struct ArtCommand command = {0x40a00, 1};
    const struct ArtIo io = bridge(1);
    for (unsigned i = 0; i < 4; ++i) {
        const struct ArtIo bad = incomplete(i);
        require(art_rsc_open(&rsc, &bad) == ART_RSC_ARGUMENT);
    }
    require(art_rsc_open(0, &io) == ART_RSC_ARGUMENT && art_rsc_open(&rsc, 0) == ART_RSC_ARGUMENT);
    require(art_rsc_vote(0, &command, 1) == ART_RSC_ARGUMENT);
    require(art_rsc_vote(&rsc, &command, 1) == ART_RSC_ARGUMENT);
}

int main(void)
{
    arguments();
    struct ArtRsc rsc = {0};
    char op;
    while (scanf(" %c", &op) == 1) {
        unsigned status = 0;
        if (op == 'o') {
            const struct ArtIo io = bridge(number());
            status = art_rsc_open(&rsc, &io);
        } else if (op == 'v') {
            const unsigned count = number(), given = number();
            struct ArtCommand *commands = malloc((given + 1) * sizeof(*commands));
            for (unsigned i = 0; i < given; ++i) {
                commands[i].address = number();
                commands[i].value = number();
            }
            status = art_rsc_vote(&rsc, given ? commands : 0, count);
            free(commands);
        } else {
            abort();
        }
        printf("= %x\n", status);
        fflush(stdout);
    }
    return 0;
}
