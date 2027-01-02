# ArtRemote

The other processors of the SoC. It is built on ArtCore.

| File | Content |
| --- | --- |
| `Smem.c` | shared memory |
| `Ipcc.c` | signals |
| `Aoss.c` | texts to the always-on processor |
| `Smp2p.c` | single bits |
| `Pipe.c` | records in shared memory |
| `Glink.c` | named channels |
| `Message.c` | whole messages on a channel |
| `Qrtr.c` | messages between programs and the list of services |
| `Qmi.c` | header and fields of a message to a service |
| `Rpc.c` | calls into programs of the ADSP |
| `Files.c` | files for a program of the ADSP |
| `Adsp.c` | start and stop of the ADSP |

## Shared memory and signals

`kits/ArtRemote` connects the kernel with the other processors of the SoC. It builds on `Io.h` and the secure world calls of `kits/ArtCore`.

- `Smem.c` finds and adds items in the 4 MiB at `0x82700000` that all processors share. The boot firmware has to leave layout version 12 there. Other processors write to this memory, so a partition and every item header on the way are checked at each use. Adding an item takes hardware lock 3, and the word that makes the item visible is written last.
- `Ipcc.c` sends and takes signals through the interrupt controller at `0x1106000`. Its own interrupt is extended SPI `0x136`, which all signals share through a [line](core.md#shared-interrupts). A kernel without support for that range has to poll.
- `Aoss.c` sends short texts to the always-on processor through the mailbox at `0xc300000`. The answer only tells that a text was read.
- `Smp2p.c` exchanges single bits, such as ready, stop and fatal error, with one processor. `art_smp2p_poll` reads them from memory and needs no interrupt. After a restart of the other side all of its bits count as new if it speaks version 2. With version 1 it has to clear them, so poll often enough to see that.

The layouts, item numbers and the order of all writes match the `smem`, `qcom_hwspinlock`, `qcom-ipcc`, `qcom_aoss` and `smp2p` modules of Madrid `OS4.0.37.0.XEOCNXM`. Only simulated processors were used.

## ADSP

`kits/ArtRemote/Adsp.c` starts, watches and stops the processor for audio and sensors. The kernel supplies the firmware, the supply votes and the copy of each segment into reserved memory.

- `art_adsp_start` announces the start to the always-on processor, takes the votes, loads and starts the device tree of the ADSP as PAS number 36 and then the code as number 1. It waits up to 5 seconds for the ready bit. After a failure it takes every step back.
- `art_adsp_poll` takes the votes back once the firmware has its own, tries that again after a failure, and notices a crash. `art_adsp_reason` reads the text that the firmware leaves then.
- A hanging ADSP shows nothing in shared memory but raises its watchdog interrupt. The kernel passes that on with `art_adsp_watchdog`, and it counts as a crash.
- `art_adsp_stop` asks for a stop, waits up to 5 seconds and shuts both parts down. Its memory and votes stay as they are until the secure world has confirmed that. Votes that could only be taken back in part before are asked for again first. A lock that the ADSP still holds is opened.
- The ADSP is told that the main processor is awake, as the `smp2p_sleepstate` module does.

The order and the limits match the `qcom_q6v5_pas` and `qcom_q6v5` modules of the same release. All votes are taken together before the first load. The vendor module takes the rails only after the device tree was loaded. The QMI request to stop and crash dumps are not covered. No ADSP was started.

## Channels

Messages to and from another processor use GLINK version 1, two rings in shared memory with named channels inside.

- `Pipe.c` moves records. It claims items 478 and 479 and finds the ring of the other side as item 480 once that exists. A cursor outside its ring disables the pipe until it is opened again. The head moves after the data, and a signal follows.
- `Glink.c` answers the handshake, opens the channels that the kernel lists and lends receive buffers for them. It answers requests for channels that nobody listed, as the vendor driver does, but never opens them itself.
- Messages, buffers of the other side and finished transmissions are left to the owner of the channel. `art_glink_next` stops at each of these records, and the owner drops it with `art_pipe_skip`.
- An answer needs room in the ring. Without it the request stays where it is until the next call, so nothing is lost. The other side always gets a refusal when it asks for more buffers than the kernel listed.

Open a link before `art_adsp_start` and call `art_glink_start` after it. A processor that the boot firmware has started needs `running` instead, which keeps what it has written already. None of the functions may run at the same time on one link.

The items, commands and the order of all writes match the `qcom_glink_smem` and `qcom_glink` modules of the same release. Only channels that the other side opens first are supported. Only a simulated processor was used.

## Messages and services

Sensors, the modem and parts of the audio firmware are reached through QRTR, which Qualcomm also calls IPC router. Each processor is a node, each program has a port, and the processors tell each other which service is at which port.

- `Message.c` puts the parts of a message together and keeps account of the buffers that both sides have lent each other. It works for any channel. A message that breaks the rules of the channel is dropped and counted, and its buffer goes back.
- `Qrtr.c` says hello, keeps the list of services, and sends and receives messages. One struct serves one processor. Nothing calls back: `art_qrtr_next` returns what has happened, one event at a time. The header shows the loop.
- A message stays until `art_qrtr_done`, and every other event is reported once. Something that finds no room in the ring or no buffer is kept and sent later, such as a confirmation or the announcement of a service of ours. `ART_SENT_LATER` means that nothing was sent, so the caller can try again without sending a message twice.
- The fifth message to a port asks for a confirmation, and the eleventh waits for it. In the other direction the confirmation goes out when the owner has used the message. The buffer follows after that, so the other side can never wait for more confirmations than there are places for them.
- When the channel closes, the link fails or the other side says goodbye, all of its services are reported as lost, then the node. Until the last of these events nothing can be sent, so an old address never reaches a program of the next start. After a crash nobody closes the channel, so the owner passes `ART_GLINK_CLOSED` itself.

The owner supplies the memory. One message needs `ART_QRTR_RECEIVE` bytes, the largest buffer that the public device trees lend to `IPCRTR`. Give the channel buffers of that size, because the kit refuses requests for larger ones. The list needs a place for each service of the processor, also for those that nobody uses: one without a place is counted in `missed`, and the other side does not announce it again.

The packets, their types, the node number 1 for this processor and the limits of five and ten messages come from `net/qrtr` and `include/uapi/linux/qrtr.h` of Linux 6.12 and of Qualcomm's public kernel 4.19 (`android-msm-redbull-4.19-android13-qpr3`), the sizes of the buffers from the public device trees of the SM8250 and the SM7250. The modules of Xiaomi were not compared yet. Differences from both kernels:

- A packet whose type differs between its header and its content is refused. Linux uses one of them in some places and the other one elsewhere.
- A service that is announced again without a change is not reported again.
- Messages that we send have at most 8160 bytes, because Linux puts no more than 8 KiB into one record. Received ones may be longer and come in parts.
- The parts of one message have to follow each other. If another message starts in between, the first one is lost. Linux puts both together.
- Packets are not passed on from one processor to another one. Qualcomm's kernel does that for processors that have no link of their own, such as an external modem.

Only known on a running device: the node numbers, the services and how many there are, the buffers that the firmware lends, and whether it ever mixes the parts of two messages. What the services want to hear is not covered here.

`Qmi.c` reads and writes the envelope that most services use for their messages (QMI): a header of seven bytes, then fields with a number, a length and data. A message in which any length is wrong is refused. The layout comes from `drivers/soc/qcom/qmi_encdec.c` and `include/linux/soc/qcom/qmi.h` of Linux. The kits for the [sensors](sensor.md) use it.

## Calls and files

Programs of the ADSP have no file system. They read their files from the main processor, over the channel `fastrpcglink-apps-dsp`. Qualcomm calls this FastRPC. The program for the [sensors](sensor.md) does not offer any sensor before it has read its settings.

- `Rpc.c` calls a method of a program. A short message names the program, the method and a piece of memory, and what goes in and out lies there. Two calls can wait at the same time.
- `Files.c` offers a list of files of the owner, and one folder that can be changed. The ADSP cannot ask by itself: it sends a request as the answer to a call that we keep open, and the next call brings it the answer.

```text
we                                        program of the ADSP
attach with our number                 ->
take requests                          ->
keep a call open for a request         ->
we are here                            -> begins to read its files
                                       <- open this name
number of the file, and a new open call ->
                                       <- read from it ...
```

- **Only the list and the folder can be reached.** Names are compared as they are, without `..`, and an open file is one of eight numbers. The files of the list can only be read. A request to change anything outside the folder gets the error for a read-only file system.
- **What is written stays in memory.** `Folder.c` keeps the files of the folder in blocks of 508 bytes that the owner supplies. The owner adds copies before the start, for example of the calibration. The kit has no way to bring a change back to where the copies came from. Without a folder nothing can be written.
- **A file changes at once or not at all.** The program writes another file first and then gives it the name of the old one. If there is no room for the new one, the old one stays as it was. A file that is open can be neither renamed nor removed, and the program hears that it is busy.
- **A request is copied before it is used**, because the ADSP can change its own memory at any time. Every length in it is checked. A broken request gets an error, and the next one works.
- **Errors do not end it.** If the ADSP refuses a step, the kit tries it again a second later. A call without an answer is never repeated, since the ADSP may still use its memory.
- **After a crash** open both again with `art_files_open`, once the ADSP cannot use the memory any more. A late answer fits no later call. The folder keeps what was written.
- `requests`, `opened`, `missing`, `refused` and `last` tell for a log what the ADSP has asked for.

The owner supplies two pieces of memory of whole pages that the ADSP can reach. Their addresses have the number of the stream at the IOMMU in the upper half, at bit 56 on this generation. The size of the second one limits how much can be read at once. Give the channel buffers of `ART_RPC_RECEIVE` bytes.

The messages, the memory and the place of the stream number come from `drivers/misc/fastrpc.c` and `include/uapi/misc/fastrpc.h` of Linux (6.12, and the current one for this generation) and from Qualcomm's public kernel 4.19. The order of the calls, the form of the requests and the methods for files come from Qualcomm's public library [fastrpc](https://github.com/qualcomm/fastrpc) 1.0.10. [HexagonRPC](https://github.com/linux-msm/hexagonrpc) 0.5.0, which serves files to the sensors of other phones, was compared. Only facts were used, and no code.

Chosen here: eight open files, 4352 bytes for a request, so that a page can be written at once, the retry after a second, names of up to 127 bytes in the folder and no dates there. The owner can give the files of the list a date.

Not covered: several programs on the channel at the same time, the restart of a single program of the ADSP, the notice that a program has ended, lists of the files in a folder, the environment, and calls that hand over memory of other programs. A newer form of the calls for requests exists (`adsp_listener1`). Qualcomm's library falls back to the one that is used here.

Only a simulated ADSP was used. The program for sensors in the firmware of the Xiaomi 18 Pro Max has both forms. It asks for the size of a file, opens it by its whole path, reads up to 4096 bytes at a time and closes it. That was read from the official package OS4.0.37.0.XEOCNXM and is described in the [device repository](https://github.com/JohnsonGee/UniXNU-madrid/blob/main/docs/sensor-hardware.md) (Chinese).
