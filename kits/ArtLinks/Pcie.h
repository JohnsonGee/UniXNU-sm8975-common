// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// PCIe root port 0 with its two lane PHY: link, configuration space, one memory
// window and an MSI receiver. The link is kept out of L1.
#pragma once
#include "ArtCore/Io.h"
#include "ArtCore/Line.h"

#ifdef __cplusplus
extern "C" {
#endif

struct ArtPcieAccess {
    struct ArtIo parf;  // 0x1c00000, the wrapper around the port
    struct ArtIo phy;   // 0x1c06000
    // 0x400000000: 4 KiB of the port, 1 MiB for each bus behind it from
    // 0x100000, and 4 KiB of address translation at 0x10000000. Buses that are
    // not used need no mapping.
    struct ArtIo port;
    void *context;
    void (*sleep_us)(void *context, uint32_t us);  // at least this long
};

// Private to the kit. Start with zeroed storage.
struct ArtPcie {
    struct ArtPcieAccess on;
    uint32_t vectors;  // enabled MSIs
    uint8_t step;      // the furthest one that was begun
    bool failed;
    bool told;         // the device knows that its power goes off
};

struct ArtPcieLink {
    uint8_t speed;  // 1 for 2.5, 2 for 5 and 3 for 8 GT/s, zero while it is down
    uint8_t lanes;  // zero while it is down
    uint8_t state;  // of the training, to find out how far it came
};

// A device that sends requests, and its stream counted from the first one of
// the port. A device is bus << 8 | device << 3 | function everywhere.
struct ArtPcieStream {
    uint16_t device;
    uint8_t stream;
};

enum ArtPcieStatus {
    ART_PCIE_OK,
    ART_PCIE_ARGUMENT,
    ART_PCIE_CLOSED,  // no route yet, or a step failed
    ART_PCIE_LINK,    // the link is down. Only stopping helps.
    ART_PCIE_ABSENT   // no device answered
};

// Turning on goes through the calls from open to route in this order. Each is
// accepted once, after the one before it succeeded. True means that the hardware
// confirmed it. After a failure only art_pcie_stop is accepted.

// Take the register access. Touches no register. An instance that is still in
// use forgets what it started, so read art_pcie_stop before opening it again.
bool art_pcie_open(struct ArtPcie *pcie, const struct ArtPcieAccess *access);

// Set up the wrapper. Before this the owner holds the reset line of the device
// (PERST), turns on the rails, both power domains and all clocks except the
// pipe clocks, and pulses the resets of the port and the PHY. A port that
// somebody else left training is refused.
bool art_pcie_prepare(struct ArtPcie *pcie);

// Load the PHY. Afterwards the owner feeds the pipe clock from the PHY and turns
// on both pipe clocks. Then start the PHY and wait up to 11 ms until it is ready.
bool art_pcie_phy_load(struct ArtPcie *pcie);
bool art_pcie_phy_start(struct ArtPcie *pcie);

// Set up the port. Before this the owner waits for the latency that the device
// tree names (qcom,ep-latency, in ms). Afterwards it powers the device, waits
// until the supplies were stable for 100 ms, releases PERST and waits 1 ms.
bool art_pcie_port(struct ArtPcie *pcie);

// Train the link up to a speed from 1 to 3 for at most 105 ms and report the
// result. A slower or narrower link is a success, so look at it. The report is
// filled in after a failed training too. Afterwards wait 100 ms before the first
// access to the configuration space. The speed may still change in that time.
bool art_pcie_train(struct ArtPcie *pcie, uint8_t speed, struct ArtPcieLink *link);

// Give each listed device its stream and open the configuration space. List
// every device that sends requests, the port itself (0) included, each once, and
// configure the SMMU for the streams before DMA.
bool art_pcie_route(struct ArtPcie *pcie, const struct ArtPcieStream *streams, unsigned count);

// The link as it is now. False means that it is down. A link that trains again
// is not down. Accepted after training.
bool art_pcie_link(const struct ArtPcie *pcie, struct ArtPcieLink *link);

// Access a word of the configuration space of a device behind the port, which
// starts at bus 1. All ones are a value only if the device still answers. A
// write reports only that the link survived it, so read back what matters.
enum ArtPcieStatus art_pcie_read(const struct ArtPcie *pcie, uint16_t device, uint32_t at, uint32_t *value);
enum ArtPcieStatus art_pcie_write(const struct ArtPcie *pcie, uint16_t device, uint32_t at, uint32_t value);

// Send the addresses of one window to the devices, unchanged. It lies between
// 0x40300000 and 0x44000000 and consists of whole MiB. Place the BARs inside it.
// Another call replaces the window. After a failure it must not be used.
bool art_pcie_window(const struct ArtPcie *pcie, uint32_t address, uint32_t bytes);

// Let the devices reach memory and the MSI receiver, or stop them. The SMMU must
// know the streams first. No buffer may overlap the window.
bool art_pcie_dma(const struct ArtPcie *pcie, bool on);

// Catch the MSIs 0 to count - 1, at most 32. The port swallows all writes to the
// word at address, so it must not belong to a buffer. Write the address and 0 as
// data to the device afterwards. The receiver raises no interrupt until somebody
// listens. Without an interrupt, take returns and clears the MSIs that arrived
// since the last call as a mask. It fails if the port is dead. After a failure
// open the receiver again or stop.
bool art_pcie_msi_open(struct ArtPcie *pcie, uint64_t address, unsigned count);
bool art_pcie_msi_take(const struct ArtPcie *pcie, uint32_t *arrived);

// The two interrupts of the port for ArtCore/Line.h. A cause of the first one is
// the number of an MSI, used instead of the take above. The second one has a
// single cause and tells that the link was lost, which art_pcie_link confirms.
// Start both lines after the receiver was opened, and stop them before it is
// opened again and before the port is turned off or stopped. All other calls may
// run meanwhile.
enum { ART_PCIE_LINK_LOST = 0 };
void art_pcie_msi_source(struct ArtSource *source, const struct ArtPcie *pcie);
void art_pcie_event_source(struct ArtSource *source, const struct ArtPcie *pcie);

// Tell the device that its power goes off and wait until the link rests. The
// vendor does this before an orderly end, so let the device sleep (D3) and call
// it while PERST is still high. Only stopping is accepted afterwards. False means
// that the link was down already or did not rest within 100 ms.
bool art_pcie_turn_off(struct ArtPcie *pcie);

// Take the link down and turn the PHY off. Assert PERST first and keep all clocks
// on. True means that no more DMA can happen, unless nothing was prepared, when
// this touches no register. Then the owner feeds the pipe clock from the crystal
// and turns the clocks off. Turning on starts again with the resets and
// art_pcie_prepare. After a failure, such as a link that stays up for 105 ms or
// that somebody else started, devices may still reach memory. Call this again, or
// turn off the pipe clocks, pulse both resets and open the port again, also with the
// access that it already has. A reset with the link up and its clocks on can crash
// the SoC.
bool art_pcie_stop(struct ArtPcie *pcie);

#ifdef __cplusplus
}
#endif
