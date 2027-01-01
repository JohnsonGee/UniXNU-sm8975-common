// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include "ArtPower/Clock.h"

// Addresses of the controllers. The simulated device sees absolute addresses.
static uint32_t bases[ART_BLOCKS] = {0x100000, 0x3b13040, 0x3d90000, 0x20f0000, 0x1760000};

static uint32_t read_block(void *context, uint32_t offset)
{
    return read32(&cookie, *(uint32_t *)context + offset);
}

static void write_block(void *context, uint32_t offset, uint32_t value)
{
    write32(&cookie, *(uint32_t *)context + offset, value);
}

static void pause_block(void *context)
{
    require((uint32_t *)context >= bases && (uint32_t *)context < bases + ART_BLOCKS);
    pause_once(&cookie);
}

static void arguments(void)
{
    static struct ArtClocks clocks;
    struct ArtIo io[ART_BLOCKS] = {{0}};
    require(!art_clocks_open(0, io) && !art_clocks_open(&clocks, 0) && !art_clocks_open(&clocks, io));
    for (unsigned i = 0; i < 4; ++i) {
        io[ART_GCC] = incomplete(i);
        require(!art_clocks_open(&clocks, io));
    }
    require(!art_clocks_start(0, ART_GCC) && !art_clocks_start(&clocks, ART_GCC));
    io[ART_GCC] = bridge(1);
    require(art_clocks_open(&clocks, io) && !art_clocks_open(&clocks, io));
    require(!art_clocks_start(&clocks, ART_BLOCKS) && !art_clocks_start(&clocks, ART_TCSR));
    for (unsigned ready = 0; ready < 2; ++ready) {
        struct ArtClocks *c = ready ? &clocks : 0;
        if (ready) require(art_clocks_start(c, ART_GCC));
        require(!art_domain_on(c, ART_DOMAINS) && !art_domain_off(c, ART_DOMAINS));
        require(!art_domain_on(c, ART_GPU_CX_DOMAIN) && !art_domain_off(c, ART_UFS_DOMAIN));
        require(!art_clock_on(c, ART_CLOCKS) && !art_clock_off(c, ART_CLOCKS));
        require(!art_clock_on(c, ART_UFS_REF) && !art_clock_off(c, ART_UFS_AHB));
        require(!art_clock_rate(c, ART_CLOCKS, 19200000, 448) && !art_clock_rate(c, ART_UFS_AHB, 0, 448));
        require(!art_clock_rate(c, ART_UFS_AXI, 0, 448) && !art_clock_rate(c, ART_UFS_AXI, 1, 448));
        require(!art_clock_from_phy(c, ART_CLOCKS, true) && !art_clock_from_phy(c, ART_UFS_AXI, true));
        require(!art_reset(c, ART_RESETS, true) && !art_reset(c, ART_VIDEO_CTL_FREERUN_RESET, true));
    }
    require(!art_clock_on(&clocks, ART_UFS_AXI));  // no rate yet
}

int main(void)
{
    arguments();
    static struct ArtClocks clocks;
    char op;
    while (scanf(" %c", &op) == 1) {
        const uint32_t first = number();
        bool ok;
        if (op == 'o') {
            struct ArtIo io[ART_BLOCKS];
            const uint32_t mapped = number();
            for (unsigned i = 0; i < ART_BLOCKS; ++i)
                io[i] = mapped >> i & 1 ? (struct ArtIo){&bases[i], read_block, write_block, pause_block, first}
                                        : (struct ArtIo){0};
            ok = art_clocks_open(&clocks, io);
        } else if (op == 's') {
            ok = art_clocks_start(&clocks, first);
        } else if (op == 'd') {
            ok = art_domain_on(&clocks, first);
        } else if (op == 'D') {
            ok = art_domain_off(&clocks, first);
        } else if (op == 'f') {
            const uint32_t hz = number();
            ok = art_clock_rate(&clocks, first, hz, number());
        } else if (op == 'c') {
            ok = art_clock_on(&clocks, first);
        } else if (op == 'C') {
            ok = art_clock_off(&clocks, first);
        } else if (op == 'm') {
            ok = art_clock_from_phy(&clocks, first, number());
        } else if (op == 'x') {
            ok = art_reset(&clocks, first, number());
        } else {
            abort();
        }
        printf("= %x\n", ok);
        fflush(stdout);
    }
    return 0;
}
