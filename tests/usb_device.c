// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "usb.h"
#include "ArtLinks/UsbDevice.h"

static uint32_t window = 0x40000000;   // of the shared memory
static struct ArtUsbDevice device;

static struct ArtIo shared(void) { return (struct ArtIo){&window, read_block, write_block, pause_once, 1}; }

static uint64_t wide(void)
{
    const uint64_t high = number();
    return high << 32 | number();
}

static void refuses_all(struct ArtUsbDevice *d)
{
    static const struct ArtUsbEndpoint bulk = {.address = 0x81, .type = 2, .packet = 512, .burst = 1};
    struct ArtUsbEvent event;
    require(art_usb_device_take(d, &event) == ART_USB_NOTHING && !art_usb_device_interrupt(d, true));
    require(!art_usb_endpoint_open(d, &bulk) && !art_usb_endpoint_close(d, 0x81) && !art_usb_cancel(d, 0x81));
    require(art_usb_submit(d, 0x81, 0, 0, 0) == ART_USB_REFUSED && !art_usb_halt(d, 0x81, true));
    require(!art_usb_control_send(d, 0, 0) && !art_usb_control_receive(d, 0, 0));
    require(!art_usb_control_accept(d) && !art_usb_control_refuse(d));
}

// None of these may touch the hardware.
static void arguments(void)
{
    const struct ArtIo io = shared();
    refuses_all(0);
    refuses_all(&device);
    require(!art_usb_device_stop(0) && !art_usb_device_release(0));
    require(art_usb_device_stop(&device) && art_usb_device_release(&device));
    require(art_usb_device_take(&device, 0) == ART_USB_NOTHING);
    require(!art_usb_device_start(0, &usb, &io, 0) && !art_usb_device_start(&device, 0, &io, 0));
    require(!art_usb_device_start(&device, &usb, 0, 0) && !art_usb_device_start(&device, &usb, &io, 0));
    for (unsigned i = 0; i < 4; ++i) {
        const struct ArtIo bad = incomplete(i);
        require(!art_usb_device_start(&device, &usb, &bad, 0));
    }
    require(!art_usb_endpoint_open(&device, 0));
}

static struct ArtUsbEvent event;

static uint32_t device_call(char op)
{
    if (op == 'A') {
        const struct ArtIo io = shared();
        return art_usb_device_start(&device, &usb, &io, wide());
    }
    if (op == 'T') return art_usb_device_take(&device, &event);
    if (op == 'I') return art_usb_device_interrupt(&device, number());
    if (op == 'X') return art_usb_device_stop(&device);
    if (op == 'R') return art_usb_device_release(&device);
    if (op == 'E') {
        struct ArtUsbEndpoint e;
        e.address = (uint8_t)number();
        e.type = (uint8_t)number();
        e.packet = (uint16_t)number();
        e.burst = (uint8_t)number();
        e.interval = (uint8_t)number();
        return art_usb_endpoint_open(&device, &e);
    }
    if (op == 'D') return art_usb_endpoint_close(&device, (uint8_t)number());
    if (op == 'k') return art_usb_cancel(&device, (uint8_t)number());
    if (op == 'h') {
        const uint8_t address = (uint8_t)number();
        return art_usb_halt(&device, address, number());
    }
    if (op == 'q') {
        const uint8_t address = (uint8_t)number();
        const uint64_t buffer = wide();
        const uint32_t bytes = number();
        return art_usb_submit(&device, address, buffer, bytes, number());
    }
    if (op == 'i' || op == 'g') {
        const uint64_t buffer = wide();
        const uint32_t bytes = number();
        return op == 'i' ? art_usb_control_send(&device, buffer, bytes)
                         : art_usb_control_receive(&device, buffer, bytes);
    }
    if (op == 'y') return art_usb_control_accept(&device);
    if (op == 'x') return art_usb_control_refuse(&device);
    abort();
}

int main(void)
{
    arguments();
    char op;
    while (scanf(" %c", &op) == 1) {
        bool ok;
        event = (struct ArtUsbEvent){.kind = ART_USB_NOTHING};
        const uint32_t result = usb_call(op, &ok) ? ok : device_call(op);
        printf("= %x %x %x %x %x", result, event.endpoint, event.speed, event.bytes, event.tag);
        for (unsigned i = 0; i < sizeof(event.setup); ++i) printf(" %x", event.setup[i]);
        puts("");
        fflush(stdout);
    }
    return 0;
}
