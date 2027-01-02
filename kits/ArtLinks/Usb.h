// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// The USB controller in the device role, its two PHYs and the Qualcomm glue.
// The repeater between the eUSB2 PHY and the connector is in Spmi.h.
#pragma once
#include "ArtCore/Io.h"

#ifdef __cplusplus
extern "C" {
#endif

enum ArtUsbWindow {
    ART_USB_CORE,      // 0xa600000, the controller and its glue up to 0xf8860
    ART_USB_PHY2,      // 0xfe3000, eUSB2
    ART_USB_DEBUGGER,  // 0xfe2000, one register that tells whether the embedded debugger owns that PHY
    ART_USB_NOTICE,    // 0xc278000, one register that holds the debugger in reset while that PHY has no power
    ART_USB_PHY3,      // 0xfe8000, USB 3 and DisplayPort. Without callbacks on a board with high speed only.
    ART_USB_WINDOWS
};

// Settings of the USB 3 PHY that the board chooses for its role, at 0x1f38 and 0x1f6c
enum { ART_USB3_EYES = 2 };

// Private to the kit, except that a log may read the identity. Zero
// initialization is a closed owner.
struct ArtUsb {
    struct ArtIo io[ART_USB_WINDOWS];
    void (*sleep_us)(void *context, uint32_t us);
    uint32_t core, version;  // 0x5533, 0x3331 or 0x3332, and the release in ASCII
    uint8_t usb2, usb3, controller;
    bool super_speed;
};

// Take the register access of every window. No register is read or written. The
// controller and both PHYs must be off or in the state after their resets. That
// is also how to start over when stopping fails, with the windows that usb already
// has if nothing else is at hand. sleep_us gets the context of
// the controller and returns after at least the given time. Starting the
// controller can take a little more than 200 ms and stopping it twice as long.
// The poll limits must allow one millisecond for the controller and ten for the
// USB 3 PHY.
bool art_usb_open(struct ArtUsb *usb, const struct ArtIo io[ART_USB_WINDOWS],
                     void (*sleep_us)(void *context, uint32_t us));

// Let the debugger run while the eUSB2 PHY has its rails: on after they rise and
// before the repeater starts, off before they fall and while the reference clock
// still runs. Off needs a stopped controller. If that returns false the debugger
// may use the PHY, which then has to keep its clock and rails. Turning it on can
// be repeated after a failure.
bool art_usb2_phy_rails(struct ArtUsb *usb, bool on);

// Ask 1500 us after the reference clock has started and before the PHY is reset.
// False means that the debugger owns the PHY or cannot be asked. Leave the PHY
// and its reset alone then. Nothing is written.
bool art_usb2_phy_free(const struct ArtUsb *usb);

// Needs the repeater, art_usb2_phy_free and a reset of 5 us before each call.
// The PHY has no lock signal. True means that every setting was read back. After
// a failure reset the PHY and start it again, or turn it off.
bool art_usb2_phy_start(struct ArtUsb *usb);

// Load the PLL after both resets and with all clocks of the PHY except the pipe
// clock. flipped selects the other side of the plug. Another side needs a stop
// and both resets first. Then feed the pipe clock from the PHY, turn it on and
// start the lanes. True from start means that the PHY reports ready. Most
// settings are not read back. After a failure only stop is accepted.
bool art_usb3_phy_load(struct ArtUsb *usb, bool flipped);
bool art_usb3_phy_start(struct ArtUsb *usb, const uint8_t eye[ART_USB3_EYES]);

// Stop the controller and the pipe clock first. Also true if nothing was loaded.
// Reset the PHY before the next load.
bool art_usb3_phy_stop(struct ArtUsb *usb);

// Prepare the controller for its driver after its reset and with its clocks on.
// SuperSpeed needs the started USB 3 PHY. Without it the link runs from the UTMI
// clock. True means that the controller finished a soft reset as a device that is
// not running, with its PHYs kept awake and its power events masked. The driver
// then sets up the speed, the event buffer and the endpoints and starts the bus.
// An unknown controller is refused before the first write. After any other
// failure only stop is accepted.
bool art_usb_start(struct ArtUsb *usb, bool super_speed);

// For UsbDevice.h: take the prepared controller, once after each start, and ask
// whether it is still taken.
bool art_usb_claim(struct ArtUsb *usb);
bool art_usb_claimed(const struct ArtUsb *usb);

// Report a host on the cable. The PHYs do not sense it themselves.
bool art_usb_vbus(struct ArtUsb *usb, bool present);

// Halt and reset the controller after its driver has stopped. Its clocks and PHYs
// must still run. True means that it has halted and no longer uses memory or that
// it was never started. Until then keep its buffers and their mapping. If stopping
// again does not help, reset the controller and both PHYs through the clock
// controller and open again.
bool art_usb_stop(struct ArtUsb *usb);

#ifdef __cplusplus
}
#endif
