// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Private to the kit: numbers of AudioReach that both sides of it need.
#pragma once

enum { ART_SERVICE_GRAPHS = 1, ART_SERVICE_CLOCKS = 2 };

enum {
    ART_ASK_OPEN = 0x01001000, ART_ASK_PREPARE, ART_ASK_START, ART_ASK_STOP, ART_ASK_CLOSE,
    ART_ASK_SET = 0x01001006,
    ART_ASK_MAP = 0x0100100c, ART_ASK_UNMAP,
    ART_ASK_CLOCK_ON = 0x0100100f, ART_ASK_CLOCK_OFF,
    ART_ASK_STATE = 0x01001021,
    ART_ASK_WRITE = 0x0400100a, ART_ASK_READ
};
enum {
    ART_ANSWER_MAP = 0x02001001, ART_ANSWER_CLOCK_ON, ART_ANSWER_CLOCK_OFF,
    ART_ANSWER = 0x02001005,  // to all other commands: the command and what became of it
    ART_ANSWER_STATE = 0x02001007,
    ART_ANSWER_WRITE = 0x05001004, ART_ANSWER_READ
};
