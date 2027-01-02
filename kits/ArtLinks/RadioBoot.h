// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Start the Wi-Fi firmware of the WCN8850 through MHI, the interface that the chip has
// behind PCIe. Its ROM fetches a loader, and that one fetches the firmware.
#pragma once
#include "ArtCore/Io.h"
#include "ArtLinks/RadioImage.h"

#ifdef __cplusplus
extern "C" {
#endif

enum { ART_RADIO_MEMORY = 0x4000 };   // bytes that the chip shares with the kit

struct ArtRadioAccess {
    struct ArtIo chip;     // its first BAR
    uint32_t chip_bytes;
    // The shared memory as the kit sees it, and its address for the chip, a multiple of
    // 4 KiB. Both sides must see what the other one writes, in the order of the writes.
    struct ArtIo memory;
    uint64_t address;
    // The chip is told to stay between these addresses. end is the first one behind.
    uint64_t start, end;
};

// The register that tells the chip and its version
struct ArtRadioChip {
    uint16_t number;
    uint8_t family, major, minor;
};

enum ArtRadioStage {
    ART_RADIO_OFF,
    ART_RADIO_ROM,       // fetches the loader
    ART_RADIO_RESTART,   // the loader begins
    ART_RADIO_LOADER,    // until it asks for the firmware
    ART_RADIO_MAIN,      // the loader fetches the firmware and starts it
    ART_RADIO_RUNS,      // the firmware runs
    ART_RADIO_FAILED
};

// Start with zeroed storage, and clear it again when the chip is without power. The first
// lines are for a log.
struct ArtRadioBoot {
    enum ArtRadioStage stage, last;  // last is the one that failed
    uint32_t errors[4];                 // what the chip tells about a refused image

    // Private to the kit
    struct ArtRadioAccess on;
    uint32_t rom, loader, events, wake;   // places of its registers
    uint32_t pieces, taken;
    bool asks, started, sent;
};

// Read which chip it is, from reads alone and before anything can reach memory.
bool art_radio_chip(const struct ArtIo *chip, struct ArtRadioChip *found);

// Hand the loader to the ROM. Before this the owner confirms that the SMMU gives the chip
// exactly the memory that it may use and turns on its DMA. file is the address of a checked
// image for the chip, a multiple of 4 KiB. After true it and the shared memory stay lent until
// the chip is in reset. False means that nothing was written, because the chip is not waiting
// in its ROM or a range is wrong.
bool art_radio_boot(struct ArtRadioBoot *boot, const struct ArtRadioAccess *access,
                       const struct ArtRadioImage *image, uint64_t file);

// Do what is due and return the stage. Call this every few milliseconds, also while the
// firmware runs, because it may still fail. A stage can take seconds. The owner gives up
// after a time of its choice, when the link is down or when the SMMU reports a fault.
enum ArtRadioStage art_radio_step(struct ArtRadioBoot *boot);

#ifdef __cplusplus
}
#endif
