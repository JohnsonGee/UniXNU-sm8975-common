// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtRemote/Files.h"

enum { CONTROL, LISTENER };               // the two calls
enum { IDLE, READY_TO_SEND, WAITING };    // and their states
enum { REGISTRY = 0, KERNEL = 1, REQUESTS = 3 };  // parts of the ADSP with a fixed number
enum { ATTACH = 0, FIND = 0, REPORT = 0, BEGIN = 3, NEXT = 4 };  // their methods
enum { US = 0, FILES = 1 };               // our own parts: the list of them, and the files
enum { OPEN_PART = 0, CLOSE_PART = 1 };
enum {
    OPEN = 0, FLUSH = 2, CLOSE = 3, READ = 4, WRITE = 5, TELL = 8, SEEK = 9, LENGTH = 10, REWIND = 11, AT_END = 12,
    ERROR = 13, CLEAR = 14, GETENV = 16, OPEN_IN = 19, LINE = 20, EXISTS = 22, SYNC = 23, REMOVE = 24, OPEN_FOLDER = 26,
    MAKE_FOLDER = 29, REMOVE_FOLDER = 30,
    MORE = 31,                            // the first number says which method it is
    DESCRIBE = 31, SHORTEN = 32, RENAME = 33
};
// Errors as numbers of Linux, and of the remote calls
enum {
    NONE = 0, NO_FILE = 2, BAD_NUMBER = 9, NO_MEMORY = 12, BUSY = 16, BAD_VALUE = 22, TOO_MANY = 24, READ_ONLY = 30,
    BAD_REQUEST = 14, UNKNOWN = 20
};
enum { RETRY_MS = 1000, INPUTS = 5, OUTPUTS = 2, ANY = UINT8_MAX };

struct request {
    uint32_t method, in, out;
    const uint8_t *from[INPUTS];
    uint32_t bytes[INPUTS];
    uint8_t *to[OUTPUTS];
    uint32_t room[OUTPUTS];
};

static uint32_t get(const uint8_t *from, uint32_t word)
{
    from += 4*word;
    return (uint32_t)from[0] | (uint32_t)from[1] << 8 | (uint32_t)from[2] << 16 | (uint32_t)from[3] << 24;
}

static void put(uint8_t *to, uint32_t word, uint32_t value)
{
    for (uint32_t i = 0; i < 4; ++i) to[4*word + i] = (uint8_t)(value >> 8*i);
}

static bool same(const char *a, const char *b)
{
    while (*a && *a == *b) ++a, ++b;
    return *a == *b;
}

bool art_files_open(struct ArtFiles *f, struct ArtGlink *link, uint32_t channel, enum ArtRpcProgram program,
                    const struct ArtRpcMemory memory[ART_RPC_CALLS], const struct ArtFile *list, uint32_t count,
                    struct ArtFolder *folder)
{
    if (!f || !memory || (count && !list) || memory[CONTROL].bytes < ART_FILES_CONTROL ||
        memory[LISTENER].bytes <= ART_FILES_LISTEN) return false;
    for (uint32_t i = 0; i < count; ++i)
        if (!list[i].name || !*list[i].name || (list[i].bytes && !list[i].data) ||
            list[i].bytes > INT32_MAX) return false;
    f->step = ART_FILES_ATTACH;
    f->error = 0;
    f->requests = f->opened = f->missing = f->refused = 0;
    f->last[0] = 0;
    f->list = list;
    f->count = count;
    f->folder = folder && folder->files ? folder : 0;
    for (uint32_t i = 0; i < ART_FILES_OPEN; ++i) { f->open[i].file = 0; f->open[i].entry = 0; }
    for (uint32_t i = 0; i < ART_RPC_CALLS; ++i) { f->calls[i].state = IDLE; f->calls[i].again = 0; }
    f->context = 0;
    f->result = -1;
    return art_rpc_open(&f->rpc, link, channel, f->message, sizeof(f->message), memory, program);
}

bool art_files_feed(struct ArtFiles *f, enum ArtGlinkEvent event, uint32_t bytes)
{
    return f && art_rpc_feed(&f->rpc, event, bytes);
}

// Files

static int32_t miss(struct ArtFiles *f, const char *name)
{
    uint32_t i = 0;
    ++f->missing;
    for (; name[i] && i < ART_FILES_NAME - 1; ++i) f->last[i] = name[i];
    f->last[i] = 0;
    return NO_FILE;
}

static const struct ArtFile *find(const struct ArtFiles *f, const char *name)
{
    for (uint32_t i = 0; i < f->count; ++i) if (same(f->list[i].name, name)) return &f->list[i];
    return 0;
}

static bool used(const struct ArtFiles *f, uint32_t i) { return f->open[i].file || f->open[i].entry; }

// Find a file of the folder by its whole name. Every other place can only be read.
static int32_t inside(const struct ArtFiles *f, const char *path, uint32_t *entry)
{
    const char *const name = art_folder_below(f->folder, path);
    return name ? art_folder_find(f->folder, name, entry) : READ_ONLY;
}

static int32_t open_file(struct ArtFiles *f, const char *name, const char *mode, uint32_t *number)
{
    const char kind = *mode;
    bool both = false;
    for (; *mode; ++mode) both |= *mode == '+';
    const struct ArtFile *const file = find(f, name);
    const char *const below = file ? 0 : art_folder_below(f->folder, name);
    const bool changes = kind != 'r' || both;
    uint32_t i = 0, entry = 0;
    if (changes && !below) { ++f->refused; return READ_ONLY; }
    if (kind != 'r' && kind != 'w' && kind != 'a') { ++f->refused; return BAD_VALUE; }
    while (i < ART_FILES_OPEN && used(f, i)) ++i;
    if (!file && (!below || (kind == 'r' && art_folder_find(f->folder, below, &entry)))) return miss(f, name);
    if (i == ART_FILES_OPEN) { ++f->refused; return TOO_MANY; }
    if (kind != 'r') {
        const int32_t error = art_folder_make(f->folder, below, &entry);
        if (error) { ++f->refused; return error; }
        if (kind == 'w') (void)art_folder_resize(f->folder, entry, 0);
        ++f->folder->changes;
    }
    f->open[i].file = file;
    f->open[i].entry = file ? 0 : entry + 1;
    f->open[i].at = 0;
    f->open[i].end = false;
    f->open[i].reads = kind == 'r' || both;
    f->open[i].writes = changes;
    f->open[i].appends = kind == 'a';
    ++f->opened;
    *number = i + 1;
    return NONE;
}

static uint32_t length(const struct ArtFiles *f, uint32_t i)
{
    return f->open[i].file ? f->open[i].file->bytes : f->folder->files[f->open[i].entry - 1].bytes;
}

// Up to the end of the file, or also of a line, which stays in the text
static uint32_t read_file(struct ArtFiles *f, uint32_t i, uint8_t *to, uint32_t room, bool line)
{
    const struct ArtFile *const file = f->open[i].file;
    const uint32_t at = f->open[i].at;
    uint32_t n = 0;
    if (!file) n = art_folder_read(f->folder, f->open[i].entry - 1, at, to, room);
    else for (; n < room && at + n < file->bytes; ++n) to[n] = ((const uint8_t *)file->data)[at + n];
    for (uint32_t k = 0; line && k < n; ++k) {
        if (to[k] != '\n') continue;
        // The rest of the place for the line stays clear.
        for (uint32_t rest = k + 1; rest < n; ++rest) to[rest] = 0;
        n = k + 1;
    }
    f->open[i].at += n;
    return n;
}

static int32_t write_file(struct ArtFiles *f, uint32_t i, const uint8_t *from, uint32_t bytes)
{
    if (f->open[i].appends) f->open[i].at = length(f, i);
    const int32_t error = art_folder_write(f->folder, f->open[i].entry - 1, f->open[i].at, from, bytes);
    if (error) return error;
    f->open[i].at += bytes;
    ++f->folder->changes;
    return NONE;
}

static int32_t seek(struct ArtFiles *f, uint32_t i, int32_t offset, uint32_t from)
{
    if (from > 2) return BAD_VALUE;
    const int64_t at = (int64_t)offset + (from == 1 ? f->open[i].at : from == 2 ? length(f, i) : 0);
    if (at < 0 || at > INT32_MAX) return BAD_VALUE;
    f->open[i].at = (uint32_t)at;
    f->open[i].end = false;
    return NONE;
}

// A regular file. Those of the list may only be read. Those of the folder have no date.
static int32_t describe(struct ArtFiles *f, const char *name, uint8_t *to)
{
    const struct ArtFile *const file = find(f, name);
    uint32_t entry;
    if (!file && inside(f, name, &entry)) return miss(f, name);
    put(to, 4, file ? (uint32_t)(file - f->list) + 1 : f->count + entry + 1);
    put(to, 6, file ? 0x8124 : 0x81a4);
    put(to, 7, 1);
    put(to, 10, file ? file->bytes : f->folder->files[entry].bytes);
    for (uint32_t i = 12; i <= 20; i += 4) put(to, i, file ? file->date : 0);
    return NONE;
}

// An open file keeps its name. The ADSP tries again when it hears that something is busy.
static bool busy(const struct ArtFiles *f, uint32_t entry)
{
    for (uint32_t i = 0; i < ART_FILES_OPEN; ++i) if (f->open[i].entry == entry + 1) return true;
    return false;
}

static int32_t remove_file(struct ArtFiles *f, const char *name)
{
    uint32_t entry;
    const int32_t error = find(f, name) ? READ_ONLY : inside(f, name, &entry);
    if (error) return error;
    if (busy(f, entry)) return BUSY;
    art_folder_remove(f->folder, entry);
    ++f->folder->changes;
    return NONE;
}

static int32_t rename_file(struct ArtFiles *f, const char *from, const char *to)
{
    const char *const name = art_folder_below(f->folder, to);
    uint32_t entry, other;
    const int32_t error = find(f, from) || find(f, to) || !name ? READ_ONLY : inside(f, from, &entry);
    if (error) return error;
    if (busy(f, entry) || (!art_folder_find(f->folder, name, &other) && busy(f, other))) return BUSY;
    ++f->folder->changes;
    return art_folder_rename(f->folder, entry, name);
}

// Requests

// What each method brings: parts, and bytes in the first one of each direction. Then how many
// of the parts are texts, and whether the first number is an open file.
static const struct rule { uint8_t method, in, in_bytes, out, out_bytes, texts; bool file; } rules[] = {
    {OPEN, 3, 8, 1, 4, 2, false}, {FLUSH, 1, 4, 0, 0, 0, true}, {CLOSE, 1, 4, 0, 0, 0, true},
    {READ, 1, 8, 2, 8, 0, true}, {TELL, 1, 4, 1, 4, 0, true}, {SEEK, 1, 12, 0, 0, 0, true},
    {LENGTH, 1, 4, 1, 8, 0, true}, {REWIND, 1, 4, 0, 0, 0, true}, {AT_END, 1, 4, 1, 4, 0, true},
    {ERROR, 1, 4, 1, 4, 0, true}, {CLEAR, 1, 4, 0, 0, 0, true}, {OPEN_IN, 5, 16, 1, 4, 4, false},
    {LINE, 1, 8, 2, 4, 0, true}, {EXISTS, 2, 4, 1, 1, 1, false}, {OPEN_FOLDER, 2, 4, 1, 8, 1, false},
    {DESCRIBE, 2, 8, 1, 96, 1, false}, {WRITE, 2, 8, 1, 8, 0, true}, {SYNC, 1, 4, 0, 0, 0, true},
    {REMOVE, 2, 4, 0, 0, 1, false}, {MAKE_FOLDER, 2, 8, 0, 0, 1, false}, {SHORTEN, 1, 12, 0, 0, 0, false},
    {RENAME, 3, 12, 0, 0, 2, false}};
static const struct rule part_rules[] = {{OPEN_PART, 2, 8, 2, 8, 1, false}, {CLOSE_PART, 1, 8, 2, 4, 0, false}};

static bool follows(const struct request *q, const struct rule *rule)
{
    if (q->in != rule->in || q->out != rule->out || q->bytes[0] < rule->in_bytes ||
        (q->out && q->room[0] < rule->out_bytes)) return false;
    for (uint32_t i = 1; i <= rule->texts; ++i) if (!q->bytes[i] || q->from[i][q->bytes[i] - 1]) return false;
    return true;
}

// The ADSP asks for our parts by name, and only files are there.
static int32_t serve_part(struct ArtFiles *f, struct request *q)
{
    const struct rule *const rule = q->method == OPEN_PART ? &part_rules[0] : &part_rules[1];
    if (q->method > CLOSE_PART) { ++f->refused; return UNKNOWN; }
    if (!follows(q, rule)) { ++f->refused; return BAD_REQUEST; }
    if (q->method == CLOSE_PART) return NONE;
    const char *const name = (const char *)q->from[1];
    const bool ours = same(name, "apps_std");
    if (!ours) (void)miss(f, name);
    put(q->to[0], 0, ours ? FILES : 0);
    put(q->to[0], 1, ours ? NONE : (uint32_t)-5);
    return NONE;
}

static int32_t serve_file(struct ArtFiles *f, struct request *q)
{
    const struct rule *rule = 0;
    const uint32_t m = q->method;
    const bool changes = m == REMOVE || m == MAKE_FOLDER || m == REMOVE_FOLDER || m == SHORTEN || m == RENAME;
    for (uint32_t i = 0; i < sizeof(rules) / sizeof(*rules); ++i) if (rules[i].method == m) rule = &rules[i];
    if (!rule || (changes && !f->folder)) {
        // There is no environment, which is not worth a count.
        if (m == GETENV) return -1;
        ++f->refused;
        return changes ? READ_ONLY : UNKNOWN;
    }
    if (!follows(q, rule)) { ++f->refused; return BAD_REQUEST; }
    const uint8_t *const in = q->from[0];
    const char *const text = rule->texts ? (const char *)q->from[1] : 0;
    uint8_t *const out = q->to[0];
    const uint32_t i = rule->file ? get(in, 0) - 1 : m == SHORTEN ? get(in, 1) - 1 : 0;
    if ((rule->file || m == SHORTEN) &&
        (i >= ART_FILES_OPEN || !used(f, i) || ((m == WRITE || m == SHORTEN) && !f->open[i].writes) ||
         ((m == READ || m == LINE) && !f->open[i].reads))) { ++f->refused; return BAD_NUMBER; }
    uint32_t number = 0;
    int32_t result = NONE;
    uint32_t entry;
    switch (m) {
    case OPEN:
        result = open_file(f, text, (const char *)q->from[2], &number);
        put(out, 0, number);
        return result;
    case OPEN_IN:
        // A name from the root is the same in every folder, and we have no other ones.
        result = open_file(f, (const char *)q->from[3], (const char *)q->from[4], &number);
        put(out, 0, number);
        return result;
    case CLOSE:
        f->open[i].file = 0;
        f->open[i].entry = 0;
        return NONE;
    case READ:
        number = get(in, 1) < q->room[1] ? get(in, 1) : q->room[1];
        put(out, 0, read_file(f, i, q->to[1], number, false));
        put(out, 1, get(out, 0) < number);
        return NONE;
    case LINE:
        number = get(in, 1) < q->room[1] ? get(in, 1) : q->room[1];
        f->open[i].end = number > 1 && !read_file(f, i, q->to[1], number - 1, true);
        put(out, 0, f->open[i].end);
        return NONE;
    case TELL: put(out, 0, f->open[i].at); return NONE;
    case SEEK: return seek(f, i, (int32_t)get(in, 1), get(in, 2));
    case REWIND: return seek(f, i, 0, 0);
    case CLEAR: f->open[i].end = false; return NONE;
    case LENGTH: put(out, 0, length(f, i)); return NONE;
    case AT_END: put(out, 0, f->open[i].end); return NONE;
    case EXISTS:
        *out = find(f, text) || !inside(f, text, &entry);
        if (!*out) (void)miss(f, text);
        return NONE;
    case OPEN_FOLDER: return miss(f, text);
    case DESCRIBE:
        return describe(f, text, out);
    case WRITE:
        number = get(in, 1);
        result = number > q->bytes[1] ? BAD_VALUE : write_file(f, i, q->from[1], number);
        put(out, 0, result ? 0 : number);
        break;
    case SHORTEN:
        number = get(in, 2);
        result = number > INT32_MAX ? BAD_VALUE : art_folder_resize(f->folder, f->open[i].entry - 1, number);
        f->folder->changes += !result;
        break;
    case REMOVE: result = remove_file(f, text); break;
    case RENAME: result = rename_file(f, text, (const char *)q->from[2]); break;
    case MAKE_FOLDER: result = art_folder_below(f->folder, text) ? NONE : READ_ONLY; break;
    default: break;  // nothing to flush, and no errors
    }
    if (result && result != NO_FILE) ++f->refused;
    return result;
}

// A request has for each part that goes in its length and, at a multiple of eight, its data. Then
// there are the lengths of those that come out. The answer has them in the same form.
static bool parse(const struct ArtFiles *f, uint32_t scalars, uint32_t length, struct request *q)
{
    const uint8_t *const from = (const uint8_t *)f->request;
    uint32_t at = 0;
    q->method = scalars >> 24 & 31;
    q->in = scalars >> 16 & UINT8_MAX;
    q->out = scalars >> 8 & UINT8_MAX;
    if (scalars & UINT8_MAX || q->in > INPUTS || q->out > OUTPUTS || length > ART_FILES_REQUEST) return false;
    for (uint32_t i = 0; i < q->in + q->out; ++i) {
        if (length - at < 4) return false;
        const uint32_t bytes = get(from + at, 0);
        at += 4;
        if (i >= q->in) { q->room[i - q->in] = bytes; continue; }
        q->bytes[i] = bytes;
        if (!bytes) { q->from[i] = from; continue; }
        at = (at + 7) / 8 * 8;
        if (at > length || bytes > length - at) return false;
        q->from[i] = from + at;
        at += bytes;
    }
    if (q->method == MORE) {
        if (!q->in || q->bytes[0] < 4 || get(q->from[0], 0) < MORE) return false;
        q->method = get(q->from[0], 0);
    }
    return true;
}

// Size of the answer, or zero if it is too large. With a place the lengths are written there.
static uint32_t shape(struct request *q, uint8_t *to, uint32_t limit)
{
    uint32_t at = 0;
    for (uint32_t i = 0; i < q->out; ++i) {
        if (limit - at < 12 || q->room[i] > limit - at - 12) return 0;
        if (to) put(to + at, 0, q->room[i]);
        at += 4;
        if (q->room[i]) at = (at + 7) / 8 * 8;
        q->to[i] = to ? to + at : 0;
        at += q->room[i];
    }
    return at;
}

// The calls

// Keep one call open for the next request and take the answer to the last one along.
static bool listen(struct ArtFiles *f, uint32_t bytes)
{
    const struct ArtRpcCall call = {REQUESTS, NEXT, 2, 2, {16, bytes, 16, ART_FILES_REQUEST}};
    if (!art_rpc_prepare(&f->rpc, LISTENER, &call, f->parts[LISTENER])) return false;
    uint8_t *const *const parts = f->parts[LISTENER];
    put(parts[0], 0, f->context);
    put(parts[0], 1, (uint32_t)f->result);
    put(parts[0], 2, bytes);
    put(parts[0], 3, ART_FILES_REQUEST);
    for (uint32_t i = 0; i < bytes; ++i) parts[1][i] = 0;
    f->calls[LISTENER].state = READY_TO_SEND;
    return true;
}

static void serve(struct ArtFiles *f)
{
    struct request q;
    uint8_t *const *const parts = f->parts[LISTENER];
    const uint8_t *const head = parts[2];
    const uint32_t target = get(head, 1), scalars = get(head, 2), length = get(head, 3);
    f->context = get(head, 0);
    ++f->requests;
    // A copy, because the ADSP can still change its own and the answer needs the place
    for (uint32_t i = 0; i < ART_FILES_REQUEST / 4; ++i) f->request[i] = ((const uint32_t *)(const void *)parts[3])[i];
    const bool right = target <= FILES && parse(f, scalars, length, &q);
    f->result = right ? NONE : BAD_REQUEST;
    const uint32_t bytes = right ? shape(&q, 0, f->rpc.calls[LISTENER].memory.bytes - ART_FILES_LISTEN) : 0;
    if (right && q.out && !bytes) f->result = NO_MEMORY;
    if (f->result) ++f->refused;
    else {
        if (!listen(f, bytes)) return;
        if (bytes) (void)shape(&q, parts[1], bytes + 12);
        f->result = target == US ? serve_part(f, &q) : serve_file(f, &q);
        if (!f->result) return;
    }
    (void)listen(f, 0);  // an error comes alone
}

static bool ask(struct ArtFiles *f)
{
    static const char name[] = "adsp_default_listener";
    static const struct ArtRpcCall calls[] = {
        [ART_FILES_ATTACH] = {KERNEL, ATTACH, 1, 0, {4}}, [ART_FILES_BEGIN] = {REQUESTS, BEGIN, 0, 0, {0}},
        [ART_FILES_FIND] = {REGISTRY, FIND, 2, 2, {8, sizeof(name), 8, 128}},
        [ART_FILES_REPORT] = {0, REPORT, 0, 0, {0}}};
    struct ArtRpcCall call = {0, 0, 0, 0, {0}};
    uint8_t *const *const parts = f->parts[CONTROL];
    call.target = f->step == ART_FILES_REPORT ? f->target : calls[f->step].target;
    call.method = calls[f->step].method;
    call.in = calls[f->step].in;
    call.out = calls[f->step].out;
    for (uint32_t i = 0; i < ART_RPC_PARTS; ++i) call.bytes[i] = calls[f->step].bytes[i];
    if (!art_rpc_prepare(&f->rpc, CONTROL, &call, f->parts[CONTROL])) return false;
    if (f->step == ART_FILES_ATTACH) put(parts[0], 0, ART_RPC_PROCESS);
    if (f->step == ART_FILES_FIND) {
        put(parts[0], 0, sizeof(name));
        put(parts[0], 1, call.bytes[3]);
        for (uint32_t i = 0; i < sizeof(name); ++i) parts[1][i] = (uint8_t)name[i];
    }
    f->calls[CONTROL].state = READY_TO_SEND;
    return true;
}

static void send(struct ArtFiles *f, uint32_t call)
{
    if (f->calls[call].state != READY_TO_SEND || art_rpc_send(&f->rpc, call) != ART_SENT) return;
    f->calls[call].state = WAITING;
}

// False while there is no answer. An error is kept, and the call comes again a second later.
static bool answered(struct ArtFiles *f, uint32_t call, int32_t *result)
{
    if (f->calls[call].state != WAITING || !art_rpc_answer(&f->rpc, call, result)) return false;
    f->calls[call].state = IDLE;
    return true;
}

static void fail(struct ArtFiles *f, uint32_t call, int32_t result, uint64_t now)
{
    f->error = result;
    f->calls[call].again = now + RETRY_MS;
}

static void connect(struct ArtFiles *f, uint64_t now)
{
    int32_t result;
    if (answered(f, CONTROL, &result)) {
        if (!result && f->step == ART_FILES_FIND) {
            f->target = get(f->parts[CONTROL][2], 0);
            result = (int32_t)get(f->parts[CONTROL][2], 1);
        }
        if (result) fail(f, CONTROL, result, now);
        else ++f->step;
    }
    // The program may have a request as soon as it knows of us.
    if (f->step == ART_FILES_READY || (f->step == ART_FILES_REPORT && f->calls[LISTENER].state != WAITING)) return;
    if (f->calls[CONTROL].state == IDLE && now >= f->calls[CONTROL].again) (void)ask(f);
    send(f, CONTROL);
}

void art_files_run(struct ArtFiles *f, uint64_t now_ms)
{
    int32_t result;
    if (!f || !f->rpc.open) return;
    connect(f, now_ms);
    if (f->step <= ART_FILES_BEGIN) return;
    if (answered(f, LISTENER, &result)) {
        if (!result) serve(f);
        else {
            fail(f, LISTENER, result, now_ms);
            f->context = 0;
            f->result = -1;
        }
    }
    if (f->calls[LISTENER].state == IDLE && now_ms >= f->calls[LISTENER].again) (void)listen(f, 0);
    send(f, LISTENER);
}
