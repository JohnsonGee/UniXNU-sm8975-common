# ArtSensor

Finds the sensors behind the ADSP and reads their samples. It is built on ArtRemote.

| File | Content |
| --- | --- |
| `Sensor.c` | finding sensors, turning them on and off, samples |
| `Fields.c` | reading Protocol Buffers, floating point numbers as integers |

The ADSP drives the sensors itself and offers all of them through one service, number 400 of its
[list](remote.md#messages-and-services). The messages have an envelope (QMI) and a content in the format of Protocol
Buffers.

## Use

The owner names the types that it wants, such as `accel`, `gyro`, `ambient_light` and `proximity`, and carries the messages.
The kit does no more than one thing at a time and never waits.

```text
connected -> find the default sensor of each type -> its description -> turn on -> samples
                       ^ may come much later                                ^ art_sensors_set
```

- A type without a sensor is not an error. The service tells about one that appears later.
- Some types have sensors but no default one, such as the light sensor of a second screen. `art_sensors_any` takes the first
  sensor of such a type.
- `art_sensors_set` works at any time. What is wanted stays wanted when the service goes away and comes back.
- There are two kinds of sensors. `ART_SENSOR_STEADY` sends samples at a rate. `ART_SENSOR_CHANGE` sends its state when it is
  turned on and after each change. The sensor says in its description which one it is.
- A request without an answer or without an effect is repeated every 5 seconds for as long as it is needed.
- After `art_sensors_set` with 0 no sample is handed out any more. One that is turned on again is always turned off first, so
  that a sensor for changes tells its state again.

## Samples

- **Values** are whole numbers, millionths of the unit: m/s² for acceleration, rad/s for rotation, lux for light. Proximity has
  1000000 for near or 0, then a raw number.
- **All or nothing.** If a message has more samples than there is room for, `ART_SENSOR_FULL` is returned and nothing has
  changed. The same message can be passed again. A message that is broken anywhere is refused as a whole.
- **Time** only moves on, also over a restart of the ADSP. A measurement that is not newer than the last one is dropped and
  counted in `old`. A state is never dropped, because nobody would repeat it. It gets the time of the last one instead.
- **One identifier, one sensor.** An identifier that belongs to another sensor, appears twice in a list or is the one of the
  finder itself is refused and counted.
- **Quality** 0 means that the sample is not valid, for example while the sensor starts. This includes values that are no
  numbers.

## Sources

- The steps, the names of types and fields, the units, the order of the values, the ranges of message numbers and the meaning
  of the description come from Qualcomm's public documentation:
  [messages](https://dragonwingdocs.qualcomm.com/Technologies/Sensors/sensors-guide/topic/qcs6490/sensor_api_messages.md),
  [client](https://docs.qualcomm.com/bundle/publicresource/80-P9361-100/topics/client.md) and
  [physical sensors](https://docs.qualcomm.com/bundle/publicresource/80-P9361-100/topics/driver.md).
- It does not give the numbers of messages and fields. They come from [libssc](https://codeberg.org/DylanVanAssche/libssc) 0.4.4,
  which found them on phones with older chips, and the envelope and the number of the service from `qmi-service-ssc.json` and
  `qmi-enums.h` of [libqmi](https://gitlab.freedesktop.org/mobile-broadband/libqmi). Only these facts were used, and no code.
- That the error in an answer is zero for success follows from the use in Android's public
  [CHRE](https://android.googlesource.com/platform/system/chre/+/refs/heads/main/platform/slpi/see/sns_qmi_client.c).
- The numbers and fields agree with the definitions that are compiled into `libsnsapi.so`, `libsensinghubapi-c.so` and
  `libsensinghubapi-prop-c.so` of the official package OS4.0.37.0.XEOCNXM for the Xiaomi 18 Pro Max. The number and the codes
  of an error come from there. That phone has no files in `sensors/proto`, and its proximity sensors use the standard messages.

The requests and answers were compared once with the message definitions of libssc through the Protocol Buffers library of
Google. This included the message that libssc found for the proximity sensor of a Xiaomi phone. It has the layout of any other
sample, with 1 for near in the first value, and works without special treatment.

Chosen here: the 5 seconds, and that a sample of a state keeps the later time.

## Not covered

Several sensors of one type at the same time, batches that wait in the ADSP (129), changes of the calibration (1022), self tests,
sensors that report once, the rate that a sensor chose (133, the setting 768 has it too), proximity at a fixed rate (1031), and
the other processors that can offer sensors. An error message of a sensor (130) is kept for the owner. The request is repeated
anyway.

**The ADSP needs files.** On other phones with this service the ADSP reads the settings of its sensors through a second service
(FastRPC), which a program of the main processor offers. Without it the list of sensors stays empty. The software of the
Xiaomi 18 Pro Max does the same, over the channel `fastrpcglink-apps-dsp`. [Files.c](remote.md#calls-and-files) offers such
files, and the owner brings them. The device repository lists [which files it reads](https://github.com/JohnsonGee/UniXNU-madrid/blob/main/docs/sensor-hardware.md) (Chinese).

Only a simulated ADSP was used. Only known on a running device: which sensors there are and which one is the default.
