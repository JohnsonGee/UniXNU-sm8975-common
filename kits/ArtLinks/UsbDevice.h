// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// The USB controller as a device: control transfers, bulk and interrupt endpoints, and
// the queue in which it reports. It knows no descriptors. Usb.h prepares the controller
// before this and stops it afterwards.
#pragma once
#include "ArtLinks/Usb.h"

#ifdef __cplusplus
extern "C" {
#endif

enum {
    ART_USB_DEVICE_MEMORY = 0x4000,  // bytes that the controller shares with the kit
    ART_USB_QUEUE = 14,              // requests of one endpoint
    ART_USB_SLOTS = 15,
    ART_USB_PIPES = 32               // both directions of each endpoint
};

enum ArtUsbSpeed { ART_USB_NO_SPEED, ART_USB_FULL_SPEED, ART_USB_HIGH_SPEED, ART_USB_SUPER_SPEED };

enum ArtUsbEventKind {
    ART_USB_NOTHING,
    ART_USB_BUS_RESET,  // by the host. Every request has come back and every endpoint is closed.
    ART_USB_DETACHED,   // the same, because the host is gone
    ART_USB_ATTACHED,   // at speed, after a reset
    ART_USB_SUSPENDED,
    ART_USB_RESUMED,
    ART_USB_SETUP,      // the host asks something, answer with one of the calls for control transfers
    ART_USB_DONE,       // a request has moved this many bytes. Its buffer is free.
    ART_USB_CANCELLED,  // a request did not finish, but some bytes may have moved. Its buffer is free.
    ART_USB_ENDED,      // the endpoint has nothing left after art_usb_cancel
    ART_USB_BROKEN      // the controller does not do as it should. Only stopping is accepted.
};

struct ArtUsbEvent {
    enum ArtUsbEventKind kind;
    uint8_t endpoint;           // its address, such as 0x81. The data of a control transfer have 0x00 or 0x80.
    enum ArtUsbSpeed speed;
    uint32_t bytes, tag;
    uint8_t setup[8];
};

struct ArtUsbEndpoint {
    uint8_t address;            // 0x01 to 0x0f, with 0x80 for data to the host
    uint8_t type;               // 2 for bulk, 3 for interrupt, as in its descriptor
    uint16_t packet;            // the most bytes of one packet, up to 1024
    uint8_t burst;              // packets in a row, 1 to 16. Only SuperSpeed has more than one.
    uint8_t interval;           // bInterval of its descriptor. Zero for bulk.
};

// Private to the kit. Start with zeroed storage and never move it.
struct ArtUsbPipe {
    uint32_t bytes[ART_USB_SLOTS], tags[ART_USB_SLOTS];
    uint16_t packet;
    uint8_t state, resource, first, count;
    bool leaving, over, ready, damaged, halted;
};
struct ArtUsbDevice {
    struct ArtUsb *usb;
    struct ArtIo memory;
    uint64_t address;
    struct ArtUsbPipe pipes[ART_USB_PIPES];
    uint32_t position;          // of the next event
    uint32_t resources;         // pipes that have one
    uint32_t asked, moved;      // bytes of the data of a control transfer
    uint16_t width;             // of the memory in the controller, in bytes
    uint8_t outs, ins, state, stage, speed;
    uint8_t closing, back;      // what to report when the pipes or the data are back
    uint8_t carrier;            // pipe of these data
    uint8_t setup[8];
    bool lent, attached, asks, suspended, told, in, three, ready;
};

// Start as a device, after art_usb_start and before or after art_usb_vbus. memory is
// ART_USB_DEVICE_MEMORY bytes that start at a multiple of 4 KiB, which the controller sees
// at address. Both sides must see what the other one writes, in the order of the writes.
// True means that a host can find the device. After false call stop.
bool art_usb_device_start(struct ArtUsbDevice *device, struct ArtUsb *usb, const struct ArtIo *memory,
                             uint64_t address);

// Handle what the controller has reported and return the next event for the owner, until
// it is ART_USB_NOTHING. Each request comes back exactly once, those of one endpoint in
// their order. The kit answers SET_ADDRESS itself.
enum ArtUsbEventKind art_usb_device_take(struct ArtUsbDevice *device, struct ArtUsbEvent *event);

// Let the controller raise its interrupt while there are reports. It is off after a start.
bool art_usb_device_interrupt(struct ArtUsbDevice *device, bool on);

// Leave the bus. True means that the controller has halted and uses neither the memory nor
// any buffer. Then take returns the requests that were left, until it is ART_USB_NOTHING.
// This can take 250 ms. After false everything stays lent: call it again or use art_usb_stop.
// A new start needs all of these events, art_usb_stop and art_usb_start first.
bool art_usb_device_stop(struct ArtUsbDevice *device);

// Get everything back without asking the controller. Refused unless art_usb_stop has returned
// true or art_usb_open was called after a reset of the controller.
bool art_usb_device_release(struct ArtUsbDevice *device);

// Open an endpoint while a host is attached, such as for SET_CONFIGURATION. Close it before the
// first request or after ART_USB_ENDED. Refused for one that the controller does not have or
// cannot buffer.
bool art_usb_endpoint_open(struct ArtUsbDevice *device, const struct ArtUsbEndpoint *endpoint);
bool art_usb_endpoint_close(struct ArtUsbDevice *device, uint8_t address);

enum ArtUsbQueued { ART_USB_QUEUED, ART_USB_FULL, ART_USB_REFUSED };

// Lend the controller a buffer of less than 16 MiB until the request comes back with its tag.
// To receive, bytes is a multiple of the packet size, and a shorter packet ends the request.
// A sender that ends at a full packet can add a request without bytes. Nothing is lent unless
// the result is ART_USB_QUEUED. If it is ART_USB_FULL try again after an event of the endpoint.
// While the bus sleeps or the endpoint is halted, requests wait in the queue.
enum ArtUsbQueued art_usb_submit(struct ArtUsbDevice *device, uint8_t address, uint64_t buffer, uint32_t bytes,
                                    uint32_t tag);

// Take all requests of an endpoint back. They follow as events, then ART_USB_ENDED. Until
// then nothing else is accepted for it. During a control transfer this can wait for its end.
bool art_usb_cancel(struct ArtUsbDevice *device, uint8_t address);

// Refuse what the host sends or asks for, until it clears that. This needs an endpoint as for
// closing. Turning it off also starts over with the first data packet.
bool art_usb_halt(struct ArtUsbDevice *device, uint8_t address, bool on);

// Answer the last ART_USB_SETUP. False if the host has given up in the meantime or the answer
// does not fit. Send up to wLength bytes, receive exactly wLength bytes, or accept a request
// without data. Received data follow as an event, and accept or refuse come after it. What was
// sent comes back as an event as well. The kit pads, adds an empty packet where needed and ends
// the transfer. Only refuse can answer everything.
bool art_usb_control_send(struct ArtUsbDevice *device, uint64_t buffer, uint32_t bytes);
bool art_usb_control_receive(struct ArtUsbDevice *device, uint64_t buffer, uint32_t bytes);
bool art_usb_control_accept(struct ArtUsbDevice *device);
bool art_usb_control_refuse(struct ArtUsbDevice *device);

#ifdef __cplusplus
}
#endif
