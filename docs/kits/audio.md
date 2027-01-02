# ArtAudio

Plays and records samples through the audio services of the ADSP (AudioReach). It is built on ArtCore and ArtRemote.

| File | Content |
| --- | --- |
| `Gpr.c` | packets on the channel `adsp_apps` |
| `Graph.c` | the commands that describe a stream |
| `Audio.c` | start, run and end of up to four streams |

## Streams

A stream is a chain of four modules in the ADSP. The kit knows these two and no other graphs.

```text
playing    shared memory -> PCM decoder -> converter -> interface
recording  interface -> converter -> PCM encoder -> shared memory
```

The converter changes the sample rate, the number of channels and the size of a sample, so the format in memory does not
have to be that of the interface. The interface can be I2S, a codec block of the chip or a serial interface with slots
(QAIF). Which one it is, its number, its slots and its clocks belong to the board.

- `art_audio_start` takes a description that stays in place. The memory of all periods is contiguous, starts at a page of
  4 KiB, is not cacheable and has nothing else in its last page. The ADSP must reach it through the IOMMU, which the
  owner sets up. The address may carry the number of the stream at the IOMMU in its upper half.
- `art_audio_next` returns what has happened, one event at a time, and never waits. Only one command is on its way at a
  time, and the streams take turns.
- `ART_AUDIO_PERIOD` hands out a period and `art_audio_give` returns it. Periods go around in order, and the owner may
  keep some of them. If it fills fewer frames than there are, the rest becomes silence. If it returns nothing, the ADSP
  has nothing to play and is silent, and the stream goes on with the next samples afterwards. So old samples are never
  played again.
- `art_audio_stop` ends a stream at any time, also during its start. Nothing but `ART_AUDIO_ENDED` comes from it after
  that. A buffer that the ADSP returns late carries the number of its run and is ignored.

## Errors

- The memory of a stream is free with `ART_AUDIO_ENDED` and not before. This means that the ADSP has confirmed the end of
  its mapping, or that the ADSP was off.
- If the ADSP refuses a command or a buffer, the stream is taken back step by step and ends with `failed`. Other streams
  play on.
- A command without an answer for 5 seconds, a refused end, or a channel that closes while a stream is in use gives
  `ART_AUDIO_BROKEN`. Nobody knows then what the ADSP does with the memory. Turn it off, call `art_audio_off` and open
  the kit again after the next start.
- Buffers that do not come back for 5 seconds end their stream.
- The services can be ready later than the channel. The kit asks once per second, 60 times at most.

## Sources

All numbers, the layout of the commands, their order and the limit of 5 seconds come from Linux:
`sound/soc/qcom/qdsp6` (`audioreach.c`, `q6apm.c`, `q6apm-dai.c`, `q6prm.c`), `include/dt-bindings/soc/qcom,gpr.h` and
`include/uapi/sound/snd_ar_tokens.h`. The 20 buffers of 512 bytes for the channel come from the public device trees of
the SM8650, the SM8750 and Kaanapali. Differences from Linux:

- Linux loads its graphs from a file with the topology. Here the two chains are fixed, and their numbers come from the
  ranges that Linux leaves to fixed graphs.
- All settings of the interface, the converter and the coder go out in one command. Linux sends one for each module.
- The commands that map memory have no zeros at their end. Linux sends 16 bytes more.
- An answer counts only if its number, sender, receiver and kind match the command.
- An interface with slots always has frames of 1 ms. Linux lets the ADSP choose another duration. The vendor forbids that in
  the tuning file of the Xiaomi 18 Pro Max (`Mi_acdb_cal.acdb` in the official package OS4.0.37.0.XEOCNXM).

Chosen here, because no source states it for this chip:

- The containers: the modules of the stream are in one for coding, the interface in one for end points, each with a stack
  of 8 KiB and a graph for low latency.
- The order of the channels: alternating in memory, one after the other between the modules.
- The number of channels of an interface with slots is the number of its slots times the number of its lines.

## Not covered

The vendor's file also sets two parameters of every interface: `0x08001B12` to the number 0 and `0x08001B13` to the numbers 2
and 0. No public source says what they mean, so they are not sent here. If an interface stays silent on a phone although
everything is accepted, try them first.

Volume, effects, calibration, compressed formats, speaker protection, echo cancellation, several programs on one output,
shared position buffers, the clocks of the codec blocks and the notice that the audio part of the ADSP has restarted on
its own. Amplifiers and codecs are chips of the board. Without calibration and protection a loudspeaker can be damaged
by loud samples, so a board must not connect one before its amplifier limits the power by itself.

Only a simulated ADSP was used. Only known on a running device: whether the firmware accepts these graphs, which modules
it contains, the largest command that it takes, how long a start takes, and the smallest period without gaps. Linux uses
periods that are a multiple of 10 ms.
