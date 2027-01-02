// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// One interrupt line that many causes share, such as the pins of the TLMM.
#pragma once
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum { ART_CAUSES = 32, ART_NO_CAUSE = -1 };

// The block behind a line. Both functions run with interrupts off, so they never
// wait. The kits fill this in.
struct ArtSource {
    void *context;
    // Let a cause raise the line or not. An event that arrives while it is off is kept.
    bool (*listen)(void *context, uint32_t id, bool on);
    // Turn off and clear everything that raises the line, also what nobody uses,
    // and read back so that the line is low before this returns. used has one bit
    // for each valid place of ids and fired one for each that had an event. False
    // means that nothing was found. A cause that had one but does not confirm that
    // it is off counts as fired and not as found, because its user has to look.
    bool (*take)(void *context, const uint32_t *ids, uint32_t used, uint32_t *fired);
};

struct ArtLineOwner {
    void *context;
    // A spin lock that also keeps the interrupt away from this processor.
    uint64_t (*lock)(void *context);
    void (*unlock)(void *context, uint64_t state);
    // Keep the line away from all processors, or let it through again.
    void (*mask)(void *context, bool masked);
};

// Called with the lock held, so it only wakes somebody and never calls the line.
typedef void (*ArtWake)(void *context);

// Start with zeroed storage. Only the counters may be read from outside.
struct ArtLine {
    struct ArtSource source;
    struct ArtLineOwner owner;
    uint32_t ids[ART_CAUSES];
    ArtWake wake[ART_CAUSES];
    void *user[ART_CAUSES];
    uint32_t used, on;      // causes with a user, and those that may raise the line
    uint32_t idle, silent;  // in a row: interrupts without a cause, events without an interrupt
    bool started;
    bool broken;            // nobody may trust the line, so everybody has to poll
    uint64_t interrupts, strays, missed;
};

// Every cause raises the line once and is then off, so a device that repeats
// itself costs one interrupt per look and cannot keep a processor busy. To wait
// for events, repeat this:
//
//     listening = art_line_listen(line, cause);
//     look at the device and handle what it has;
//     if it had nothing, sleep until the wake call or a timeout;
//     after a timeout, art_line_check(line, cause);
//
// An event from before the look is seen by the look, and one from after it
// wakes, so nothing is lost between them. While listening is false the user has
// to look again without a wake call.

// Prepare a line. Attach art_line_interrupt afterwards and then start the line.
bool art_line_open(struct ArtLine *line, const struct ArtSource *source, const struct ArtLineOwner *owner);

// Let the line work, and stop it. Start it when the block has its clocks and
// stop it before they go. Everybody who listens is woken by the stop. After it
// nothing touches the block and nobody is woken. The causes keep their users.
// Starting again also gives a broken line another chance.
bool art_line_start(struct ArtLine *line);
void art_line_stop(struct ArtLine *line);

// The handler. It masks the line if it comes before the start or after the stop.
void art_line_interrupt(struct ArtLine *line);

// Take a cause by the number that its source gives it. It starts off. Returns
// its place, or ART_NO_CAUSE if somebody has it or all places are taken.
int art_line_join(struct ArtLine *line, uint32_t id, ArtWake wake, void *user);
// Give it back. Once this has returned, its user is not woken any more.
void art_line_leave(struct ArtLine *line, int cause);

bool art_line_listen(struct ArtLine *line, int cause);

// After a timeout, look once whether an event is there although no interrupt
// came. True means that the cause is off again, so look at the device. Three
// such events in a row, without an interrupt between them, break the line.
bool art_line_check(struct ArtLine *line, int cause);

#ifdef __cplusplus
}
#endif
