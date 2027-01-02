// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Two rings in shared memory that carry records to and from one processor.
#pragma once
#include "ArtRemote/Ipcc.h"
#include "ArtRemote/Smem.h"

#ifdef __cplusplus
extern "C" {
#endif

// Read these, but do not change them. All places are offsets in the shared
// memory. The cursors are four words: the tail and head of the ring that we
// write, then the tail and head of the other one.
struct ArtPipe {
    const struct ArtSmem *smem;  // null while closed
    struct ArtIo ipcc;
    struct ArtSignal signal;
    uint32_t host, cursors;
    uint32_t out, out_bytes;
    uint32_t in, in_bytes;          // zero until the other processor made its ring
};

// A cursor is outside its ring. The pipe is of no use until the next open.
#define ART_PIPE_DAMAGED UINT32_MAX

// Empty both rings of a processor that is off. One that the boot firmware has
// started may have written already, so running keeps that. signal tells it about
// new records, smem stays open and ipcc is an opened controller.
bool art_pipe_open(struct ArtPipe *pipe, const struct ArtSmem *smem, const struct ArtIo *ipcc,
                      uint32_t host, struct ArtSignal signal, bool running);

// Bytes that wait for us. They stay the same until they are skipped, but more
// can arrive at any time.
uint32_t art_pipe_readable(struct ArtPipe *pipe);

// Nothing is left that either side has not read yet. Otherwise look again after a while,
// because only new records are announced, not the room that reading makes.
bool art_pipe_settled(struct ArtPipe *pipe);

// Copy some of them, then drop the first ones in steps of 8 bytes.
bool art_pipe_peek(struct ArtPipe *pipe, uint32_t at, void *to, uint32_t bytes);
bool art_pipe_skip(struct ArtPipe *pipe, uint32_t bytes);

// Room for records. Each takes 8 bytes and its data, rounded up to 8 bytes.
uint32_t art_pipe_writable(const struct ArtPipe *pipe);

// Add one record of two words and some data, or nothing if there is no room.
bool art_pipe_send(const struct ArtPipe *pipe, uint32_t first, uint32_t second, const void *data,
                      uint32_t bytes);

// The same for data in two places, such as a header and what belongs to it.
bool art_pipe_send_both(const struct ArtPipe *pipe, uint32_t first, uint32_t second, const void *head,
                           uint32_t head_bytes, const void *data, uint32_t bytes);

#ifdef __cplusplus
}
#endif
