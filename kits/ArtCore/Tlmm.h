// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Pin multiplexing, levels and edge interrupts of the TLMM.
#pragma once
#include "ArtCore/Io.h"
#include "ArtCore/Line.h"

#ifdef __cplusplus
extern "C" {
#endif

enum { ART_PINS = 226 };

enum ArtPull {
    ART_PULL_NONE = 0, ART_PULL_DOWN = 1, ART_PULL_UP = 3,
    ART_PULL_I2C = 4  // up, strong enough for an I2C bus without external resistors
};
enum ArtDrive { ART_PIN_INPUT, ART_PIN_LOW, ART_PIN_HIGH };

struct ArtPin {
    uint8_t function;   // 0 is GPIO, 1 to 10 select a peripheral
    uint8_t milliamps;  // 2 to 16 in steps of 2
    enum ArtPull pull;
    enum ArtDrive drive;  // a peripheral drives its own pin, so use INPUT
};

// Private to the kit.
struct ArtTlmm {
    struct ArtIo io;
    const uint8_t *pins;
    unsigned count;
};

// Offsets are relative to the TLMM at 0xf000000. Some pins belong to the secure
// world and touching them can stop the system. The board therefore lists the
// pins it has traced, and every other pin is refused without an access. The
// list must outlive the instance.
bool art_tlmm_open(struct ArtTlmm *tlmm, const struct ArtIo *io, const uint8_t *pins, unsigned count);

// An output level is latched before the pin starts to drive it.
bool art_pin_set(const struct ArtTlmm *tlmm, unsigned pin, const struct ArtPin *config);
// Change the level of a pin that is already a GPIO output.
bool art_pin_write(const struct ArtTlmm *tlmm, unsigned pin, bool high);
bool art_pin_read(const struct ArtTlmm *tlmm, unsigned pin, bool *high);

// The reset line of the UFS device. It is no GPIO and needs no listing.
bool art_ufs_device_reset(const struct ArtTlmm *tlmm, bool asserted);

// Latch an edge of a GPIO input. Older edges are discarded, so read the level
// after arming. It raises no interrupt yet.
bool art_pin_arm(const struct ArtTlmm *tlmm, unsigned pin, bool falling);

// Look for the edge without an interrupt. Acknowledge before servicing the
// device, otherwise an edge during the service is lost.
bool art_pin_pending(const struct ArtTlmm *tlmm, unsigned pin, bool *pending);
bool art_pin_acknowledge(const struct ArtTlmm *tlmm, unsigned pin);

// Keep the pin from raising the shared interrupt. Edges are still latched.
bool art_pin_disarm(const struct ArtTlmm *tlmm, unsigned pin);

// The shared interrupt of all pins, for ArtCore/Line.h. A cause is the number of
// a pin. Arm the pin before listening, and do not arm it again while it is
// listened to. The level of any pin may be used meanwhile.
void art_tlmm_source(struct ArtSource *source, const struct ArtTlmm *tlmm);

#ifdef __cplusplus
}
#endif
