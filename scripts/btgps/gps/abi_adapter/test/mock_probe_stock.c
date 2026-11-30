/* Android 4.4 callback-layout fixture for the process-isolated probe. */
#include <pthread.h>
#include <stdint.h>
#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <hardware/gps.h>

static uintptr_t slots[11];
static void boundary(const char *name) {
    const char *hang = getenv("Z1_PROBE_HANG");
    if (hang && !strcmp(hang, name)) for (;;) pause();
    const char *crash = getenv("Z1_PROBE_CRASH");
    if (crash && !strcmp(crash, name)) kill(getpid(), SIGKILL);
}
static int failure(const char *name) {
    const char *fail = getenv("Z1_PROBE_FAIL");
    return fail && !strcmp(fail, name) ? -7 : 0;
}
static void worker(void *arg) {
    (void)arg;
    ((gps_set_capabilities)slots[5])(0);
    ((gps_request_utc_time)slots[8])();
    boundary("worker");
}
static int init(GpsCallbacks *callbacks) {
    if (!callbacks || callbacks->size != sizeof(slots)) return -1;
    memcpy(slots, callbacks, sizeof(slots));
    boundary("init");
    if (failure("init")) return -7;
    pthread_t thread = ((gps_create_thread)slots[9])("gps-probe-mock", worker, NULL);
    return thread ? pthread_join(thread, NULL) : -2;
}
static int start(void) { boundary("start"); return failure("start"); }
static int stop(void) { boundary("stop"); return failure("stop"); }
static void cleanup(void) { boundary("cleanup"); }
static int mode(GpsPositionMode m, GpsPositionRecurrence r, uint32_t i,
                uint32_t a, uint32_t t) {
    (void)m; (void)r; (void)i; (void)a; (void)t;
    boundary("position_mode");
    return failure("position_mode");
}
static const GpsInterface interface = {
    .size = sizeof(GpsInterface), .init = init, .start = start, .stop = stop,
    .cleanup = cleanup, .set_position_mode = mode,
};
__attribute__((visibility("default")))
const GpsInterface *gps__get_gps_interface(struct gps_device_t *device) {
    (void)device;
    boundary("interface");
    return &interface;
}
