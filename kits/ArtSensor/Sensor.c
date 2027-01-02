// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include <stddef.h>
#include "ArtRemote/Qmi.h"
#include "ArtSensor/Fields.h"
#include "ArtSensor/Sensor.h"

// Messages of the service. Its reports carry what the sensors say.
enum { ASK = 0x20, REPORT = 0x21, LARGE_REPORT = 0x22 };
enum { ASK_DATA = 1, ASK_LARGE = 0x10, ANSWER_ERROR = 0x11, REPORT_DATA = 2 };  // and their fields

// What a sensor is asked for and what it says. The numbers from 512 on differ between the
// one that finds the others and the rest.
enum { DESCRIBE_IT = 1, TURN_OFF = 10, FIND = 512, TURN_ON = 513, TELL_CHANGES = 514 };
enum { DESCRIPTION = 128, PROBLEM = 130, FOUND = 768, SETTING = 768, NEAR = 769, SAMPLE = 1025 };
static const uint64_t finder[2] = {UINT64_C(0xabababababababab), UINT64_C(0xabababababababab)};

// The parts of a description that are used
enum { NAME = 0, VENDOR = 1, TYPE = 2, AVAILABLE = 3, RATES = 6, STREAM = 16, HARDWARE = 18 };

enum { NOTHING, LOOK, DESCRIBE, START, STOP };
enum { PATIENCE = 5000 };  // ms for an answer, and until something without effect is repeated

static struct ArtFields inside(const struct ArtField *field)
{
    return art_fields(field->data, field->bytes);
}

static bool is(const struct ArtField *field, uint32_t number, uint32_t kind)
{
    return field->number == number && field->kind == kind;
}

static bool same(const uint64_t a[2], const uint64_t b[2])
{
    return a[0] == b[0] && a[1] == b[1];
}

// Texts may or may not end with a zero.
static bool equal(const struct ArtField *field, const char *text)
{
    uint32_t i = 0;
    for (; i < field->bytes && field->data[i]; ++i) if (text[i] != (char)field->data[i]) return false;
    return !text[i];
}

static void copy(char to[ART_SENSOR_TEXT], const struct ArtField *field)
{
    uint32_t i = 0;
    for (; i < ART_SENSOR_TEXT - 1 && i < field->bytes && field->data[i]; ++i) to[i] = (char)field->data[i];
    to[i] = 0;
}

bool art_sensors_open(struct ArtSensors *s, const char *const *types, uint32_t count)
{
    if (!s || !types || !count || count > ART_SENSORS) return false;
    for (uint32_t i = 0; i < count; ++i) {
        uint32_t size = 0;
        if (!types[i]) return false;
        while (size <= ART_SENSOR_TYPE && types[i][size]) ++size;
        if (!size || size > ART_SENSOR_TYPE) return false;
        for (uint32_t k = 0; k < i; ++k) {
            uint32_t at = 0;
            while (types[i][at] && types[i][at] == types[k][at]) ++at;
            if (types[i][at] == types[k][at]) return false;
        }
    }
    for (uint32_t i = 0; i < count; ++i) {
        s->sensors[i].type = types[i];
        s->sensors[i].any = false;
    }
    s->count = count;
    art_sensors_disconnect(s);
    return true;
}

bool art_sensors_any(struct ArtSensors *s, uint32_t sensor)
{
    if (!s || sensor >= s->count || s->connected) return false;
    s->sensors[sensor].any = true;
    return true;
}

static void quiet(struct ArtSensor *p)
{
    p->running = false;
    p->rate = 0;
}

// The service has forgotten what was turned on.
static void forget(struct ArtSensor *p)
{
    quiet(p);
    p->ready = p->known = p->described = p->used = p->off = false;
    p->set = 0;
    p->asked = NOTHING;
}

void art_sensors_disconnect(struct ArtSensors *s)
{
    if (!s) return;
    s->connected = s->waiting = false;
    s->step = NOTHING;
    for (uint32_t i = 0; i < s->count; ++i) {
        forget(&s->sensors[i]);
        s->sensors[i].looked = false;
    }
}

void art_sensors_connect(struct ArtSensors *s)
{
    if (!s) return;
    art_sensors_disconnect(s);
    s->connected = true;
}

bool art_sensors_set(struct ArtSensors *s, uint32_t sensor, uint32_t rate)
{
    if (!s || sensor >= s->count) return false;
    struct ArtSensor *const p = &s->sensors[sensor];
    if (p->wanted == rate) return true;
    p->wanted = rate;
    if (p->asked == START) p->asked = NOTHING;
    if (!rate) {
        p->off = p->used;
        quiet(p);
    }
    return true;
}

// What a sensor needs next. After a request it gets some time to show an effect.
static uint32_t due(const struct ArtSensor *p, uint64_t now)
{
    uint32_t step = NOTHING;
    const bool set = p->set && (p->set == p->wanted || p->stream == ART_SENSOR_CHANGE);
    if (p->off) step = STOP;
    else if (!p->known) step = p->looked ? NOTHING : LOOK;
    else if (!p->described) step = DESCRIBE;
    else if (p->ready && p->wanted && p->stream < ART_SENSOR_ONCE && !(set && p->running)) step = START;
    return step == p->asked && now < p->again ? NOTHING : step;
}

static uint8_t *number(uint8_t *to, uint64_t value, uint32_t bytes)
{
    while (bytes--) {
        *to++ = (uint8_t)value;
        value >>= 8;
    }
    return to;
}

// Every length is below 128, so one byte is enough for it.
static uint32_t build(const struct ArtSensor *p, uint32_t step, uint16_t count, uint8_t *const message)
{
    const uint64_t *const id = step == LOOK ? finder : step == STOP ? p->on : p->id;
    const bool changes = p->stream == ART_SENSOR_CHANGE;
    uint32_t what = TURN_OFF, text = 0, bytes = 0;
    if (step == LOOK) {
        what = FIND;
        while (p->type[text]) ++text;
        bytes = text + 6;
    } else if (step == DESCRIBE) {
        what = DESCRIBE_IT;
        bytes = 2;
    } else if (step == START) {
        what = changes ? TELL_CHANGES : TURN_ON;
        bytes = changes ? 0 : 5;
    }
    const uint32_t inner = bytes ? bytes + 2 : 0, all = 33 + inner;
    uint8_t *to = art_qmi_request(message, count, ASK, (uint16_t)(2*ART_QMI_FIELD + 2 + all + 1));
    to = art_qmi_begin(to, ASK_DATA, (uint16_t)(2 + all));
    to = number(to, all, 2);
    to = number(to, 0x09120a, 3);
    to = number(to, id[0], 8);
    *to++ = 0x11;
    to = number(to, id[1], 8);
    *to++ = 0x15;
    to = number(to, what, 4);
    to = number(to, 0x00100108041a, 6);  // we are the main processor, and samples may wake it
    *to++ = 0x22;
    *to++ = (uint8_t)inner;
    if (bytes) {
        *to++ = 0x12;
        *to++ = (uint8_t)bytes;
    }
    if (step == LOOK) {
        *to++ = 0x0a;
        *to++ = (uint8_t)text;
        for (uint32_t i = 0; i < text; ++i) *to++ = (uint8_t)p->type[i];
        to = number(to, 0x180110, 3);    // tell about later ones
        *to++ = !p->any;                 // and only about the default sensor
    } else if (step == DESCRIBE) {
        to = number(to, 0x0110, 2);      // and about changes
    } else if (bytes) {
        *to++ = 0x0d;
        to = number(to, art_float_write(p->wanted), 4);
    }
    to = art_qmi_begin(to, ASK_LARGE, 1);
    *to++ = 1;
    return (uint32_t)(to - message);
}

uint32_t art_sensors_write(struct ArtSensors *s, uint64_t now, uint8_t message[ART_SENSOR_MESSAGE])
{
    if (!s || !message || !s->connected) return 0;
    if (s->waiting) {
        if (now < s->limit) return 0;
        s->waiting = false;
        s->sensors[s->turn].asked = NOTHING;
    }
    s->step = NOTHING;
    for (uint32_t i = 1; i <= s->count; ++i) {
        s->next = (s->turn + i) % s->count;
        s->step = due(&s->sensors[s->next], now);
        if (s->step) return build(&s->sensors[s->next], s->step, (uint16_t)(s->number + 1), message);
    }
    return 0;
}

void art_sensors_sent(struct ArtSensors *s, uint64_t now)
{
    if (!s || s->waiting || !s->step) return;
    struct ArtSensor *const p = &s->sensors[s->next];
    s->turn = s->next;
    ++s->number;
    s->waiting = true;
    s->limit = p->again = now + PATIENCE;
    p->asked = s->step;
    if (s->step != START) return;
    p->on[0] = p->id[0];
    p->on[1] = p->id[1];
    p->used = true;
    p->set = p->wanted;
}

static void answered(struct ArtSensors *s, uint64_t now, const struct ArtQmi *qmi)
{
    if (!s->waiting || qmi->number != s->number) {
        ++s->strays;
        return;
    }
    struct ArtSensor *const p = &s->sensors[s->turn];
    uint32_t bytes;
    const uint8_t *const error = art_qmi_field(qmi, ANSWER_ERROR, &bytes);
    const bool good = art_qmi_accepted(qmi) &&
                      (!error || (bytes == 4 && !(error[0] | error[1] | error[2] | error[3])));
    s->waiting = false;
    p->again = now + PATIENCE;
    if (s->step == LOOK) p->looked = good;
    if (s->step == START && !good) p->set = 0;
    if (s->step == STOP && p->off) {  // a sensor that refuses this is not there any more
        p->used = p->off = false;
        p->set = 0;
        p->asked = NOTHING;
    }
    s->step = NOTHING;
}

struct Event {
    uint32_t what;
    uint64_t ticks;
    const uint8_t *data;
    uint32_t bytes;
};

static bool identifier(const struct ArtField *field, uint64_t id[2])
{
    struct ArtFields all = inside(field);
    struct ArtField part;
    uint32_t seen = 0;
    while (art_field_next(&all, &part)) {
        if (part.number > 2 || part.kind != ART_FIELD_64) continue;
        id[part.number - 1] = part.value;
        seen |= part.number;
    }
    return !all.wrong && seen == 3;
}

static bool event(const struct ArtField *field, struct Event *e)
{
    struct ArtFields all = inside(field);
    struct ArtField part;
    uint32_t seen = 0;
    while (art_field_next(&all, &part)) {
        if (is(&part, 1, ART_FIELD_32)) e->what = (uint32_t)part.value;
        else if (is(&part, 2, ART_FIELD_64)) e->ticks = part.value;
        else if (is(&part, 3, ART_FIELD_BYTES)) {
            e->data = part.data;
            e->bytes = part.bytes;
        } else continue;
        seen |= 1u << part.number;
    }
    return !all.wrong && seen == 14;
}

static bool next(struct ArtFields *report, struct Event *e)
{
    struct ArtField field;
    while (art_field_next(report, &field)) {
        if (!is(&field, 2, ART_FIELD_BYTES)) continue;
        report->wrong = !event(&field, e);
        return !report->wrong;
    }
    return false;
}

static void keep(struct ArtSample *sample, uint32_t bits)
{
    int64_t value;
    if (sample->count == ART_SENSOR_VALUES) return;
    if (!art_float_read(bits, &value)) {
        value = 0;
        sample->quality = UINT32_MAX;
    }
    sample->values[sample->count++] = value;
}

static bool measure(const struct Event *e, struct ArtSample *sample)
{
    struct ArtFields all = art_fields(e->data, e->bytes);
    struct ArtField field;
    uint32_t quality = 0;
    sample->ticks = e->ticks;
    sample->count = sample->quality = 0;
    for (uint32_t i = 0; i < ART_SENSOR_VALUES; ++i) sample->values[i] = 0;
    while (art_field_next(&all, &field)) {
        if (e->what == NEAR) {
            if (field.kind != ART_FIELD_NUMBER) continue;
            if (field.number == 1) sample->values[0] = field.value ? 1000000 : 0;
            if (field.number == 2) sample->values[1] = (int64_t)(uint32_t)field.value*1000000;
            if (field.number <= 2) sample->count = 2;
            if (field.number == 3) quality = (uint32_t)field.value;
        } else if (is(&field, 1, ART_FIELD_32)) {
            keep(sample, (uint32_t)field.value);
        } else if (is(&field, 1, ART_FIELD_BYTES)) {
            if (field.bytes % 4) return false;
            for (const uint8_t *at = field.data; at < field.data + field.bytes; at += 4)
                keep(sample, at[0] | (uint32_t)at[1] << 8 | (uint32_t)at[2] << 16 | (uint32_t)at[3] << 24);
        } else if (is(&field, 2, ART_FIELD_NUMBER)) {
            quality = (uint32_t)field.value;
        }
    }
    sample->quality = sample->quality ? 0 : quality;  // something was no number
    return !all.wrong && sample->count;
}

static void trait(struct ArtSensor *to, uint64_t what, const struct ArtField *value)
{
    int64_t rate;
    if (what == NAME && is(value, 2, ART_FIELD_BYTES)) copy(to->name, value);
    if (what == VENDOR && is(value, 2, ART_FIELD_BYTES)) copy(to->vendor, value);
    if (what == AVAILABLE && is(value, 5, ART_FIELD_NUMBER)) to->ready = value->value;
    if (what == STREAM && is(value, 4, ART_FIELD_64)) to->stream = (uint32_t)value->value;
    if (what == HARDWARE && is(value, 4, ART_FIELD_64)) to->hardware = (uint32_t)value->value;
    if (what == RATES && is(value, 3, ART_FIELD_32) && art_float_read((uint32_t)value->value, &rate) &&
        rate > 0 && rate/1000 <= UINT32_MAX && rate/1000 > to->top) to->top = (uint32_t)(rate/1000);
}

// A description is a list of traits, each with a number and a list of values. Without a
// sensor to fill in this only checks it.
static bool describe(const struct Event *e, const char *type, struct ArtSensor *to)
{
    struct ArtFields all = art_fields(e->data, e->bytes);
    struct ArtField field, part, entry, value;
    while (art_field_next(&all, &field)) {
        if (!is(&field, 1, ART_FIELD_BYTES)) continue;
        struct ArtFields parts = inside(&field);
        uint64_t what = UINT64_MAX;
        while (art_field_next(&parts, &part)) {
            if (is(&part, 1, ART_FIELD_NUMBER)) what = part.value;
            if (!is(&part, 2, ART_FIELD_BYTES)) continue;
            struct ArtFields entries = inside(&part);
            while (art_field_next(&entries, &entry)) {
                if (!is(&entry, 1, ART_FIELD_BYTES)) continue;
                struct ArtFields values = inside(&entry);
                while (art_field_next(&values, &value)) {
                    if (what == TYPE && is(&value, 2, ART_FIELD_BYTES) && !equal(&value, type)) return false;
                    if (to) trait(to, what, &value);
                }
                if (values.wrong) return false;
            }
            if (entries.wrong) return false;
        }
        if (parts.wrong) return false;
    }
    return !all.wrong;
}

static bool setting(const struct Event *e, struct ArtSensor *to)
{
    struct ArtFields all = art_fields(e->data, e->bytes);
    struct ArtField field;
    int64_t rate;
    while (art_field_next(&all, &field))
        if (to && is(&field, 1, ART_FIELD_32) && art_float_read((uint32_t)field.value, &rate) && rate >= 0 &&
            rate/1000 <= UINT32_MAX) to->rate = (uint32_t)(rate/1000);
    return !all.wrong;
}

static bool problem(const struct Event *e, struct ArtSensor *to)
{
    struct ArtFields all = art_fields(e->data, e->bytes);
    struct ArtField field;
    if (to) {
        ++to->errors;
        to->error = 0;
    }
    while (art_field_next(&all, &field))
        if (to && is(&field, 1, ART_FIELD_NUMBER)) to->error = (uint32_t)field.value;
    return !all.wrong;
}

static bool listening(const struct ArtSensor *p)
{
    return p->used && !p->off && same(p->on, p->id);
}

static bool taken(const struct ArtSensors *s, uint32_t but, const uint64_t id[2])
{
    if (same(id, finder) || !(id[0] | id[1])) return true;
    for (uint32_t i = 0; i < s->count; ++i)
        if (i != but && s->sensors[i].known && same(s->sensors[i].id, id)) return true;
    return false;
}

// Which sensor was found for a type. If there are several, the first one counts.
struct Found {
    uint32_t sensor, refused;
    bool any;
    uint64_t id[2];
};

static bool list(const struct ArtSensors *s, const struct Event *e, struct Found *out)
{
    struct ArtFields all = art_fields(e->data, e->bytes);
    struct ArtField field;
    struct { uint64_t id[2]; } at;
    *out = (struct Found){s->count, 0, false, {0, 0}};
    while (art_field_next(&all, &field))
        for (uint32_t i = 0; is(&field, 1, ART_FIELD_BYTES) && i < s->count; ++i)
            if (equal(&field, s->sensors[i].type)) out->sensor = i;
    if (all.wrong) return false;
    all = art_fields(e->data, e->bytes);
    while (art_field_next(&all, &field)) {
        if (!is(&field, 2, ART_FIELD_BYTES)) continue;
        if (!identifier(&field, at.id)) return false;
        if (taken(s, out->sensor, at.id) || (out->any && same(at.id, out->id))) {
            ++out->refused;
        } else if (!out->any) {
            out->id[0] = at.id[0];
            out->id[1] = at.id[1];
            out->any = true;
        }
    }
    return true;
}

static bool use(struct ArtSensors *s, const struct Found *new)
{
    if (new->sensor == s->count) {
        ++s->strays;
        return false;
    }
    struct ArtSensor *const p = &s->sensors[new->sensor];
    p->refused += new->refused;
    if (new->any ? p->known && same(p->id, new->id) : !p->known) return false;
    if (new->any && p->any && p->ready) return false;
    if (!new->any) {
        forget(p);
        return true;
    }
    quiet(p);
    p->off = p->used;
    p->ready = p->described = false;
    p->known = true;
    p->asked = NOTHING;
    p->id[0] = new->id[0];
    p->id[1] = new->id[1];
    return true;
}

static enum ArtSensorEvent found(struct ArtSensors *s, const struct ArtFields report, struct ArtSensorItem *item)
{
    enum ArtSensorEvent result = ART_SENSOR_NOTHING;
    struct Event e;
    struct Found new;
    for (struct ArtFields all = report; next(&all, &e);)
        if (e.what == FOUND && !list(s, &e, &new)) {
            ++s->refused;
            return ART_SENSOR_NOTHING;
        }
    for (struct ArtFields all = report; next(&all, &e);) {
        if (e.what != FOUND) ++s->strays;
        else if (list(s, &e, &new) && use(s, &new)) {
            item->sensor = new.sensor;
            result = ART_SENSOR_CHANGED;
        }
    }
    return result;
}

// First check everything and collect the samples, then use the rest.
static enum ArtSensorEvent said(struct ArtSensors *s, struct ArtSensor *p, const struct ArtFields report,
                                struct ArtSample *samples, uint32_t room, struct ArtSensorItem *item)
{
    struct ArtFields all = report;
    struct Event e;
    struct ArtSample spare;
    uint64_t last = p->last;
    uint32_t count = 0, old = 0, strays = 0;
    const bool changes = p->stream == ART_SENSOR_CHANGE;
    bool news = false;
    while (next(&all, &e)) {
        struct ArtSample *const sample = count < room ? &samples[count] : &spare;
        if (e.what == DESCRIPTION || e.what == SETTING) {
            if (!(e.what == DESCRIPTION ? describe(&e, p->type, NULL) : setting(&e, NULL))) all.wrong = true;
            news = true;
        } else if (e.what == PROBLEM) {
            if (!problem(&e, NULL)) all.wrong = true;
            news = true;
        } else if (e.what != SAMPLE && e.what != NEAR) {
            ++strays;
        } else if (!measure(&e, sample)) {
            all.wrong = true;
        } else if (listening(p)) {
            // Time never goes back. A state counts anyway, but a measurement comes too late.
            if (last && sample->ticks <= last) {
                old += !changes || sample->ticks < last;
                if (!changes) continue;
                sample->ticks = last;
            }
            last = sample->ticks;
            ++count;
        }
    }
    if (all.wrong) {
        ++s->refused;
        return ART_SENSOR_NOTHING;
    }
    if (count > room) return ART_SENSOR_FULL;
    p->last = last;
    p->old += old;
    s->strays += strays;
    if (count) p->running = true;
    for (all = report; next(&all, &e);) {
        if (e.what == SETTING && listening(p)) p->running = setting(&e, p);
        if (e.what == PROBLEM) (void)problem(&e, p);
        if (e.what != DESCRIPTION) continue;
        p->ready = false;
        p->stream = p->top = p->hardware = 0;
        p->name[0] = p->vendor[0] = 0;
        p->described = describe(&e, p->type, p);
        if (!p->ready) {
            quiet(p);
            p->asked = NOTHING;
        }
    }
    item->count = count;
    return count ? ART_SENSOR_SAMPLES : news ? ART_SENSOR_CHANGED : ART_SENSOR_NOTHING;
}

static bool sound(struct ArtFields report)
{
    struct Event e;
    while (next(&report, &e)) { }
    return !report.wrong;
}

static enum ArtSensorEvent reported(struct ArtSensors *s, const struct ArtQmi *qmi, struct ArtSample *samples,
                                    uint32_t room, struct ArtSensorItem *item)
{
    uint32_t bytes;
    const uint8_t *const data = art_qmi_field(qmi, REPORT_DATA, &bytes);
    struct { uint64_t id[2]; } from;
    struct ArtField field;
    bool named = false;
    if (data && bytes >= 2 && bytes - 2 == (data[0] | (uint32_t)data[1] << 8)) {
        const struct ArtFields report = art_fields(data + 2, bytes - 2);
        for (struct ArtFields all = report; art_field_next(&all, &field);)
            if (is(&field, 1, ART_FIELD_BYTES)) named = identifier(&field, from.id);
        if (named && sound(report)) {
            if (same(from.id, finder)) return found(s, report, item);
            for (item->sensor = 0; item->sensor < s->count; ++item->sensor) {
                struct ArtSensor *const p = &s->sensors[item->sensor];
                if (p->known && same(p->id, from.id)) return said(s, p, report, samples, room, item);
            }
            ++s->strays;
            return ART_SENSOR_NOTHING;
        }
    }
    ++s->refused;
    return ART_SENSOR_NOTHING;
}

enum ArtSensorEvent art_sensors_read(struct ArtSensors *s, uint64_t now, const void *message, uint32_t bytes,
                                     struct ArtSample *samples, uint32_t room, struct ArtSensorItem *item)
{
    struct ArtQmi qmi;
    if (!s || !item || (room && !samples) || !s->connected) return ART_SENSOR_NOTHING;
    *item = (struct ArtSensorItem){0, 0};
    if (!art_qmi_read(message, bytes, &qmi)) {
        ++s->refused;
        return ART_SENSOR_NOTHING;
    }
    if (qmi.kind == ART_QMI_INDICATION && (qmi.id == REPORT || qmi.id == LARGE_REPORT))
        return reported(s, &qmi, samples, room, item);
    if (qmi.kind == ART_QMI_RESPONSE && qmi.id == ASK) answered(s, now, &qmi);
    else ++s->strays;
    return ART_SENSOR_NOTHING;
}
