# ArtDisplay

Two screens through the display processor (DCP). It is built on ArtCore and ArtRemote.

| File | Content |
| --- | --- |
| `Display.c` | turns screens on and off, shows pictures, passes on what the firmware asks for |
| `Panel.c` | describes a panel and stores its commands |
| `Hfi.c` | writes and reads the messages |
| `Link.c`, `Ring.c` | queues in shared memory and the two signals |
| `Dcp.c` | watches, stops and starts the DCP |

On this chip the kernel programs neither the DPU nor the DSI controllers, their PHYs or the display clocks. The firmware of the DCP does all of that. The boot loader loads and starts it before the kernel, and the kernel asks it with messages that Qualcomm calls HFI. Without that firmware only the picture of the boot loader stays on the screen.

## Who does what

| Step | Command | Done by |
| --- | --- | --- |
| Say what there is: screens, layers, versions | `INIT` | firmware |
| Describe a panel with its timing, compression and commands | `PANEL_INIT_*` | firmware |
| DSI controller, PHY, PLL and display clocks | with `SET_MODE` and `ENABLE` | firmware |
| Commands to a panel | with `ENABLE`, `DISABLE` and a mode, from the memory of `ArtPanelMemory` | firmware |
| Turn a screen on and off | `ENABLE`, `POST_ENABLE`, `DISABLE`, `POST_DISABLE` | firmware |
| Show a picture | `SET_PROPERTY`, then `FRAME_TRIGGER` | firmware |
| Say when a picture was started and finished, and when a panel is dead | events | firmware |
| Panel supplies, reset pin, supplies of the DSI blocks | `POWER_CONTROL` from the firmware | kernel, in `supply` |
| Bandwidth and display rails | `CALLBACK_RESOURCE_VOTE` from the firmware | kernel, in `vote` |
| Load, start and stop the firmware | calls into the secure world, PAS 64 and then 63 | kernel, in `Dcp.c` |
| Memory of the queues, pictures and commands, and their SMMU mappings | none | kernel |

So a test frame always needs the firmware. Only the last four rows work without it.

## Order

1. `art_dcp_open` takes the DCP over as it is. `art_link_open` and `art_link_connect` show it the queues. That works once for each start of the DCP.
2. `art_displays_open` asks what there is. `art_display_describe` describes each panel. The firmware does not answer a description, so a mistake in it shows up when the screen is turned on.
3. `art_display_on`, `art_display_show` and `art_display_wait` show pictures. At most two are on their way. The memory of a picture is free once a later one is finished or the screen is off.
4. `art_display_off` turns the screen off. With all screens off, `art_link_rest` lets the DCP turn its clock off.

Call `art_displays_poll` when signal 6 of `ART_CLIENT_DCP` arrives. It also passes on votes and supplies.

## When something goes wrong

| What | Limit | Result |
| --- | --- | --- |
| No answer to a signal while connecting or waking up | 10 s | the link is lost, stop the DCP |
| No answer to a command | 2 s | `UNKNOWN`, that screen is lost. The other one goes on. `art_display_off` may bring it back. |
| A refused command while turning on | | `REFUSED`, and the screen is off again |
| A picture that is not finished | chosen by the caller, the vendor driver takes 84 ms | turn the screen off |
| A dead panel | | `REFUSED` for the next picture. Turn it off and on. |
| A ring or a message that makes no sense | | the link is lost, or the message is counted in `damaged` |
| Crash, watchdog or no answer to `art_dcp_ping` | 5 s for the ping | `art_dcp_stop`, then `art_dcp_start`, and everything from step 1 again |

Memory that the DCP knows stays with it until `art_dcp_stop` returns true. The display hardware is not part of that: it may go on reading the last picture until the next start has shown another one or the display lost its supplies.

## Facts

- Signals in both directions are number 5 (power) and 6 (queue) of client 13. Bits go through items 616 and 617 of host 22 with signal 2.
- The queue memory is at `0x84000000` in the address space of the DCP, its SMMU stream is `0x15a3`. Four registers at `0x9c61000` tell the DCP where the queues are. They have no clock before its first answer.
- Each of the four queues has one split ring of virtio for each direction, with 32, 32, 64 and 16 entries. All messages to the DCP use the third queue.
- The watchdog of the DCP is SPI 295. The display hardware uses SMMU streams `0x400` and `0x402`.
- Each command of a panel has a record of 28 bytes. Both lie in one piece of memory that the DCP and the display hardware see at addresses of their own, with at least 4 KiB behind them for the firmware.

They come from the public GPL sources of the display drivers for this chip ([OnePlusOSS/android_kernel_modules_and_devicetree_oneplus_sm8975](https://github.com/OnePlusOSS/android_kernel_modules_and_devicetree_oneplus_sm8975) at `b1a6ffbf`, `mm-drivers/hfi_core` and `display-drivers/msm`). The signals, streams and addresses were compared with the device tree of Madrid `OS4.0.37.0.XEOCNXM`. The firmware itself was not read.

Differences from the vendor driver:

- It waits once for 10 seconds and not up to six times.
- The link stays awake after it was connected. The vendor driver turns the clock off and on again.
- A third picture is refused and does not wait in a queue.
- A missing answer marks the screen as lost. The vendor driver goes on with the next command.
- The first picture takes every layer of the boot loader away and stops the repetition by itself.
- No cursor, scaling, colour correction, self refresh, variable refresh rate, panel checks or second brightness path. Brightness is not covered yet.

## Only known on a running device

- what the boot loader leaves: whether the DCP still waits for its first connection, which screens are on and with which layers,
- the numbers of the screens and layers that the firmware reports, and whether their order is the one of the DSI controllers,
- whether `supply` has to be finished before the firmware goes on. It gets no answer.
- whether the bandwidth and the clock with five percent more are enough,
- whether the display hardware goes on reading after the DCP was stopped.

Only a simulated firmware was used. `tests/display.py` is written from the same facts, so it cannot show that one of them is wrong.
