#include "clab_parameters.h"

#include <errno.h>
#include <inttypes.h>
#include <locale.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int unsigned_decimal(const char *text, uint32_t *value)
{
    uint32_t result = 0;
    unsigned int digit;
    if (text == NULL || *text == '\0') return 0;
    while (*text != '\0') {
        if (*text < '0' || *text > '9') return 0;
        digit = (unsigned int)(*text-'0');
        if (result > (UINT32_MAX-digit)/UINT32_C(10)) return 0;
        result = result*UINT32_C(10)+(uint32_t)digit;
        ++text;
    }
    *value = result;
    return 1;
}

static int decimal_number(const char *text, double *value)
{
    const char *p = text;
    char *end;
    int digits = 0;
    double number;
    if (*p == '-' || *p == '+') ++p;
    while (*p >= '0' && *p <= '9') { ++digits; ++p; }
    if (*p == '.') {
        ++p;
        while (*p >= '0' && *p <= '9') { ++digits; ++p; }
    }
    if (!digits) return 0;
    if (*p == 'e' || *p == 'E') {
        ++p;
        if (*p == '-' || *p == '+') ++p;
        digits = 0;
        while (*p >= '0' && *p <= '9') { ++digits; ++p; }
        if (!digits) return 0;
    }
    if (*p != '\0') return 0;
    errno = 0;
    number = strtod(text, &end);
    if (errno == ERANGE || *end != '\0' || !isfinite(number)) return 0;
    *value = number;
    return 1;
}

static int in_range(double value, double low, double high, int readback)
{
    double low_slack = readback ? fabs(low)*3e-6 : 0.;
    double high_slack = readback ? fabs(high)*3e-6 : 0.;
    return isfinite(value) && value >= low-low_slack && value <= high+high_slack;
}

static int valid_values(const clab_pid_parameters *p, int readback)
{
    return in_range(p->dt, .0001, .2, readback) &&
        in_range(p->kp, 0., 10000., readback) && in_range(p->ki, 0., 10000., readback) &&
        in_range(p->kd, 0., 10000., readback) && in_range(p->tf, 0., 10., readback) &&
        in_range(p->b, 0., 1., readback) && in_range(p->c, 0., 1., readback) &&
        in_range(p->integral_separation, 0., 1e6, readback) &&
        in_range(p->limit, .001, 10000., readback) && p->antiwindup <= 1 &&
        in_range(p->measurement_tf, 0., 10., readback) &&
        in_range(p->measurement_quantum, 0., 10000., readback);
}

static int parse_parameters(char *payload, clab_pid_parameters *p)
{
    static const char *names[] = {"revision", "dt", "kp", "ki", "kd", "tf", "b", "c",
        "integral_separation", "limit", "antiwindup", "measurement_tf", "measurement_quantum"};
    double *fields[] = {&p->dt, &p->kp, &p->ki, &p->kd, &p->tf, &p->b, &p->c,
        &p->integral_separation, &p->limit, NULL, &p->measurement_tf, &p->measurement_quantum};
    unsigned int mask = 0, index;
    char *item = payload, *next, *equals;
    while (item != NULL) {
        next = strchr(item, ';');
        if (next != NULL) *next++ = '\0';
        equals = strchr(item, '=');
        if (equals == NULL || equals == item || equals[1] == '\0') return 0;
        *equals++ = '\0';
        for (index = 0; index < 13; ++index) {
            if (strcmp(item, names[index]) == 0) break;
        }
        if (index == 13 || (mask & (1u << index))) return 0;
        mask |= 1u << index;
        if (index == 0) {
            if (!unsigned_decimal(equals, &p->revision)) return 0;
        } else if (index == 10) {
            if (strcmp(equals, "0") != 0 && strcmp(equals, "1") != 0) return 0;
            p->antiwindup = (uint8_t)(equals[0]-'0');
        } else if (!decimal_number(equals, fields[index-1])) return 0;
        item = next;
    }
    return mask == 0x1FFFu && valid_values(p, 0);
}

static int same_number(double requested, double actual)
{
    if (requested == 0.) return actual == 0.;
    return isfinite(actual) && actual != 0. && fabs(requested-actual) <= fabs(requested)*3e-6;
}

static int same_parameters(const clab_pid_parameters *a, const clab_pid_parameters *b)
{
    return a->revision == b->revision && a->antiwindup == b->antiwindup &&
        same_number(a->dt, b->dt) && same_number(a->kp, b->kp) &&
        same_number(a->ki, b->ki) && same_number(a->kd, b->kd) &&
        same_number(a->tf, b->tf) && same_number(a->b, b->b) && same_number(a->c, b->c) &&
        same_number(a->integral_separation, b->integral_separation) && same_number(a->limit, b->limit) &&
        same_number(a->measurement_tf, b->measurement_tf) &&
        same_number(a->measurement_quantum, b->measurement_quantum);
}

static int reply(const char *id, const char *verb, const char *payload, clab_write_fn writer, void *user)
{
    char buffer[CLAB_PARAMETER_MAX_FRAME+1];
    int length, suffix;
    uint16_t crc;
    length = snprintf(buffer, sizeof buffer, "CP1,%s,%s,%s", id, verb, payload);
    if (length < 0 || (size_t)length+6u >= sizeof buffer) return -1;
    crc = clab_crc16_ccitt_false((const uint8_t *)buffer, (size_t)length);
    suffix = snprintf(buffer+length, sizeof buffer-(size_t)length, "*%04X\n", (unsigned int)crc);
    if (suffix != 6) return -1;
    return writer(buffer, (size_t)length+6u, user) == 0 ? 0 : -2;
}

static int hex_digit(char c)
{
    if (c >= '0' && c <= '9') return c-'0';
    if (c >= 'A' && c <= 'F') return c-'A'+10;
    if (c >= 'a' && c <= 'f') return c-'a'+10;
    return -1;
}

int clab_parameters_handle(const char *frame, size_t length,
                           clab_parameters_apply_fn apply, clab_parameters_get_fn get,
                           clab_write_fn writer, void *user)
{
    char buffer[CLAB_PARAMETER_MAX_FRAME+1], values[1024];
    char *star, *id, *verb, *payload, *comma;
    clab_pid_parameters requested, actual;
    struct lconv *format_locale;
    uint16_t checksum = 0;
    int digit, count;
    size_t i;
    if (frame == NULL || writer == NULL || length == 0 || length > CLAB_PARAMETER_MAX_FRAME) return -1;
    while (length && (frame[length-1] == '\r' || frame[length-1] == '\n')) --length;
    if (length < 13) return -1;
    for (i = 0; i < length; ++i) {
        if ((unsigned char)frame[i] < 33 || (unsigned char)frame[i] > 126) return -1;
    }
    memcpy(buffer, frame, length);
    buffer[length] = '\0';
    star = strchr(buffer, '*');
    if (star == NULL || strlen(star+1) != 4) return -1;
    for (i = 1; i <= 4; ++i) {
        digit = hex_digit(star[i]);
        if (digit < 0) return -1;
        checksum = (uint16_t)((checksum << 4) | (uint16_t)digit);
    }
    if (checksum != clab_crc16_ccitt_false((const uint8_t *)buffer, (size_t)(star-buffer))) return -1;
    *star = '\0';
    if (strncmp(buffer, "CP1,", 4) != 0) return -1;
    id = buffer+4;
    comma = strchr(id, ',');
    if (comma == NULL || comma == id || comma-id > 24) return -1;
    *comma = '\0';
    for (i = 0; id[i] != '\0'; ++i) {
        if (!((id[i] >= 'A' && id[i] <= 'Z') || (id[i] >= 'a' && id[i] <= 'z') || (id[i] >= '0' && id[i] <= '9'))) return -1;
    }
    verb = comma+1;
    comma = strchr(verb, ',');
    if (comma == NULL) return -1;
    *comma = '\0';
    payload = comma+1;
    if (strchr(payload, ',') != NULL) return reply(id, "ERR", "BAD_REQUEST", writer, user);
    format_locale = localeconv();
    if (format_locale == NULL || strcmp(format_locale->decimal_point, ".") != 0)
        return reply(id, "ERR", "DECIMAL_LOCALE", writer, user);
    if (strcmp(verb, "CAPS") != 0 && strcmp(verb, "GET") != 0 && strcmp(verb, "SET") != 0)
        return reply(id, "ERR", "UNKNOWN_VERB", writer, user);
    if (apply == NULL || get == NULL) return reply(id, "ERR", "UNSUPPORTED", writer, user);
    if (strcmp(verb, "SET") != 0 && *payload != '\0') return reply(id, "ERR", "BAD_REQUEST", writer, user);
    if (strcmp(verb, "CAPS") == 0) return reply(id, "CAPS", "PID1", writer, user);
    if (strcmp(verb, "SET") == 0) {
        if (!parse_parameters(payload, &requested)) return reply(id, "ERR", "BAD_PARAMETERS", writer, user);
        if (apply(&requested, user) != 0) return reply(id, "ERR", "APPLY_REJECTED", writer, user);
        if (get(&actual, user) != 0 || !valid_values(&actual, 1) || !same_parameters(&requested, &actual))
            return reply(id, "ERR", "READBACK_MISMATCH", writer, user);
        count = snprintf(values, sizeof values, "revision=%" PRIu32, actual.revision);
        if (count < 0 || (size_t)count >= sizeof values) return -1;
        return reply(id, "ACK", values, writer, user);
    }
    if (get(&actual, user) != 0 || !valid_values(&actual, 1)) return reply(id, "ERR", "READ_FAILED", writer, user);
    count = snprintf(values, sizeof values,
        "revision=%" PRIu32 ";dt=%.17g;kp=%.17g;ki=%.17g;kd=%.17g;tf=%.17g;b=%.17g;c=%.17g;integral_separation=%.17g;limit=%.17g;antiwindup=%u;measurement_tf=%.17g;measurement_quantum=%.17g",
        actual.revision, actual.dt, actual.kp, actual.ki, actual.kd, actual.tf, actual.b, actual.c,
        actual.integral_separation, actual.limit, (unsigned int)actual.antiwindup, actual.measurement_tf, actual.measurement_quantum);
    if (count < 0 || (size_t)count >= sizeof values) return -1;
    return reply(id, "VALUES", values, writer, user);
}
