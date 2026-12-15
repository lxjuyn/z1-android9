// Bound Android autosuspend with a wake alarm. Release only z1diag.
// Reconfirm charger, screen and lock state before every window.
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/timerfd.h>
#include <time.h>
#include <unistd.h>
#ifdef __ANDROID__
#include <sys/system_properties.h>
#endif

#ifndef ROOT
#define ROOT ""
#endif
#define POWER ROOT "/sys/power/"
#define PSU ROOT "/sys/class/power_supply/"
#define BLANK ROOT "/sys/class/leds/lcd-backlight/display_blank"
#define STATS POWER "suspend_stats/"
#define LOG(...) dprintf(logfd, "<5>[z1sleep] " __VA_ARGS__)
static int logfd;

static bool sample(const char *path, char *buf, size_t size)
{
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return false;
    ssize_t n = read(fd, buf, size - 1);
    close(fd);
    if (n <= 0 || n == (ssize_t)size - 1 || buf[n-1] != '\n') return false;
    buf[n-1] = 0;
    return true;
}

static bool equals(const char *path, const char *want)
{
    char buf[256];
    return sample(path, buf, sizeof(buf)) && strcmp(buf, want) == 0;
}

static long number(const char *path)
{
    char buf[32], *end;
    if (!sample(path, buf, sizeof(buf)) || !buf[0]) return -1;
    errno = 0;
    long n = strtol(buf, &end, 10);
    return errno || *end || n < 0 ? -1 : n;
}

static bool ready(void)
{
    char diag[768];
    long uv = number(PSU "battery/voltage_now");
    return uv >= 3800000 && uv <= 4200000 &&
        equals(PSU "battery/present", "1") && equals(BLANK, "1") &&
        equals(POWER "mem_sleep", "[s2idle]") &&
        equals(ROOT "/sys/class/rtc/rtc0/device/power/wakeup", "enabled") &&
        sample(PSU "usb/charge_diag", diag, sizeof(diag)) &&
        (strstr(diag, " online=0 charging=0 pending=0 faults=0 error=0 ") ||
         strstr(diag, " online=0 charging=0 pending=0 faults=0x0 error=0 ")) &&
        equals(PSU "usb/online", "0") && equals(POWER "wake_lock", "z1diag");
}

static bool guard(const char *node)
{
    int fd = open(node, O_WRONLY | O_CLOEXEC);
    if (fd < 0) return false;
    bool ok = write(fd, "z1diag", 6) == 6;
    close(fd);
    return ok;
}

static long long millis(clockid_t clock)
{
    struct timespec ts;
    if (clock_gettime(clock, &ts)) return -1;
    return (long long)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static bool extend_window(bool locked, bool alarm_seen, long ok, long after,
                          long fail, long errors, long long slept, long long elapsed,
                          int seconds)
{
    return locked && alarm_seen && after == ok + 1 && errors == fail &&
           slept >= seconds * 800LL && elapsed <= (seconds + 3) * 1000LL;
}

static bool window(int seconds)
{
    long ok = number(STATS "success"), fail = number(STATS "fail");
    if (ok < 0 || fail < 0 || !ready()) return false;
    int fd = timerfd_create(CLOCK_BOOTTIME_ALARM, TFD_CLOEXEC);
    struct itimerspec alarm = {.it_value.tv_sec = seconds};
    if (fd < 0 || timerfd_settime(fd, 0, &alarm, NULL)) {
        LOG("no wake alarm errno=%d\n", errno);
        if (fd >= 0) close(fd);
        return false;
    }
    long long boot = millis(CLOCK_BOOTTIME), awake = millis(CLOCK_MONOTONIC);
    if (boot < 0 || awake < 0 || !ready()) {
        close(fd);
        return false;
    }
    LOG("allowing Android autosuspend, alarm=%ds\n", seconds);
    if (!guard(POWER "wake_unlock")) {
        guard(POWER "wake_lock");
        close(fd);
        return false;
    }
    struct pollfd p = {.fd = fd, .events = POLLIN};
    for (int i = 0; i < 20; ++i) {
        if (poll(&p, 1, 200) != 0 || number(STATS "success") != ok ||
            number(STATS "fail") != fail || !equals(BLANK, "1") ||
            !equals(PSU "usb/online", "0") || !equals(POWER "wake_lock", "")) break;
    }
    bool locked = guard(POWER "wake_lock");
    bool alarm_seen = poll(&p, 1, 0) == 1 && (p.revents & POLLIN);
    close(fd);
    long long elapsed = millis(CLOCK_BOOTTIME) - boot;
    long long slept = elapsed - (millis(CLOCK_MONOTONIC) - awake);
    long after = number(STATS "success"), errors = number(STATS "fail");
    LOG("guard=%d alarm=%d success=%ld->%ld fail=%ld->%ld suspended_ms=%lld irq=%ld\n",
        locked, alarm_seen, ok, after, fail, errors, slept, number(POWER "pm_wakeup_irq"));
    return extend_window(locked, alarm_seen, ok, after, fail, errors, slept, elapsed, seconds);
}

int main(void)
{
#ifdef __ANDROID__
    char prop[PROP_VALUE_MAX];
    if (__system_property_get("sys.boot_completed", prop) != 1 || prop[0] != '1')
        return 1;
#endif
    logfd = open(ROOT "/dev/kmsg", O_WRONLY | O_CLOEXEC);
    if (logfd < 0) return 1;
    if (!ready() || sleep(3) || !ready()) {
        LOG("blocked: check blank, voltage, USB, RTC, mem_sleep and locks\n");
        return 2;
    }
    int seconds = 12;
    while (window(seconds)) {
        seconds = 180;
        if (!ready() || sleep(3) || !ready()) break;
    }
    // init also unconditionally restores the guard when this service exits.
    return guard(POWER "wake_lock") ? 0 : 5;
}
