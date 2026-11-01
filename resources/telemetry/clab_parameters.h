#ifndef CLAB_PARAMETERS_H
#define CLAB_PARAMETERS_H

#include "clab_telemetry.h"

#ifdef __cplusplus
extern "C" {
#endif

#define CLAB_PARAMETER_MAX_FRAME 2048u

/* CP1/PID1 describes a single-loop PID, not cascaded PID/LQR/MPC.
 * Values use the same physical units and discrete convention as ControlLab.
 * revision is a transaction version token, not a monotonic sequence number. */
typedef struct {
    uint32_t revision;
    double dt, kp, ki, kd, tf, b, c, integral_separation, limit;
    uint8_t antiwindup;
    double measurement_tf, measurement_quantum;
} clab_pid_parameters;

/* Return 0 on success. apply must atomically apply ALL fields to the running
 * controller, or reject without a partial update. Invoke the service from a
 * safe main-loop/command task and use a critical section or versioned swap
 * appropriate to the firmware. The SDK cannot implement this for your UART,
 * timer ISR, motor limits or compiled controller constants.
 *
 * get must read the actual active configuration (including revision), not
 * return an unverified copy of the most recent SET. It may widen float32
 * fields to double. Both callbacks are required before PID1 is advertised. */
typedef int (*clab_parameters_apply_fn)(const clab_pid_parameters *values, void *user);
typedef int (*clab_parameters_get_fn)(clab_pid_parameters *values, void *user);

/* Process one complete CP1 ASCII frame, optionally ending LF or CRLF.
 * Reuses clab_crc16_ccitt_false and clab_write_fn from clab_telemetry.c.
 * No memory allocation or UART access is performed. C decimal locale is '.'.
 * Returns 0 when a response was sent (including ERR), -1 for a dropped invalid
 * frame, or -2 when writer failed. CRC/format failures never call apply/get.
 * SET is ACKed only after apply succeeds and get confirms every applied field.
 * A failed confirmation may follow an applied SET: caller must GET again.
 * Use only from one command task at a time; device actuation remains the
 * integrator's responsibility. */
int clab_parameters_handle(const char *frame, size_t length,
                           clab_parameters_apply_fn apply,
                           clab_parameters_get_fn get,
                           clab_write_fn writer, void *user);

#ifdef __cplusplus
}
#endif
#endif
