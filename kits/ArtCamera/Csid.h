// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// RAW capture to memory through the receiver CSID-lite 0 and write master 0 of
// IFE-lite 0. The owner polls.
#pragma once
#include "ArtCamera/Csi.h"

#ifdef __cplusplus
extern "C" {
#endif

enum { ART_CAPTURE_BUFFERS = 8 };

enum ArtCaptureResult {
    ART_CAPTURE_NOTHING,  // no buffer is ready
    ART_CAPTURE_DONE,     // the buffer is back and holds an image
    ART_CAPTURE_DAMAGED,  // the buffer is back, but its image may have errors, lack its end or be missing
    ART_CAPTURE_FAILED    // nothing but stop helps. The hardware keeps all buffers.
};

// Registers that report errors. The bits are those of the register.
enum ArtCaptureError {
    ART_CAPTURE_TOP,        // 0x180
    ART_CAPTURE_TOP2,       // 0x190
    ART_CAPTURE_RECEIVER,   // 0x1b0
    ART_CAPTURE_RECEIVER2,  // 0x1c0
    ART_CAPTURE_WRITER,     // 0x9838
    ART_CAPTURE_PATH,       // 0x224
    ART_CAPTURE_VIOLATION,  // 0x98b0
    ART_CAPTURE_OVERFLOW,   // 0x98b8
    ART_CAPTURE_SIZE,       // 0x98c0
    ART_CAPTURE_ERRORS
};

struct ArtCaptureReport {
    uint64_t buffer;   // valid with DONE and DAMAGED
    uint32_t started;  // images that began
    uint32_t ended;    // images that the write master reported as written
    uint32_t lost;     // images that began before the end of the last one was reported
    uint32_t address;  // last buffer that the write master took, in units of 256 bytes, as the register shows it
    uint32_t errors[ART_CAPTURE_ERRORS];
};

// Private to the kit. Zero initialization is a closed owner.
struct ArtCapture {
    struct ArtIo io;
    uint32_t pages[ART_CAPTURE_BUFFERS];  // buffers of the hardware in units of 256 bytes, oldest first
    uint32_t bytes, address, before, started, ended, lost, errors[ART_CAPTURE_ERRORS], ignored[3];
    // All buffers, and how many of them, counted from the oldest, the write
    // master was given, took, finished for certain, and had left before the last
    // start of an image.
    uint8_t count, queued, taken, over, left;
    uint8_t damaged;  // mask of buffers
    uint8_t state;
    bool moved, open, doubt;
};

// Take the register access. Offsets are relative to 0x92d3000 and reach 0xa890,
// which covers both blocks. Nothing is accessed. A capture that was started has
// to be stopped first.
bool art_capture_open(struct ArtCapture *capture, const struct ArtIo *io);

// Read the version registers of the receiver and of the bus part of IFE-lite.
// The expected values are not known. False means that a block does not answer.
bool art_capture_identify(const struct ArtCapture *capture, uint32_t versions[2]);

// Reset the receiver and make it wait for images. All clocks run, both
// interrupts stay disabled at the interrupt controller, and the PHY, the camera
// or the generator start afterwards. Each buffer has art_csi_bytes bytes, is
// aligned to 256 and lies below 4 GiB in the address space of stream 0x1800,
// whose first 1 MiB the vendor driver reserves for something else. Nothing stops
// a source that sends more lines than described. The owner must therefore map
// the buffers only, with unmapped space after each of them. Two to eight buffers
// are taken. Three or more avoid that the hardware runs out. The limit of io must
// allow 100 ms for the reset, like the vendor driver. True means that the
// settings read back, apart from the prefetch limit, which is all ones. Without
// an access, false leaves the buffers alone. Otherwise only stop is allowed, and
// the buffers may be in use until it succeeds. A capture that runs has to be
// stopped first.
bool art_capture_start(struct ArtCapture *capture, const struct ArtCsiStream *stream,
                          const uint64_t *buffers, unsigned count);

// Look for news and clear them. Call it at least twice per image, or images
// that are good may come back as DAMAGED. report is filled in every case and
// counts since the start. A count may miss images between two calls. Buffers
// come back in the order of their use, one per call, and only after the write
// master has moved on to a newer address and has reported the end of the image,
// or after two more whole images. The last buffer therefore stays until another
// image begins or stop succeeds. An error does not name its image, so the
// buffers around it come back as DAMAGED too. Once an end is lost, or while the
// hardware runs out of buffers, an end may be that of an earlier image, and
// buffers come back one image later. All this takes for granted that the end of
// an image is reported before the next image is complete.
enum ArtCaptureResult art_capture_next(struct ArtCapture *capture, struct ArtCaptureReport *report);

// Give a buffer to a running capture, for example one that came back. It must
// meet the rules of start. False means that the buffer was refused and is not in
// use, unless next reports FAILED, in which case it may be until stop succeeds.
bool art_capture_give(struct ArtCapture *capture, uint64_t buffer);

// Stop the source first if possible. True means that nothing runs: the receiver
// confirmed its reset and the write master reads back as off. All buffers are
// back, without a word about their content. The evidence has no sign that the
// last writes have arrived in memory, so the owner unmaps the buffers and waits
// for the SMMU before it reuses them. After a failure the hardware may still
// write. Keep the buffers and the clocks and stop again.
bool art_capture_stop(struct ArtCapture *capture);

#ifdef __cplusplus
}
#endif
