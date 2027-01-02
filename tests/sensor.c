// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include <inttypes.h>
#include <string.h>
#include "bridge.h"
#include "ArtRemote/Qmi.h"
#include "ArtSensor/Fields.h"
#include "ArtSensor/Sensor.h"

static uint64_t wide(void)
{
    uint64_t v;
    if (scanf("%" SCNx64, &v) != 1) abort();
    return v;
}

// Memory of exactly this size, so that the sanitizer sees every access behind it
static uint8_t *bytes(uint32_t count)
{
    uint8_t *const data = malloc(count ? count : 1);
    if (!data) abort();
    for (uint32_t i = 0; i < count; ++i) data[i] = (uint8_t)number();
    return data;
}

static void text(const char *c)
{
    for (; *c; ++c) printf(" %x", *c);
    printf(" 0");
}

int main(void)
{
    static struct ArtSensors sensors, blank;
    char types[ART_SENSORS + 1][64];
    const char *names[ART_SENSORS + 1];
    char op;
    (void)bridge;
    (void)incomplete;
    while (scanf(" %c", &op) == 1) {
        if (op == 'o') {  // types, each as long as needed with a zero
            const uint32_t count = number(), given = number();
            for (uint32_t i = 0; i < given; ++i) {
                char *to = types[i];
                while ((*to = (char)number())) ++to;
                names[i] = types[i];
            }
            sensors = blank;
            printf("= %x", art_sensors_open(&sensors, names, count));
        } else if (op == 'c') {
            art_sensors_connect(&sensors);
            printf("=");
        } else if (op == 'd') {
            art_sensors_disconnect(&sensors);
            printf("=");
        } else if (op == 's') {
            const uint32_t sensor = number();
            printf("= %x", art_sensors_set(&sensors, sensor, number()));
        } else if (op == 'a') {
            printf("= %x", art_sensors_any(&sensors, number()));
        } else if (op == 'w') {
            uint8_t *const message = malloc(ART_SENSOR_MESSAGE);
            const uint32_t length = art_sensors_write(&sensors, wide(), message);
            printf("=");
            for (uint32_t i = 0; i < length; ++i) printf(" %x", message[i]);
            free(message);
        } else if (op == 'x') {
            art_sensors_sent(&sensors, wide());
            printf("=");
        } else if (op == 'r') {  // time, room, message
            const uint64_t now = wide();
            const uint32_t room = number(), length = number();
            uint8_t *const message = bytes(length);
            struct ArtSample *const samples = malloc(room ? room*sizeof(*samples) : 1);
            struct ArtSensorItem item;
            printf("= %x", art_sensors_read(&sensors, now, message, length, samples, room, &item));
            printf(" %x %x", item.sensor, item.count);
            for (uint32_t i = 0; i < item.count && i < room; ++i) {
                printf(" %" PRIx64 " %x %x", samples[i].ticks, samples[i].count, samples[i].quality);
                for (uint32_t k = 0; k < ART_SENSOR_VALUES; ++k) printf(" %" PRIx64, (uint64_t)samples[i].values[k]);
            }
            free(samples);
            free(message);
        } else if (op == 'i') {
            const struct ArtSensor *const p = &sensors.sensors[number()];
            printf("= %x %x %x %x %x %x %x %x %x %x", p->ready, p->running, p->stream, p->rate, p->top, p->hardware,
                   p->refused, p->old, p->errors, p->error);
            text(p->name);
            text(p->vendor);
        } else if (op == 'e') {
            printf("= %x %x", sensors.refused, sensors.strays);
        } else if (op == 'f') {
            int64_t value = 0;
            const bool ok = art_float_read(number(), &value);
            printf("= %x %" PRIx64, ok, (uint64_t)value);
        } else if (op == 'g') {
            printf("= %x", art_float_write(number()));
        } else if (op == 'n') {  // every missing argument
            uint8_t message[ART_SENSOR_MESSAGE] = {0};
            struct ArtSensorItem item;
            struct ArtQmi qmi;
            uint32_t length;
            const char *const none = NULL;
            require(!art_sensors_open(NULL, names, 1) && !art_sensors_open(&sensors, NULL, 1));
            require(!art_sensors_open(&sensors, &none, 1));
            art_sensors_connect(NULL);
            art_sensors_disconnect(NULL);
            art_sensors_sent(NULL, 0);
            require(!art_sensors_set(NULL, 0, 1) && !art_sensors_any(NULL, 0));
            require(!art_sensors_write(NULL, 0, message) && !art_sensors_write(&sensors, 0, NULL));
            require(!art_sensors_read(NULL, 0, message, 7, NULL, 0, &item));
            require(!art_sensors_read(&sensors, 0, message, 7, NULL, 1, &item));
            require(!art_sensors_read(&sensors, 0, message, 7, NULL, 0, NULL));
            require(!art_sensors_read(&sensors, 0, NULL, 7, NULL, 0, &item));
            require(!art_qmi_read(message, 7, NULL) && !art_qmi_field(NULL, 1, &length));
            require(art_qmi_read(message, 7, &qmi) && !art_qmi_field(&qmi, 1, NULL) && !art_qmi_accepted(&qmi));
            printf("=");
        } else {
            abort();
        }
        puts("");
        fflush(stdout);
    }
    return 0;
}
