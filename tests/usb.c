// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "usb.h"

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
    char op;
    while (scanf(" %c", &op) == 1) {
        bool ok;
        require(usb_call(op, &ok));
        printf("= %x %x %x\n", ok, usb.core, usb.version);
        fflush(stdout);
    }
    return 0;
}
