// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include "ArtLinks/Usb.h"

// Addresses of the windows. The simulated device sees absolute addresses.
static uint32_t bases[ART_USB_WINDOWS] = {0xa600000, 0xfe3000, 0xfe2000, 0xc278000, 0xfe8000};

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
    require((uint32_t *)context >= bases && (uint32_t *)context < bases + ART_USB_WINDOWS);
    pause_once(&cookie);
}

// Address zero of the simulated device is a clock in microseconds.
static void sleep_block(void *context, uint32_t us)
{
    require(context == &bases[ART_USB_CORE]);
    write32(&cookie, 0, us);
}

static void refuses_all(struct ArtUsb *usb)
{
    static const uint8_t eye[ART_USB3_EYES] = {0};
    require(!art_usb2_phy_rails(usb, true) && !art_usb2_phy_rails(usb, false) && !art_usb2_phy_free(usb));
    require(!art_usb2_phy_start(usb) && !art_usb3_phy_load(usb, false) && !art_usb3_phy_start(usb, eye));
    require(!art_usb3_phy_stop(usb) && !art_usb_start(usb, false) && !art_usb_vbus(usb, true));
    require(!art_usb_stop(usb));
}

static void arguments(void)
{
    static struct ArtUsb usb;
    struct ArtIo io[ART_USB_WINDOWS];
    refuses_all(0);
    refuses_all(&usb);
    for (unsigned i = 0; i < ART_USB_WINDOWS; ++i) io[i] = bridge(1);
    require(!art_usb_open(0, io, sleep_block));
    for (unsigned window = 0; window < ART_USB_PHY3; ++window)
        for (unsigned i = 0; i < 4; ++i) {
            require(art_usb_open(&usb, io, sleep_block));
            io[window] = incomplete(i);
            require(!art_usb_open(&usb, io, sleep_block));
            refuses_all(&usb);
            io[window] = bridge(1);
        }
    require(art_usb_open(&usb, io, sleep_block) && !art_usb_open(&usb, 0, sleep_block));
    refuses_all(&usb);
    require(art_usb_open(&usb, io, sleep_block) && !art_usb_open(&usb, io, 0));
    refuses_all(&usb);
    // High speed needs no USB 3 PHY. An incomplete one is none.
    for (unsigned i = 0; i < 4; ++i) {
        io[ART_USB_PHY3] = incomplete(i);
        require(art_usb_open(&usb, io, sleep_block) && !art_usb3_phy_load(&usb, false));
        require(art_usb_open(&usb, usb.io, usb.sleep_us) && !art_usb3_phy_load(&usb, false));
    }
}

int main(void)
{
    arguments();
    static struct ArtUsb usb;
    char op;
    while (scanf(" %c", &op) == 1) {
        bool ok;
        if (op == 'o') {
            struct ArtIo io[ART_USB_WINDOWS];
            const uint32_t polls = number();
            for (unsigned i = 0; i < ART_USB_WINDOWS; ++i)
                io[i] = (struct ArtIo){&bases[i], read_block, write_block, pause_block, polls};
            ok = art_usb_open(&usb, io, sleep_block);
        } else if (op == 'O') {
            ok = art_usb_open(&usb, usb.io, usb.sleep_us);   // the windows that it already has
        } else if (op == 'r') {
            ok = art_usb2_phy_rails(&usb, number());
        } else if (op == 'f') {
            ok = art_usb2_phy_free(&usb);
        } else if (op == 'u') {
            ok = art_usb2_phy_start(&usb);
        } else if (op == 'l') {
            ok = art_usb3_phy_load(&usb, number());
        } else if (op == 's') {
            uint8_t eye[ART_USB3_EYES];
            for (unsigned i = 0; i < ART_USB3_EYES; ++i) eye[i] = (uint8_t)number();
            ok = art_usb3_phy_start(&usb, eye);
        } else if (op == 'n') {
            ok = art_usb3_phy_start(&usb, 0);
        } else if (op == 'S') {
            ok = art_usb3_phy_stop(&usb);
        } else if (op == 'c') {
            ok = art_usb_start(&usb, number());
        } else if (op == 'v') {
            ok = art_usb_vbus(&usb, number());
        } else if (op == 'C') {
            ok = art_usb_stop(&usb);
        } else {
            abort();
        }
        printf("= %x %x %x\n", ok, usb.core, usb.version);
        fflush(stdout);
    }
    return 0;
}
