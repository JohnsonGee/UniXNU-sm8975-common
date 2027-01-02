// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtRemote/Folder.h"

enum { NOTHING = UINT32_MAX };

static bool same(const char *a, const char *b)
{
    while (*a && *a == *b) ++a, ++b;
    return *a == *b;
}

// Parts between single slashes that are neither empty nor "." nor ".."
static bool good(const char *name)
{
    uint32_t length = 0, part = 0, dots = 0;
    for (;; ++name) {
        if (!*name || *name == '/') {
            if (!part || (part == dots && part <= 2)) return false;
            if (!*name) return length < ART_FOLDER_NAME;
            part = dots = 0;
        } else {
            ++part;
            dots += *name == '.';
        }
        if (++length >= ART_FOLDER_NAME) return false;
    }
}

bool art_folder_open(struct ArtFolder *f, const char *name, struct ArtFolderFile *files, uint32_t places,
                     struct ArtFolderBlock *blocks, uint32_t count)
{
    if (!f || !name || *name != '/' || !files || !places || !blocks || !count || count == NOTHING) return false;
    const char *end = name;
    while (end[1]) ++end;
    if (*end != '/') return false;
    f->count = f->changes = f->full = 0;
    f->name = name;
    f->files = files;
    f->blocks = blocks;
    f->places = places;
    f->free = count;
    f->first = 0;
    for (uint32_t i = 0; i < places; ++i) files[i].name[0] = 0;
    for (uint32_t i = 0; i < count; ++i) blocks[i].next = i + 1 < count ? i + 1 : NOTHING;
    return true;
}

const char *art_folder_below(const struct ArtFolder *f, const char *path)
{
    if (!f) return 0;
    for (const char *name = f->name; *name; ++name, ++path) if (*name != *path) return 0;
    return path;
}

int32_t art_folder_find(const struct ArtFolder *f, const char *name, uint32_t *file)
{
    if (!good(name)) return ART_FOLDER_ERROR_NAME;
    for (uint32_t i = 0; i < f->places; ++i) {
        if (!same(f->files[i].name, name)) continue;
        *file = i;
        return ART_FOLDER_ERROR_NONE;
    }
    return ART_FOLDER_ERROR_NAME;
}

static void set_name(struct ArtFolderFile *file, const char *name)
{
    uint32_t i = 0;
    for (; name[i]; ++i) file->name[i] = name[i];
    file->name[i] = 0;
}

int32_t art_folder_make(struct ArtFolder *f, const char *name, uint32_t *file)
{
    if (!good(name)) return ART_FOLDER_ERROR_VALUE;
    if (!art_folder_find(f, name, file)) return ART_FOLDER_ERROR_NONE;
    for (uint32_t i = 0; i < f->places; ++i) {
        if (f->files[i].name[0]) continue;
        set_name(&f->files[i], name);
        f->files[i].bytes = f->files[i].blocks = 0;
        f->files[i].first = f->files[i].last = NOTHING;
        ++f->count;
        *file = i;
        return ART_FOLDER_ERROR_NONE;
    }
    ++f->full;
    return ART_FOLDER_ERROR_ROOM;
}

// The block with this byte
static uint32_t block(const struct ArtFolder *f, const struct ArtFolderFile *file, uint32_t at)
{
    uint32_t b = file->first;
    for (uint32_t n = at / ART_FOLDER_DATA; n; --n) b = f->blocks[b].next;
    return b;
}

uint32_t art_folder_read(const struct ArtFolder *f, uint32_t number, uint32_t at, uint8_t *to, uint32_t bytes)
{
    const struct ArtFolderFile *const file = &f->files[number];
    if (at >= file->bytes) return 0;
    if (bytes > file->bytes - at) bytes = file->bytes - at;
    uint32_t b = block(f, file, at);
    for (uint32_t n = 0; n < bytes; ++n, ++at) {
        if (n && !(at % ART_FOLDER_DATA)) b = f->blocks[b].next;
        to[n] = f->blocks[b].data[at % ART_FOLDER_DATA];
    }
    return bytes;
}

static uint32_t blocks(uint32_t bytes) { return bytes / ART_FOLDER_DATA + (bytes % ART_FOLDER_DATA != 0); }

int32_t art_folder_resize(struct ArtFolder *f, uint32_t number, uint32_t bytes)
{
    struct ArtFolderFile *const file = &f->files[number];
    const uint32_t want = blocks(bytes);
    if (want > file->blocks && want - file->blocks > f->free) { ++f->full; return ART_FOLDER_ERROR_ROOM; }
    // What is behind the end is zero, so that it can become part of the file again.
    if (bytes < file->bytes && bytes % ART_FOLDER_DATA) {
        uint8_t *const data = f->blocks[block(f, file, bytes)].data;
        for (uint32_t i = bytes % ART_FOLDER_DATA; i < ART_FOLDER_DATA; ++i) data[i] = 0;
    }
    if (want < file->blocks) {
        const uint32_t last = want ? block(f, file, (want - 1)*ART_FOLDER_DATA) : NOTHING;
        const uint32_t rest = want ? f->blocks[last].next : file->first;
        f->blocks[file->last].next = f->first;
        f->first = rest;
        f->free += file->blocks - want;
        if (want) f->blocks[last].next = NOTHING;
        else file->first = NOTHING;
        file->last = last;
        file->blocks = want;
    }
    for (; file->blocks < want; ++file->blocks) {
        const uint32_t b = f->first;
        f->first = f->blocks[b].next;
        --f->free;
        f->blocks[b].next = NOTHING;
        for (uint32_t i = 0; i < ART_FOLDER_DATA; ++i) f->blocks[b].data[i] = 0;
        if (file->blocks) f->blocks[file->last].next = b;
        else file->first = b;
        file->last = b;
    }
    file->bytes = bytes;
    return ART_FOLDER_ERROR_NONE;
}

int32_t art_folder_write(struct ArtFolder *f, uint32_t number, uint32_t at, const uint8_t *from, uint32_t bytes)
{
    struct ArtFolderFile *const file = &f->files[number];
    if (!bytes) return ART_FOLDER_ERROR_NONE;
    if (at > INT32_MAX || bytes > INT32_MAX - at) return ART_FOLDER_ERROR_VALUE;
    const int32_t error = at + bytes > file->bytes ? art_folder_resize(f, number, at + bytes) : ART_FOLDER_ERROR_NONE;
    if (error) return error;
    uint32_t b = block(f, file, at);
    for (uint32_t n = 0; n < bytes; ++n, ++at) {
        if (n && !(at % ART_FOLDER_DATA)) b = f->blocks[b].next;
        f->blocks[b].data[at % ART_FOLDER_DATA] = from[n];
    }
    return ART_FOLDER_ERROR_NONE;
}

void art_folder_remove(struct ArtFolder *f, uint32_t number)
{
    (void)art_folder_resize(f, number, 0);
    f->files[number].name[0] = 0;
    --f->count;
}

int32_t art_folder_rename(struct ArtFolder *f, uint32_t number, const char *name)
{
    uint32_t other;
    if (!good(name)) return ART_FOLDER_ERROR_VALUE;
    if (!art_folder_find(f, name, &other) && other != number) art_folder_remove(f, other);
    if (!same(f->files[number].name, name)) set_name(&f->files[number], name);
    return ART_FOLDER_ERROR_NONE;
}

bool art_folder_add(struct ArtFolder *f, const char *name, const void *data, uint32_t bytes)
{
    uint32_t file;
    if (!f || !f->files || !name || (bytes && !data) || !good(name) || !art_folder_find(f, name, &file) ||
        art_folder_make(f, name, &file)) return false;
    if (!art_folder_write(f, file, 0, data, bytes)) return true;
    art_folder_remove(f, file);
    return false;
}
