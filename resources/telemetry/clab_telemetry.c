#include "clab_telemetry.h"

#include <inttypes.h>
#include <locale.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

uint16_t clab_crc16_ccitt_false(const uint8_t *data, size_t length)
{
    uint16_t crc = UINT16_C(0xFFFF);
    size_t i;
    unsigned int bit;
    for (i = 0; i < length; ++i) {
        crc ^= (uint16_t)((uint16_t)data[i] << 8);
        for (bit = 0; bit < 8; ++bit) {
            crc = (uint16_t)((crc & UINT16_C(0x8000))
                            ? (crc << 1) ^ UINT16_C(0x1021) : crc << 1);
        }
    }
    return crc;
}

size_t clab_format_frame(char *buffer, size_t capacity, uint32_t seq,
                         uint32_t t_ms, double u, double y, double r)
{
    int length, suffix;
    uint16_t crc;
    struct lconv *format_locale;
    if (buffer == NULL || capacity == 0) {
        return 0;
    }
    buffer[0] = '\0';
    if (!isfinite(u) || !isfinite(y) || !isfinite(r)) {
        return 0;
    }
    /* Do not change global locale in an embedded / multi-threaded program. */
    format_locale = localeconv();
    if (format_locale == NULL || strcmp(format_locale->decimal_point, ".") != 0) {
        return 0;
    }
    length = snprintf(buffer, capacity,
                      "CL1,%" PRIu32 ",%" PRIu32 ",%.17g,%.17g,%.17g",
                      seq, t_ms, u, y, r);
    if (length < 0 || (size_t)length >= capacity) {
        buffer[0] = '\0';
        return 0;
    }
    crc = clab_crc16_ccitt_false((const uint8_t *)buffer, (size_t)length);
    suffix = snprintf(buffer + length, capacity - (size_t)length,
                      "*%04X\n", (unsigned int)crc);
    if (suffix != 6 || (size_t)length + (size_t)suffix >= capacity) {
        buffer[0] = '\0';
        return 0;
    }
    return (size_t)length + (size_t)suffix;
}

int clab_send_frame(clab_write_fn writer, void *user, uint32_t seq,
                    uint32_t t_ms, double u, double y, double r)
{
    char buffer[192];
    size_t length;
    if (writer == NULL) {
        return -1;
    }
    length = clab_format_frame(buffer, sizeof buffer, seq, t_ms, u, y, r);
    if (length == 0) {
        return -1;
    }
    return writer(buffer, length, user) == 0 ? 0 : -2;
}

size_t clab_format_imu_frame(char *buffer, size_t capacity, uint32_t seq,
                            uint32_t t_ms, double ax, double ay, double az,
                            double gx, double gy, double gz)
{
    int length, suffix;
    uint16_t crc;
    struct lconv *format_locale;
    if (buffer == NULL || capacity == 0) {
        return 0;
    }
    buffer[0] = '\0';
    if (!isfinite(ax) || !isfinite(ay) || !isfinite(az) ||
        !isfinite(gx) || !isfinite(gy) || !isfinite(gz)) {
        return 0;
    }
    format_locale = localeconv();
    if (format_locale == NULL || strcmp(format_locale->decimal_point, ".") != 0) {
        return 0;
    }
    length = snprintf(buffer, capacity,
                      "CL2,%" PRIu32 ",%" PRIu32 ",%.17g,%.17g,%.17g,%.17g,%.17g,%.17g",
                      seq, t_ms, ax, ay, az, gx, gy, gz);
    if (length < 0 || (size_t)length >= capacity) {
        buffer[0] = '\0';
        return 0;
    }
    crc = clab_crc16_ccitt_false((const uint8_t *)buffer, (size_t)length);
    suffix = snprintf(buffer + length, capacity - (size_t)length,
                      "*%04X\n", (unsigned int)crc);
    if (suffix != 6 || (size_t)length + (size_t)suffix >= capacity) {
        buffer[0] = '\0';
        return 0;
    }
    return (size_t)length + (size_t)suffix;
}

int clab_send_imu_frame(clab_write_fn writer, void *user, uint32_t seq,
                       uint32_t t_ms, double ax, double ay, double az,
                       double gx, double gy, double gz)
{
    char buffer[256];
    size_t length;
    if (writer == NULL) {
        return -1;
    }
    length = clab_format_imu_frame(buffer, sizeof buffer, seq, t_ms,
                                  ax, ay, az, gx, gy, gz);
    if (length == 0) {
        return -1;
    }
    return writer(buffer, length, user) == 0 ? 0 : -2;
}
