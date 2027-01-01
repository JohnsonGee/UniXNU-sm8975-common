// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// The UFS host controller and its PHY, for a board that polls one request list.
#pragma once
#include "ArtCore/Io.h"

#ifdef __cplusplus
extern "C" {
#endif

enum {
    ART_UFS_GEARS = 5,     // high speed gears that the kit can select
    ART_UFS_LIST = 1024    // bytes of the request list, which are also its alignment
};

enum ArtUfsResult {
    ART_UFS_REFUSED,  // nothing was started
    ART_UFS_DONE,     // the response of the device is complete
    ART_UFS_RETIRED,  // failed, and the controller has given up the memory of the request
    ART_UFS_UNKNOWN   // the controller may still use that memory
};

struct ArtUfsLink {
    uint32_t version;  // of the host controller
    uint8_t lanes;     // per direction
    uint8_t gear;      // high speed gear. Zero after a cold start, which leaves the choice to the board.
    uint8_t rate;      // 1 for A, 2 for B, zero without a gear
};

// Private to the kit. Start with zeroed storage.
struct ArtUfs {
    struct ArtIo phy, host;
    void (*sleep_us)(void *context, uint32_t us);
    void *context;
    uint32_t startup;  // register that a reset or a loss of power changes
    bool saved;
    uint8_t slots, state;
};

// The board owns supplies, clocks, resets, the SMMU route and the DMA memory. The
// clocks of the block must run during every call but open. Only the symbol clocks
// come later because the PHY feeds them. The AXI clock runs at 450 MHz and the
// UniPro clock at 403 MHz. polls of both blocks must last for the longest waits
// that the vendor grants, which are 1 s for the PHY and 5 s for the host. A healthy
// controller needs far less.
//
// Every function returns false for a wrong order and changes nothing then. After
// any other false only stop or a new cold start is accepted unless stated
// otherwise. Until stop or phy_start returns true the controller may still use the
// DMA memory. A link report is undefined after false.

// PHY at 0x1d80000 and host at 0x1d84000. sleep_us lasts at least us
// microseconds. Nothing is accessed. Open it once per boot because the value that
// save and stop keep cannot be read again.
bool art_ufs_open(struct ArtUfs *ufs, const struct ArtIo *phy, const struct ArtIo *host,
                     void (*sleep_us)(void *context, uint32_t us), void *context);

// Take over the link that the firmware left, without a reset and without a write
// to the PHY. Its symbol clocks must run from the PHY because the link usually
// sleeps. requests is the address of the board's list as the controller sees it.
// Requests of the firmware are dropped and the interrupts of the host masked.
// The storage device may be powered down, so the board wakes it afterwards with
// START STOP UNIT. After false from a controller that is off, has no link or
// another interface nothing was written.
bool art_ufs_adopt(struct ArtUfs *ufs, uint64_t requests, struct ArtUfsLink *link);

// Cold start, also of a link that was adopted or has failed:
// 1. the board turns on supplies and clocks without a reset
// 2. save
// 3. the board resets the host and the storage device
// 4. phy_start
// 5. the board selects the PHY as source of the symbol clocks and turns them on
// 6. link
// 7. the board initializes the storage device with requests, then chooses a gear
// After a failure start again at the first step. Once save or stop has returned
// true, later calls of save succeed without an access.
bool art_ufs_save(struct ArtUfs *ufs);

// True means that the PHY reports ready. A host that is still on is refused.
bool art_ufs_phy_start(struct ArtUfs *ufs);

// Enable the host, start the link and install the list. Up to four attempts are
// made, each with a fresh start of host and PHY. A device that ignores all of
// them needs its reset, which belongs to the board.
bool art_ufs_link(struct ArtUfs *ufs, uint64_t requests, struct ArtUfsLink *link);

// Change all connected lanes to a high speed gear at rate B. A gear above the
// limit of the host or the device is refused and the link stays as it was. Gear 6
// is not offered. It needs a transmitter equalization that depends on board and
// device, precoding and corrections for hosts 7.0 and 7.1. Tuning that the vendor
// reserves for single manufacturers or models is not applied.
bool art_ufs_gear(struct ArtUfs *ufs, unsigned gear);

// Start the request that the board has written to a slot and wait for its end, at
// most polls + 1 reads with one pause between them. A failed request is then
// dropped within the polls of the host. The descriptor must ask for an interrupt
// and the memory must be visible to the controller. Done does not mean that the
// device accepted the command. That is in the descriptor and the response. After a
// failure every later request is refused because the device may still answer the
// old one. Memory of an unknown request must stay mapped and unused until stop
// returns true or the board has reset the host.
enum ArtUfsResult art_ufs_submit(struct ArtUfs *ufs, unsigned slot, uint32_t polls);

// Stop the lists, turn off the host, power down the PHY and end the reference
// clock of the device, in any state after open. True means that no DMA runs and
// the board may turn off the symbol clocks and then the supplies. The source of
// the symbol clocks has stopped by then, so their branches may not report off.
// After false call it again or reset the host. Afterwards only a cold start leads
// back to a link.
bool art_ufs_stop(struct ArtUfs *ufs);

#ifdef __cplusplus
}
#endif
