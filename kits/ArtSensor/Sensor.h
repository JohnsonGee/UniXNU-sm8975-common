// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Finds sensors behind the ADSP, turns them on and off and reads their samples. One struct
// serves one connection with the service for sensors. Nothing here waits or sends: the
// owner carries the messages through ArtRemote/Qrtr.h.
//
//     art_sensors_connect(&sensors);                       // each time the service appears
//     while ((bytes = art_sensors_write(&sensors, now_ms, message)) && send(message, bytes) == ART_SENT)
//         art_sensors_sent(&sensors, now_ms);              // after each message and every second
//     event = art_sensors_read(&sensors, now_ms, message, bytes, samples, room, &item);
#pragma once
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
    ART_SENSOR_SERVICE = 400,  // number of the service
    ART_SENSORS = 8,
    ART_SENSOR_VALUES = 4,     // of a sample that are kept
    ART_SENSOR_TYPE = 32,      // longest name of a type
    ART_SENSOR_TEXT = 32,      // with the zero at the end
    ART_SENSOR_MESSAGE = 104,  // longest message that we send
    ART_SENSOR_HERTZ = 19200000
};

enum ArtSensorStream {
    ART_SENSOR_STEADY,  // samples at the chosen rate
    ART_SENSOR_CHANGE,  // the state at the start, then each change
    ART_SENSOR_ONCE     // cannot be used here
};

struct ArtSample {
    uint64_t ticks;  // when it was measured, of the counter with ART_SENSOR_HERTZ
    // Millionths of the unit of the sensor: m/s^2, rad/s or lux. Proximity has 1 if something
    // is near, then a raw number.
    int64_t values[ART_SENSOR_VALUES];
    uint32_t count;    // of values
    uint32_t quality;  // 0 if the sample is not valid, up to 3
};

// The owner may read the first part.
struct ArtSensor {
    bool ready;            // described and available
    bool running;
    uint32_t stream;       // enum ArtSensorStream
    uint32_t rate, top;    // in thousandths of a hertz: in use, and the highest one. 0 if not known
    uint32_t hardware;     // tells sensors of one type apart
    char name[ART_SENSOR_TEXT], vendor[ART_SENSOR_TEXT];
    uint32_t refused;      // identifiers that belong to something else
    uint32_t old;          // samples that were older than the one before
    uint32_t errors;       // times that the sensor reported one, and the last one: 1 failed,
    uint32_t error;        // 2 not supported, 3 wrong type, 4 wrong state, 5 wrong value,
                           // 6 not available, 7 not allowed

    // Private
    const char *type;
    uint64_t id[2], on[2];  // the sensor, and the one that we have turned on
    bool any, looked, known, described, used, off;
    uint32_t wanted, set;   // rates: of the owner, and the last one that the sensor got
    uint32_t asked;
    uint64_t again, last;
};

// Start with zeros and never move it.
struct ArtSensors {
    struct ArtSensor sensors[ART_SENSORS];
    uint32_t count;
    uint32_t refused, strays;  // messages that made no sense, or that nobody waited for

    // Private
    bool connected, waiting;
    uint16_t number;
    uint32_t turn, step, next;
    uint64_t limit;
};

enum ArtSensorEvent {
    ART_SENSOR_NOTHING,  // nothing that matters to the owner
    ART_SENSOR_CHANGED,  // what the owner may read of this sensor may be new
    ART_SENSOR_SAMPLES,  // the same, and there are count samples in the order of their time
    ART_SENSOR_FULL      // there was no room for all of them and nothing was used. Pass it again.
};

struct ArtSensorItem {
    uint32_t sensor, count;
};

// types are the names that the sensors themselves give, such as "accel", "gyro",
// "ambient_light" and "proximity". The default sensor of each type is used. Every name is
// there once and stays in place. Nothing is sent before art_sensors_connect.
bool art_sensors_open(struct ArtSensors *sensors, const char *const *types, uint32_t count);

// Take any sensor of this type. Without this one that is not the default is never found. The first
// one that is found stays as long as it is available. Call this before art_sensors_connect.
bool art_sensors_any(struct ArtSensors *sensors, uint32_t sensor);

// A new connection begins. All sensors have to be found again, and those that are wanted
// start again without another call. Their time only moves on.
void art_sensors_connect(struct ArtSensors *sensors);

// The service is gone.
void art_sensors_disconnect(struct ArtSensors *sensors);

// Turn a sensor on with a rate in thousandths of a hertz, change its rate, or turn it off with
// 0. This works at any time, also before it was found. A sensor for changes ignores the rate.
// No sample comes after it was turned off, and one that is turned on again tells its state.
bool art_sensors_set(struct ArtSensors *sensors, uint32_t sensor, uint32_t rate);

// The next message for the service. Returns its length, or 0 if there is nothing to do.
// Without a call to art_sensors_sent the same message comes again.
uint32_t art_sensors_write(struct ArtSensors *sensors, uint64_t now_ms, uint8_t message[ART_SENSOR_MESSAGE]);
void art_sensors_sent(struct ArtSensors *sensors, uint64_t now_ms);

// Use a message of the service. It is taken as a whole or not at all.
enum ArtSensorEvent art_sensors_read(struct ArtSensors *sensors, uint64_t now_ms, const void *message, uint32_t bytes,
                                     struct ArtSample *samples, uint32_t room, struct ArtSensorItem *item);

#ifdef __cplusplus
}
#endif
