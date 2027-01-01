// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include "ArtCamera/Csiphy.h"

// The simulated device sees a sleep as a write to CLOCK, and the top block of
// the camera subsystem behind the PHY.
enum { TOP = 0x10000, CLOCK = 0x20000 };

static void sleep_us(void *context, uint32_t us) { write32(context, CLOCK, us); }
static uint32_t read_top(void *context, uint32_t offset) { return read32(context, TOP + offset); }
static void write_top(void *context, uint32_t offset, uint32_t value) { write32(context, TOP + offset, value); }

static void arguments(void)
{
    static const struct ArtCsiLink good = {2, false, 4, 0x3210}, trios = {3, true, 3, 0x210};
    static const struct ArtCsiLink bad[] = {
        {6, false, 4, 0x3210}, {255, false, 4, 0x3210}, {2, false, 0, 0}, {2, false, 5, 0x3210}, {2, false, 4, 0x3211},
        {2, false, 4, 0x4210}, {2, false, 3, 0x3210}, {2, false, 2, 0}, {3, true, 4, 0x3210}, {3, true, 3, 0x310},
        {3, true, 3, 0x211}, {3, true, 2, 0x210}, {3, true, 0, 0}};
    const struct ArtIo io = bridge(1);
    require(!art_csiphy_start(0, &good, 0, 0, sleep_us) && !art_csiphy_start(&io, 0, 0, 0, sleep_us));
    require(!art_csiphy_start(&io, &good, 0, 0, 0) && !art_csiphy_start(&io, &good, 0, 256, sleep_us));
    require(!art_csiphy_start(&io, &trios, 0, 0, sleep_us));
    require(!art_csiphy_start(&io, &trios, 13680001, 0, sleep_us));
    for (unsigned i = 0; i < sizeof(bad) / sizeof(*bad); ++i)
        require(!art_csiphy_start(&io, &bad[i], 1000000, 0, sleep_us));
    require(!art_csiphy_stop(0, sleep_us) && !art_csiphy_stop(&io, 0));
    require(!art_camera_path(0, 0, ART_CAMERA_PHY, true) && !art_camera_path(&io, 2, ART_CAMERA_PHY, true));
    require(!art_camera_path(&io, 0, 0, true) && !art_camera_path(&io, 0, 2, true));
    require(!art_camera_path(&io, 0, ART_CAMERA_PHY | 4, true));
    for (unsigned i = 0; i < 4; ++i) {
        const struct ArtIo half = incomplete(i);
        require(!art_csiphy_start(&half, &good, 0, 0, sleep_us) && !art_csiphy_stop(&half, sleep_us));
        require(!art_camera_path(&half, 0, ART_CAMERA_PHY, true));
    }
}

int main(void)
{
    arguments();
    char op;
    while (scanf(" %c", &op) == 1) {
        const struct ArtIo io = bridge(number());
        bool ok;
        if (op == 's') {
            struct ArtCsiLink link;
            link.source = (uint8_t)number();
            link.cphy = number();
            link.lanes = (uint8_t)number();
            link.order = (uint16_t)number();
            const uint32_t kbps = number();
            ok = art_csiphy_start(&io, &link, kbps, (uint16_t)number(), sleep_us);
        } else if (op == 'x') {
            ok = art_csiphy_stop(&io, sleep_us);
        } else if (op == 'm') {
            const struct ArtIo top = {io.context, read_top, write_top, io.pause, io.polls};
            const unsigned camera = number();
            const uint32_t parts = number();
            ok = art_camera_path(&top, camera, parts, number());
        } else {
            abort();
        }
        printf("= %x\n", ok);
        fflush(stdout);
    }
    return 0;
}
