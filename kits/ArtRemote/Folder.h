// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Files in memory that a program of the ADSP can change, for ArtRemote/Files.h. They begin as
// a copy that the owner adds. Nothing here writes them to any other place, so a start of the
// system brings the originals back.
#pragma once
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
    ART_FOLDER_NAME = 128,  // of a file below the folder, with the zero at the end
    ART_FOLDER_DATA = 508   // bytes of a file in each block
};

struct ArtFolderFile {
    char name[ART_FOLDER_NAME];  // empty if the place is free
    uint32_t bytes, blocks, first, last;
};

struct ArtFolderBlock {
    uint32_t next;
    uint8_t data[ART_FOLDER_DATA];
};

struct ArtFolder {
    // For a log
    uint32_t count, changes;  // files that are there, and writes, new names and removals by the ADSP
    uint32_t full;            // changes for which there was no room

    // Private
    const char *name;
    struct ArtFolderFile *files;
    struct ArtFolderBlock *blocks;
    uint32_t places, free, first;
};

// name ends with a slash. Folders below it need not be made. Everything stays in place as long
// as it is used, also over a restart of the ADSP, and only the kit changes it.
bool art_folder_open(struct ArtFolder *folder, const char *name, struct ArtFolderFile *files, uint32_t places,
                     struct ArtFolderBlock *blocks, uint32_t count);

// Copy a file into the folder before the ADSP uses it. name is the part below the folder.
// False if the name is not good or is there already, or if there is no room.
bool art_folder_add(struct ArtFolder *folder, const char *name, const void *data, uint32_t bytes);

// The rest is for Files.c. Errors are numbers of Linux.
enum { ART_FOLDER_ERROR_NONE = 0, ART_FOLDER_ERROR_NAME = 2, ART_FOLDER_ERROR_ROOM = 28, ART_FOLDER_ERROR_VALUE = 22 };

// The name below the folder, or NULL for a path to another place.
const char *art_folder_below(const struct ArtFolder *folder, const char *path);
int32_t art_folder_find(const struct ArtFolder *folder, const char *name, uint32_t *file);
int32_t art_folder_make(struct ArtFolder *folder, const char *name, uint32_t *file);  // or find it
uint32_t art_folder_read(const struct ArtFolder *folder, uint32_t file, uint32_t at, uint8_t *to, uint32_t bytes);

// What was not written before is zero. An error changes nothing.
int32_t art_folder_write(struct ArtFolder *folder, uint32_t file, uint32_t at, const uint8_t *from, uint32_t bytes);
int32_t art_folder_resize(struct ArtFolder *folder, uint32_t file, uint32_t bytes);

// A file that has the new name goes away.
int32_t art_folder_rename(struct ArtFolder *folder, uint32_t file, const char *name);
void art_folder_remove(struct ArtFolder *folder, uint32_t file);

#ifdef __cplusplus
}
#endif
