/* Isolated legacy GPS HAL probe. Never registers a service with Android. */
#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <hardware/gps.h>
#include <hardware/hardware.h>
#include <pthread.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static volatile sig_atomic_t interrupted;

static int64_t now_ms(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) _exit(125);
    return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static void marker(const char *format, ...) {
    char buffer[1024];
    int prefix = snprintf(buffer, sizeof(buffer),
                          "[gps-probe] ms=%lld pid=%d ",
                          (long long)now_ms(), (int)getpid());
    va_list args;
    va_start(args, format);
    vsnprintf(buffer + prefix, sizeof(buffer) - (size_t)prefix, format, args);
    va_end(args);
    size_t len = strnlen(buffer, sizeof(buffer) - 2);
    buffer[len++] = '\n';
    /* One write keeps short callback/phase records together across threads. */
    ssize_t ignored = write(STDERR_FILENO, buffer, len);
    (void)ignored;
}

static void pause_ms(int ms) {
    struct timespec ts = {.tv_sec = ms / 1000,
                          .tv_nsec = (ms % 1000) * 1000000L};
    while (nanosleep(&ts, &ts) < 0 && errno == EINTR && !interrupted) {}
}

struct worker_args { void (*start)(void *); void *arg; };
static void *run_worker(void *opaque) {
    struct worker_args args = *(struct worker_args *)opaque;
    free(opaque);
    marker("callback=worker event=enter");
    args.start(args.arg);
    marker("callback=worker event=exit");
    return NULL;
}

static pthread_t create_thread(const char *name, void (*start)(void *), void *arg) {
    marker("callback=create_thread name=%.64s", name ? name : "(null)");
    if (!start) return (pthread_t)0;
    struct worker_args *args = malloc(sizeof(*args));
    if (!args) return (pthread_t)0;
    *args = (struct worker_args){start, arg};
    pthread_t thread;
    int rc = pthread_create(&thread, NULL, run_worker, args);
    if (rc != 0) {
        free(args);
        marker("callback=create_thread failed=%d", rc);
        return (pthread_t)0;
    }
    /* The HAL owns joining its worker, as in Android's createPthread helper. */
    return thread;
}

static void location(GpsLocation *value) {
    marker("callback=location present=%d", value != NULL);
}
static void status(GpsStatus *value) {
    marker("callback=status present=%d", value != NULL);
}
static void satellites(GpsSvStatus *value) {
    marker("callback=satellites present=%d", value != NULL);
}
static void nmea(GpsUtcTime timestamp, const char *value, int length) {
    (void)timestamp;
    marker("callback=nmea present=%d bytes=%d", value != NULL, length);
}
static void capabilities(uint32_t value) {
    marker("callback=capabilities value=0x%x", value);
}
static void acquire_wake(void) { marker("callback=acquire_wakelock observed_only=1"); }
static void release_wake(void) { marker("callback=release_wakelock observed_only=1"); }
static void request_utc(void) { marker("callback=request_utc observed_only=1"); }

/* All callback storage/code remains live until this isolated process exits. */
static GpsCallbacks callbacks = {
    .size = sizeof(GpsCallbacks), .location_cb = location, .status_cb = status,
    .sv_status_cb = satellites, .nmea_cb = nmea,
    .set_capabilities_cb = capabilities, .acquire_wakelock_cb = acquire_wake,
    .release_wakelock_cb = release_wake, .create_thread_cb = create_thread,
    .request_utc_time_cb = request_utc,
};

static int probe(const char *hal, const char *stage, int hold_ms) {
    marker("phase=dlopen event=enter path=%s", hal);
    void *handle = dlopen(hal, RTLD_NOW | RTLD_LOCAL);
    if (!handle) { marker("phase=dlopen event=error detail=%s", dlerror()); return 10; }
    marker("phase=dlopen event=exit rc=0");
    struct hw_module_t *module = (struct hw_module_t *)dlsym(handle, "HMI");
    if (!module || !module->id || strcmp(module->id, GPS_HARDWARE_MODULE_ID) ||
        !module->methods || !module->methods->open) {
        marker("phase=module event=error"); return 11;
    }
    marker("phase=open event=enter");
    struct gps_device_t *device = NULL;
    int rc = module->methods->open(module, GPS_HARDWARE_MODULE_ID,
                                  (struct hw_device_t **)&device);
    marker("phase=open event=exit rc=%d", rc);
    if (rc || !device || !device->get_gps_interface) return 12;
    marker("phase=interface event=enter");
    const GpsInterface *iface = device->get_gps_interface(device);
    marker("phase=interface event=exit present=%d", iface != NULL);
    if (!iface || iface->size < offsetof(GpsInterface, get_extension) ||
        !iface->init || !iface->start || !iface->stop || !iface->cleanup ||
        !iface->set_position_mode) return 13;

    int result = 0;
    if (strcmp(stage, "load")) {
        marker("phase=init event=enter");
        rc = iface->init(&callbacks);
        marker("phase=init event=exit rc=%d", rc);
        /* A failed init has no guaranteed cleanup contract; exit the process. */
        if (rc) return 20;
        if (!strcmp(stage, "start")) {
            marker("phase=position_mode event=enter");
            rc = iface->set_position_mode(GPS_POSITION_MODE_STANDALONE,
                    GPS_POSITION_RECURRENCE_PERIODIC, 1000, 0, 0);
            marker("phase=position_mode event=exit rc=%d", rc);
            if (rc) result = 21;
            else {
                marker("phase=start event=enter");
                rc = iface->start();
                marker("phase=start event=exit rc=%d", rc);
                if (rc) result = 22;
                else {
                    marker("phase=hold event=enter ms=%d", hold_ms);
                    pause_ms(hold_ms);
                    marker("phase=hold event=exit");
                    marker("phase=stop event=enter");
                    rc = iface->stop();
                    marker("phase=stop event=exit rc=%d", rc);
                    if (rc) result = 23;
                }
            }
        }
        marker("phase=cleanup event=enter");
        iface->cleanup();
        marker("phase=cleanup event=exit");
    }
    if (device->common.close) {
        marker("phase=close event=enter");
        rc = device->common.close(&device->common);
        marker("phase=close event=exit rc=%d", rc);
        if (rc && !result) result = 24;
    }
    /* Do not dlclose code while an opaque vendor worker could still use it. */
    marker("phase=complete stage=%s rc=%d fix_verified=0", stage, result);
    return result;
}

static void dump_threads(pid_t child) {
    char path[128];
    snprintf(path, sizeof(path), "/proc/%d/task", child);
    DIR *tasks = opendir(path);
    if (!tasks) { marker("diagnostic=task_list errno=%d", errno); return; }
    struct dirent *entry;
    int count = 0;
    while ((entry = readdir(tasks)) && count < 64) {
        if (strspn(entry->d_name, "0123456789") != strlen(entry->d_name)) continue;
        count++;
        const char *names[] = {"comm", "wchan", "syscall", "stack"};
        for (size_t i = 0; i < sizeof(names) / sizeof(names[0]); i++) {
            snprintf(path, sizeof(path), "/proc/%d/task/%.20s/%s",
                     child, entry->d_name, names[i]);
            char buffer[2048];
            int fd = open(path, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
            if (fd < 0) { marker("diagnostic=%s errno=%d", path, errno); continue; }
            ssize_t size = read(fd, buffer, sizeof(buffer) - 1);
            if (size >= 0) { buffer[size] = 0; marker("diagnostic=%s data=%s", path, buffer); }
            else marker("diagnostic=%s errno=%d", path, errno);
            close(fd);
        }
    }
    closedir(tasks);
}

static void on_signal(int signum) { interrupted = signum; }
static void kill_child(pid_t child) {
    kill(-child, SIGKILL);
    kill(child, SIGKILL); /* also covers a child that has not setpgid yet */
}

static void diagnostics(pid_t child) {
    /* A blocked proc read must not turn the watchdog into another hang. */
    pid_t helper = fork();
    if (helper == 0) { dump_threads(child); _exit(0); }
    if (helper < 0) { marker("diagnostic=fork errno=%d", errno); return; }
    int64_t deadline = now_ms() + 300;
    while (waitpid(helper, NULL, WNOHANG) == 0 && now_ms() < deadline) pause_ms(10);
    if (waitpid(helper, NULL, WNOHANG) == 0) {
        kill(helper, SIGKILL);
        marker("diagnostic=truncated budget_ms=300");
        deadline = now_ms() + 100;
        while (waitpid(helper, NULL, WNOHANG) == 0 && now_ms() < deadline) pause_ms(10);
        if (waitpid(helper, NULL, WNOHANG) == 0)
            marker("diagnostic=helper_unreaped pid=%d", helper);
    }
}

static int number(const char *value, int low, int high) {
    char *end;
    errno = 0;
    long parsed = strtol(value, &end, 10);
    if (errno || end == value || *end || parsed < low || parsed > high) return -1;
    return (int)parsed;
}

int main(int argc, char **argv) {
    const char *hal = "/vendor/lib/hw/gps.default.so", *stage = "load";
    int timeout_ms = 10000, hold_ms = 1000;
    for (int i = 1; i < argc; i++) {
        if (i + 1 == argc) goto usage;
        const char *option = argv[i++], *value = argv[i];
        if (!strcmp(option, "--hal")) hal = value;
        else if (!strcmp(option, "--stage")) stage = value;
        else if (!strcmp(option, "--timeout-ms")) timeout_ms = number(value, 100, 120000);
        else if (!strcmp(option, "--hold-ms")) hold_ms = number(value, 0, 30000);
        else goto usage;
    }
    if (hal[0] != '/' || timeout_ms < 0 || hold_ms < 0 ||
        (strcmp(stage, "load") && strcmp(stage, "init") && strcmp(stage, "start"))) goto usage;
    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);
    marker("supervisor=start stage=%s timeout_ms=%d callbacks=local_only", stage, timeout_ms);
    pid_t parent = getpid(), child = fork();
    if (child < 0) { marker("supervisor=fork errno=%d", errno); return 125; }
    if (child == 0) {
        signal(SIGINT, SIG_DFL);
        signal(SIGTERM, SIG_DFL);
        setpgid(0, 0);
        if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent) _exit(125);
        _exit(probe(hal, stage, hold_ms));
    }
    setpgid(child, child);
    marker("supervisor=child pid=%d", child);
    int64_t deadline = now_ms() + timeout_ms;
    int wait_status;
    for (;;) {
        pid_t done = waitpid(child, &wait_status, WNOHANG);
        if (done == child) {
            /* Kill remaining descendants in this process group. A vendor
             * process that calls setsid/setpgid can escape this boundary. */
            kill(-child, SIGKILL);
            int rc = WIFEXITED(wait_status) ? WEXITSTATUS(wait_status) :
                     (WIFSIGNALED(wait_status) ? 128 + WTERMSIG(wait_status) : 125);
            marker("supervisor=exit rc=%d", rc);
            return rc;
        }
        if (done < 0 && errno != EINTR) { kill_child(child); return 125; }
        if (interrupted || now_ms() >= deadline) break;
        pause_ms(10);
    }
    int rc = interrupted ? 128 + interrupted : 124;
    marker("supervisor=%s child=%d rc=%d", interrupted ? "interrupted" : "timeout", child, rc);
    if (!interrupted) diagnostics(child);
    kill_child(child);
    deadline = now_ms() + 500;
    while (waitpid(child, &wait_status, WNOHANG) == 0 && now_ms() < deadline) pause_ms(10);
    if (waitpid(child, &wait_status, WNOHANG) == 0)
        marker("supervisor=unreaped child=%d possible_uninterruptible_io=1", child);
    return rc;
usage:
    fprintf(stderr, "usage: gps-init-probe [--hal /absolute/gps.default.so] "
            "[--stage load|init|start] [--timeout-ms 100..120000] [--hold-ms 0..30000]\n");
    return 2;
}
