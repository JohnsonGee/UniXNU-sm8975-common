// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include <string.h>
#include "ArtRemote/Files.h"

enum { LOCKS = 0x1000000, CONTROLLER = 0x2000000, FILES = 64, CHANNEL = 1 };

static uint32_t read_lock(void *context, uint32_t offset) { return read32(context, LOCKS + offset); }
static void write_lock(void *context, uint32_t offset, uint32_t value) { write32(context, LOCKS + offset, value); }
static uint32_t read_ipcc(void *context, uint32_t offset) { return read32(context, CONTROLLER + offset); }
static void write_ipcc(void *context, uint32_t offset, uint32_t value)
{
    write32(context, CONTROLLER + offset, value);
}

static void arguments(void)
{
    static uint64_t pages[2][0x2000 / 8];
    const struct ArtIo io = bridge(1);
    uint32_t message[97] = {0};
    struct ArtChannel channel = {"a", ART_RPC_RECEIVE, 2, 0, 0};
    struct ArtGlink link = {.channels = &channel, .count = 1};
    const struct ArtRpcMemory good[2] = {{pages[0], 0x4000, 0x1000}, {pages[1], 0x5000, 0x2000}};
    const struct ArtFile file = {"a", "b", 1};
    struct ArtRpcCall call = {1, 2, 1, 1, {4, 4}};
    uint8_t *parts[ART_RPC_PARTS];
    struct ArtRpc rpc = {0};
    struct ArtFiles files = {0};
    int32_t result;
    link.pipe.ipcc = io;
    require(!art_rpc_open(0, &link, 0, message, 388, good, ART_RPC_ROOT));
    require(!art_rpc_open(&rpc, 0, 0, message, 388, good, ART_RPC_ROOT));
    require(!art_rpc_open(&rpc, &link, 0, message, 384, good, ART_RPC_ROOT));
    require(!art_rpc_open(&rpc, &link, 0, (uint8_t *)message + 2, 386, good, ART_RPC_ROOT));
    require(!art_rpc_open(&rpc, &link, 0, message, 388, 0, ART_RPC_ROOT));
    require(!art_rpc_open(&rpc, &link, 0, message, 388, good, (enum ArtRpcProgram)3));
    for (unsigned i = 0; i < 8; ++i) {
        struct ArtRpcMemory bad[2] = {good[0], good[1]};
        switch (i) {
        case 0: bad[1].data = 0; break;
        case 1: bad[1].data = (uint8_t *)pages[1] + 4; break;
        case 2: bad[1].address = 0; break;
        case 3: bad[1].address = 0x5800; break;
        case 4: bad[1].address = 0xfffff000; break;  // over the end of the lower half
        case 5: bad[1].bytes = 0; break;
        case 6: bad[1].bytes = 0x1800; break;
        default: bad[1].address = 0x3000; break;     // over the other one
        }
        require(!art_rpc_open(&rpc, &link, 0, message, 388, bad, ART_RPC_ROOT));
        require(!art_files_open(&files, &link, 0, ART_RPC_ROOT, bad, &file, 1));
    }
    for (unsigned i = 0; i < 3; ++i) {
        struct ArtRpc *const r = i ? &rpc : 0;
        if (i == 2) require(art_rpc_open(&rpc, &link, 0, message, 388, good, ART_RPC_SENSORS));
        require(!art_rpc_feed(r, ART_GLINK_RECORD, 8) && !art_rpc_prepare(r, 0, &call, parts));
        require(art_rpc_send(r, 0) == ART_SENT_NEVER && !art_rpc_answer(r, 0, &result));
    }
    rpc.open = true;
    require(art_rpc_send(&rpc, 0) == ART_SENT_NEVER && !art_rpc_prepare(&rpc, 2, &call, parts));
    require(!art_rpc_prepare(&rpc, 0, 0, parts) && !art_rpc_prepare(&rpc, 0, &call, 0));
    call.method = 32;
    require(!art_rpc_prepare(&rpc, 0, &call, parts));
    call.method = 31;
    call.in = 4;
    require(!art_rpc_prepare(&rpc, 0, &call, parts));
    call.in = 1;
    call.bytes[0] = 0x1000 - ART_RPC_HEAD - ART_RPC_UNIT + 1;  // no place for the second one
    require(!art_rpc_prepare(&rpc, 0, &call, parts));
    call.bytes[0] = 0x1000 - ART_RPC_HEAD - ART_RPC_UNIT;
    call.bytes[1] = ART_RPC_UNIT + 1;
    require(!art_rpc_prepare(&rpc, 0, &call, parts));
    call.bytes[1] = UINT32_MAX;
    require(!art_rpc_prepare(&rpc, 0, &call, parts));
    call.bytes[1] = ART_RPC_UNIT;
    require(art_rpc_prepare(&rpc, 0, &call, parts) && parts[1] == (uint8_t *)pages[0] + 0xf80);
    require(!art_rpc_answer(&rpc, 0, &result) && !art_rpc_answer(&rpc, 0, 0) && !art_rpc_answer(&rpc, 2, &result));

    require(!art_files_open(0, &link, 0, ART_RPC_ROOT, good, &file, 1) && !art_files_feed(0, ART_GLINK_NOTHING, 0));
    require(!art_files_open(&files, &link, 0, ART_RPC_ROOT, 0, &file, 1));
    require(!art_files_open(&files, &link, 0, ART_RPC_ROOT, good, 0, 1));
    for (unsigned i = 0; i < 4; ++i) {
        const struct ArtFile bad[] = {{0, "b", 1}, {"", "b", 1}, {"a", 0, 1}, {"a", "b", 0x80000000}};
        require(!art_files_open(&files, &link, 0, ART_RPC_ROOT, good, &bad[i], 1));
    }
    const struct ArtRpcMemory small[2] = {good[0], {pages[1], 0x5000, 0x1000}};
    require(!art_files_open(&files, &link, 0, ART_RPC_ROOT, small, &file, 1));
    const struct ArtFile empty = {"a", 0, 0};
    require(art_files_open(&files, &link, 0, ART_RPC_ROOT, good, &empty, 1));
    require(art_files_open(&files, &link, 0, ART_RPC_ROOT, good, 0, 0));
    art_files_run(0, 0);
    art_files_run(&files, 0);
}

static char *string(void)
{
    const uint32_t count = number();
    char *const text = malloc(count + 1u);
    for (uint32_t i = 0; i < count; ++i) text[i] = (char)number();
    text[count] = 0;
    return text;
}

int main(void)
{
    arguments();
    static struct ArtFiles files;
    struct ArtSmem smem = {0};
    const struct ArtIo memory = bridge(5), lock = {&cookie, read_lock, write_lock, pause_once, 5};
    const struct ArtIo ipcc = {&cookie, read_ipcc, write_ipcc, pause_once, 1};
    struct ArtGlink link = {0};
    struct ArtChannel channels[2] = {{"x", 64, 1, 0, 0}, {"fastrpcglink-apps-dsp", ART_RPC_RECEIVE, 4, 0, 0}};
    struct ArtFile list[FILES];
    struct ArtRpcMemory parts[ART_RPC_CALLS] = {{0}};
    uint32_t count = 0;
    uint64_t now = 0;
    char op;
    while (scanf(" %c", &op) == 1) {
        uint32_t results[8] = {0};
        unsigned n = 1;
        if (op == 'o') {
            results[0] = art_smem_open(&smem, &memory, number(), &lock) && art_ipcc_open(&ipcc);
        } else if (op == 'B') {  // memory for one call: index, address, bytes
            const uint32_t i = number();
            require(i < ART_RPC_CALLS);
            free(parts[i].data);
            parts[i].address = number();
            parts[i].address |= (uint64_t)number() << 32;
            parts[i].bytes = number();
            parts[i].data = malloc(parts[i].bytes);
            memset(parts[i].data, 0xa5, parts[i].bytes);
            n = 0;
        } else if (op == 'A') {  // one more file: name, size, content
            require(count < FILES);
            list[count].name = string();
            const uint32_t bytes = number();
            uint8_t *const data = malloc(bytes ? bytes : 1);
            for (uint32_t i = 0; i < bytes; ++i) data[i] = (uint8_t)number();
            list[count].data = data;
            list[count++].bytes = bytes;
            n = 0;
        } else if (op == 'H') {  // a new start of the ADSP
            const struct ArtSignal signal = {3, 0};
            const enum ArtRpcProgram program = (enum ArtRpcProgram)number();
            results[0] = art_glink_open(&link, &smem, &ipcc, 2, signal, false, channels, 2);
            results[1] = results[0] && art_files_open(&files, &link, CHANNEL, program, parts, list, count);
            n = 2;
        } else if (op == 'T') {
            now += number();
            n = 0;
        } else if (op == 'r') {
            art_files_run(&files, now);
            n = 0;
        } else if (op == 'g') {
            uint32_t channel = 0, bytes = 0;
            const enum ArtGlinkEvent event = art_glink_next(&link, &channel, &bytes);
            results[0] = event;
            if (event == ART_GLINK_NOTHING || event == ART_GLINK_FAILED || channel == CHANNEL)
                results[1] = art_files_feed(&files, event, bytes);
            n = 2;
        } else if (op == 'M' || op == 'N') {
            // Bytes as one number in front of which there is a 1
            const uint32_t i = number(), at = number(), bytes = number();
            require(i < ART_RPC_CALLS && at <= parts[i].bytes && bytes <= parts[i].bytes - at);
            uint8_t *const data = (uint8_t *)parts[i].data + at;
            if (op == 'N') require(scanf(" %c", &op) == 1 && op == '1');
            else printf("= 1");
            for (uint32_t j = 0; j < bytes; ++j) {
                unsigned v = data[j];
                if (op == 'M') printf("%02x", v);
                else { require(scanf("%2x", &v) == 1); data[j] = (uint8_t)v; }
            }
            if (op == 'M') { puts(""); fflush(stdout); continue; }
            n = 0;
        } else if (op == 'j') {
            printf("= %x %x %x %x %x %x %x", files.step, (uint32_t)files.error, files.requests, files.opened, files.missing,
                   files.refused, files.rpc.strays);
            for (const char *c = files.last; *c; ++c) printf(" %x", *c);
            puts("");
            fflush(stdout);
            continue;
        } else abort();
        putchar('=');
        for (unsigned i = 0; i < n; ++i) printf(" %x", results[i]);
        puts("");
        fflush(stdout);
    }
    for (uint32_t i = 0; i < count; ++i) {
        free((void *)(uintptr_t)list[i].name);
        free((void *)(uintptr_t)list[i].data);
    }
    for (unsigned i = 0; i < ART_RPC_CALLS; ++i) free(parts[i].data);
    return 0;
}
