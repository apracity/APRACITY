#ifndef CLAB_TELEMETRY_H
#define CLAB_TELEMETRY_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* A successful writer returns 0 and sends all length bytes. */
typedef int (*clab_write_fn)(const char *data, size_t length, void *user);

uint16_t clab_crc16_ccitt_false(const uint8_t *data, size_t length);

/* Returns bytes excluding the terminating NUL, or 0 for invalid arguments,
 * nonfinite values, locale mismatch, formatting errors or insufficient capacity.
 * Call with a 192-byte buffer. C locale decimal point must be '.'. */
size_t clab_format_frame(char *buffer, size_t capacity, uint32_t seq,
                         uint32_t t_ms, double u, double y, double r);

/* Returns 0 on success, -1 for invalid data and -2 for writer failure. */
int clab_send_frame(clab_write_fn writer, void *user, uint32_t seq,
                    uint32_t t_ms, double u, double y, double r);

#ifdef __cplusplus
}
#endif
#endif
