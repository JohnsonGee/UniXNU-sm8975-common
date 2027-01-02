// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include "line.h"

// A block with one register to turn a cause on or off, one that names a cause
// with an event, one that takes it, and one that confirms that it is off.
enum { ON = 0, OFF = 4, RAISED = 8, TAKE = 12, ACCEPTED = 16, CONFIRMED = 20 };

static bool listen(void *context, uint32_t id, bool on)
{
    write32(context, on ? ON : OFF, id);
    return read32(context, ACCEPTED);
}

static bool take(void *context, const uint32_t *ids, uint32_t used, uint32_t *fired)
{
    bool found = false;
    for (;;) {
        const uint32_t id = read32(context, RAISED);
        if (id == UINT32_MAX) return found;
        write32(context, TAKE, id);
        for (unsigned i = 0; i < ART_CAUSES; ++i) if (used >> i & 1 && ids[i] == id) *fired |= UINT32_C(1) << i;
        if (!read32(context, CONFIRMED)) return found;
        found = true;
    }
}

static void refused(struct ArtLine *line)
{
    require(!art_line_start(line) && art_line_join(line, 1, wake_user, 0) == ART_NO_CAUSE &&
            !art_line_listen(line, 0) && !art_line_check(line, 0));
    art_line_stop(line);
    art_line_leave(line, 0);
    art_line_interrupt(line);
}

static void arguments(void)
{
    struct ArtLine line = {0};
    const struct ArtSource source = {&cookie, listen, take}, no_listen = {&cookie, 0, take}, no_take = {&cookie, listen, 0};
    const struct ArtLineOwner owner = {lines, take_lock, drop_lock, mask_line},
        bad[] = {{lines, 0, drop_lock, mask_line}, {lines, take_lock, 0, mask_line}, {lines, take_lock, drop_lock, 0}};
    refused(0);
    refused(&line);
    require(!art_line_open(0, &source, &owner) && !art_line_open(&line, 0, &owner) &&
            !art_line_open(&line, &source, 0) && !art_line_open(&line, &no_listen, &owner) &&
            !art_line_open(&line, &no_take, &owner));
    for (unsigned i = 0; i < 3; ++i) require(!art_line_open(&line, &source, &bad[i]));
    refused(&line);
    require(art_line_open(&line, &source, &owner) && !art_line_open(&line, &source, &owner));
    require(art_line_join(&line, 1, 0, 0) == ART_NO_CAUSE);
}

int main(void)
{
    arguments();
    const struct ArtSource sources[2] = {{&cookie, listen, take}, {&cookie, listen, take}};
    char op;
    while (scanf(" %c", &op) == 1) {
        require(op == 'J');
        line_command(sources);
    }
    return 0;
}
