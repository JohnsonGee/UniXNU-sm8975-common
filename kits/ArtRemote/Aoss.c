// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtRemote/Aoss.h"

// Both sides say whether their link and their channel are up, and confirm what
// the other one says.
enum {
    MAGIC = 0x4d41494c, VERSION = 1, VERSION_AT = 4,
    THEIR_LINK = 0xc, THEIR_LINK_SEEN = 0x10, THEIR_CHANNEL = 0x14, THEIR_CHANNEL_SEEN = 0x18,
    OUR_LINK = 0x24, OUR_LINK_SEEN = 0x28, OUR_CHANNEL = 0x2c, OUR_CHANNEL_SEEN = 0x30,
    MAILBOX_SIZE = 0x34, MAILBOX = 0x38, BLOCK_BYTES = 0x400,
    UP = 0xffff, MESSAGE_BYTES = 100
};
#define DOWN 0xffff0000u

static void say(const struct ArtAoss *a, uint32_t offset, uint32_t value)
{
    art_put(&a->io, offset, value);
    art_ipcc_send(&a->ipcc, (struct ArtSignal){ART_CLIENT_AOSS, 0});
}

static bool is(const struct ArtAoss *a, uint32_t offset, uint32_t value)
{
    return art_reaches(&a->io, offset, UINT32_MAX, value);
}

static bool connect(const struct ArtAoss *a)
{
    art_put(&a->io, THEIR_LINK_SEEN, art_get(&a->io, THEIR_LINK));
    say(a, OUR_LINK, UP);
    if (!is(a, OUR_LINK_SEEN, UP)) return false;
    say(a, OUR_CHANNEL, UP);
    if (!is(a, THEIR_CHANNEL, UP)) return false;
    say(a, THEIR_CHANNEL_SEEN, UP);
    return is(a, OUR_CHANNEL_SEEN, UP);
}

bool art_aoss_open(struct ArtAoss *a, const struct ArtIo *io, const struct ArtIo *ipcc)
{
    if (!a) return false;
    a->mailbox = 0;
    if (!art_io_bind(&a->io, io) || !art_io_bind(&a->ipcc, ipcc) || art_get(io, 0) != MAGIC ||
        art_get(io, VERSION_AT) != VERSION || !art_get(io, MAILBOX_SIZE)) return false;
    const uint32_t mailbox = art_get(io, MAILBOX);
    if (mailbox <= MAILBOX || mailbox % 4 || mailbox > BLOCK_BYTES - 4 - MESSAGE_BYTES) return false;
    if (!connect(a)) {
        art_put(io, OUR_CHANNEL, DOWN);
        say(a, OUR_LINK, DOWN);
        return false;
    }
    a->mailbox = mailbox;
    return true;
}

bool art_aoss_send(const struct ArtAoss *a, const char *message)
{
    if (!a || !a->mailbox || !message) return false;
    uint32_t length = 0;
    while (message[length]) if (++length == MESSAGE_BYTES) return false;
    for (uint32_t at = 0; at < MESSAGE_BYTES; at += 4) {
        uint32_t word = 0;
        for (uint32_t i = at; i < at + 4 && i < length; ++i) word |= (uint32_t)(uint8_t)message[i] << 8*(i - at);
        art_put(&a->io, a->mailbox + 4 + at, word);
    }
    art_put(&a->io, a->mailbox, MESSAGE_BYTES);
    // The length has to arrive before the signal does.
    (void)art_get(&a->io, a->mailbox);
    art_ipcc_send(&a->ipcc, (struct ArtSignal){ART_CLIENT_AOSS, 0});
    if (is(a, a->mailbox, 0)) return true;
    art_put(&a->io, a->mailbox, 0);
    return false;
}
