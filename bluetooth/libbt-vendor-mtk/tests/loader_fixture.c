/* Test-only GNU ld wrappers: exercise real dlopen/dlsym on isolated fixtures.
 * The production source is compiled unchanged. The ARM build never uses this.
 */
#define _POSIX_C_SOURCE 200809L
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <sys/system_properties.h>

void *__real_dlopen(const char *, int);
int __real_dlclose(void *);
int __real_open(const char *, int, ...);
static int attempts, acquired, released, wrong_name;

/* Only the isolated vendor SO is linked with these transport wrappers. */
static int errors[8], error_count, transport_opens, sleeps, interrupted;
static int slow_call, slow_ms, interrupt_sleep;
static int64_t fake_ms;
void test_transport_setup(const int *sequence, int count, int slow_open,
                          int duration_ms, int interrupt) {
  if (count < 0 || count > 8) abort();
  memset(errors, 0, sizeof(errors));
  if (count) memcpy(errors, sequence, (size_t)count * sizeof(*sequence));
  error_count = count;
  transport_opens = sleeps = interrupted = 0;
  fake_ms = 0;
  slow_call = slow_open;
  slow_ms = duration_ms;
  interrupt_sleep = interrupt;
}
void test_transport_stats(int *opens, int *waits, int64_t *elapsed) {
  *opens = transport_opens; *waits = sleeps; *elapsed = fake_ms;
}
int __wrap_open(const char *path, int flags, ...) {
  if (flags != (O_RDWR | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW)) abort();
  ++transport_opens;
  if (slow_call == transport_opens) fake_ms += slow_ms;
  if (transport_opens <= error_count && errors[transport_opens - 1]) {
    errno = errors[transport_opens - 1];
    return -1;
  }
  return __real_open(path, flags);
}
int __wrap_clock_gettime(clockid_t clock, struct timespec *now) {
  if (clock != CLOCK_MONOTONIC) abort();
  now->tv_sec = fake_ms / 1000;
  now->tv_nsec = (fake_ms % 1000) * 1000000L;
  return 0;
}
int __wrap_nanosleep(const struct timespec *request, struct timespec *remainder) {
  struct timespec delay = *request;
  ++sleeps;
  if (interrupt_sleep && !interrupted++) {
    /* Model a scheduler/signal delay past the monotonic recovery deadline. */
    fake_ms += 1001;
    if (remainder) *remainder = delay;
    errno = EINTR;
    return -1;
  }
  fake_ms += delay.tv_sec * 1000 + delay.tv_nsec / 1000000;
  return 0;
}

void *__wrap_dlopen(const char *name, int flags) {
  const char *path = getenv("Z1_TEST_DRIVER");
  attempts++;
  if (!name || strcmp(name, "libbluetoothdrv.so") || !path || path[0] != '/') {
    wrong_name++;
    abort();
  }
  void *handle = __real_dlopen(path, flags);
  if (handle) acquired++;
  return handle;
}
int __wrap_dlclose(void *handle) {
  int result = __real_dlclose(handle);
  if (!result) released++;
  return result;
}
void test_loader_stats(int *tries, int *opens, int *closes, int *bad) {
  *tries = attempts; *opens = acquired; *closes = released; *bad = wrong_name;
}

int __system_property_get(const char *name, char *value) {
  const char *setting;
  if (strcmp(name, "sys.z1.radio.bt_nvram_ready") == 0)
    setting = getenv("Z1_TEST_NVRAM_READY");
  else if (strcmp(name, "debug.z1.bt.transport") == 0)
    setting = getenv("Z1_TEST_BT_TRANSPORT");
  else
    return 0;
  if (!setting) return 0;
  size_t size = strlen(setting);
  if (size >= PROP_VALUE_MAX) return 0;
  memcpy(value, setting, size + 1);
  return (int)size;
}
