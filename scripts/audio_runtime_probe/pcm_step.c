#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sound/asound.h>
#include <time.h>
#include <unistd.h>

/* No mixer writes, implicit PCM recovery, retries, or automatic test loop. */
static int kmsg_fd = -1;
static unsigned sequence;
static char run_id[80];
static const char *const stages[] = {"open", "hw", "sw", "prepare", "write", "start", "stop"};

static void mark(const char *step, const char *phase, long result, int error)
{
    char line[320];
    int n = snprintf(line, sizeof(line),
                     "[z1pcm-step] run=%s seq=%u step=%s phase=%s result=%ld errno=%d\n",
                     run_id, ++sequence, step, phase, result, error);
    if (n <= 0 || (size_t)n >= sizeof(line))
        return;
    (void)fwrite(line, 1, (size_t)n, stderr);
    (void)fflush(stderr);
    if (kmsg_fd >= 0 && write(kmsg_fd, line, (size_t)n) != n)
        fprintf(stderr, "[z1pcm-step] kmsg marker failed errno=%d\n", errno);
}

static void exact(struct snd_pcm_hw_params *p, unsigned param, unsigned value)
{
    struct snd_interval *i = &p->intervals[param - SNDRV_PCM_HW_PARAM_FIRST_INTERVAL];
    *i = (struct snd_interval){.min = value, .max = value, .integer = 1};
}

static void mask(struct snd_pcm_hw_params *p, unsigned param, unsigned value)
{
    struct snd_mask *m = &p->masks[param - SNDRV_PCM_HW_PARAM_FIRST_MASK];
    memset(m, 0, sizeof(*m));
    m->bits[value / 32] = 1u << (value % 32);
}

static void hw_config(struct snd_pcm_hw_params *p)
{
    memset(p, 0, sizeof(*p));
    for (size_t i = 0; i < sizeof(p->masks) / sizeof(p->masks[0]); ++i)
        memset(&p->masks[i], 0xff, sizeof(p->masks[i]));
    for (size_t i = 0; i < sizeof(p->intervals) / sizeof(p->intervals[0]); ++i)
        p->intervals[i].max = UINT_MAX;
    p->rmask = UINT_MAX;
    mask(p, SNDRV_PCM_HW_PARAM_ACCESS, SNDRV_PCM_ACCESS_RW_INTERLEAVED);
    mask(p, SNDRV_PCM_HW_PARAM_FORMAT, SNDRV_PCM_FORMAT_S16_LE);
    mask(p, SNDRV_PCM_HW_PARAM_SUBFORMAT, SNDRV_PCM_SUBFORMAT_STD);
    exact(p, SNDRV_PCM_HW_PARAM_SAMPLE_BITS, 16);
    exact(p, SNDRV_PCM_HW_PARAM_FRAME_BITS, 32);
    exact(p, SNDRV_PCM_HW_PARAM_CHANNELS, 2);
    exact(p, SNDRV_PCM_HW_PARAM_RATE, 48000);
    exact(p, SNDRV_PCM_HW_PARAM_PERIOD_SIZE, 1024);
    exact(p, SNDRV_PCM_HW_PARAM_PERIOD_BYTES, 4096);
    exact(p, SNDRV_PCM_HW_PARAM_PERIODS, 4);
    exact(p, SNDRV_PCM_HW_PARAM_BUFFER_SIZE, 4096);
    exact(p, SNDRV_PCM_HW_PARAM_BUFFER_BYTES, 16384);
}

static int operation(int fd, const char *name, unsigned long request, void *arg)
{
    mark(name, "BEFORE", 0, 0);
    int result = ioctl(fd, request, arg);
    int error = result < 0 ? errno : 0;
    mark(name, result < 0 ? "ERROR" : "AFTER", result, error);
    return result;
}

static int number(const char *s, unsigned *out)
{
    if (!*s || strspn(s, "0123456789") != strlen(s))
        return -1;
    errno = 0;
    char *end;
    unsigned long value = strtoul(s, &end, 10);
    if (errno || *end || value > 255)
        return -1;
    *out = (unsigned)value;
    return 0;
}

static void usage(FILE *f)
{
    fprintf(f, "usage: pcm-step [--card 0..255] [--device 0..255] [--stage open|hw|sw|prepare|write|start|stop]\n"
               "default: open only, then close. Fixed 48kHz stereo S16_LE, 1024 frames x4.\n"
               "write queues 1024 silent frames with auto-start disabled; start is explicit.\n"
               "Every exit closes PCM (closing an active stream can itself invoke STOP).\n");
}

int main(int argc, char **argv)
{
    unsigned card = 0, device = 0;
    int stage = 0;
    for (int i = 1; i < argc; ++i) {
        if (!strcmp(argv[i], "--help")) { usage(stdout); return 0; }
        const char *option = argv[i];
        if (++i >= argc) { usage(stderr); return 2; }
        if (!strcmp(option, "--stage")) {
            stage = -1;
            for (int j = 0; j < 7; ++j)
                if (!strcmp(argv[i], stages[j])) stage = j;
            if (stage < 0) { usage(stderr); return 2; }
        } else if (!strcmp(option, "--card")) {
            if (number(argv[i], &card)) { usage(stderr); return 2; }
        } else if (!strcmp(option, "--device")) {
            if (number(argv[i], &device)) { usage(stderr); return 2; }
        } else { usage(stderr); return 2; }
    }
    struct timespec ts = {0};
    (void)clock_gettime(CLOCK_MONOTONIC, &ts);
    (void)snprintf(run_id, sizeof(run_id), "%ld-%lld-%ld", (long)getpid(),
                   (long long)ts.tv_sec, ts.tv_nsec);
    kmsg_fd = open("/dev/kmsg", O_WRONLY | O_CLOEXEC | O_NONBLOCK);
    if (kmsg_fd < 0)
        fprintf(stderr, "[z1pcm-step] kmsg unavailable errno=%d; stderr markers remain active\n", errno);
    char path[80];
    (void)snprintf(path, sizeof(path), "/dev/snd/pcmC%uD%up", card, device);
    fprintf(stderr, "[z1pcm-step] path=%s max_stage=%s rate=48000 channels=2 period=1024 periods=4\n",
            path, stages[stage]);
    mark("OPEN", "BEFORE", 0, 0);
    int fd = open(path, O_RDWR | O_CLOEXEC | O_NONBLOCK);
    int saved = fd < 0 ? errno : 0;
    mark("OPEN", fd < 0 ? "ERROR" : "AFTER", fd, saved);
    int status = fd < 0 ? 1 : 0;
    if (fd < 0) goto finish;
    if (stage >= 1) {
        struct snd_pcm_hw_params hw;
        hw_config(&hw);
        if (operation(fd, "HW_PARAMS", SNDRV_PCM_IOCTL_HW_PARAMS, &hw) < 0) { status = 1; goto cleanup; }
    }
    if (stage >= 2) {
        struct snd_pcm_sw_params sw = {0};
        sw.period_step = 1;
        sw.avail_min = 1024;
        sw.xfer_align = 1;
        sw.start_threshold = 4097; /* Above 4096-frame buffer: never auto-start on WRITE. */
        sw.stop_threshold = 4096;
        sw.boundary = 4096;
        while (sw.boundary <= (snd_pcm_uframes_t)LONG_MAX / 2 - 4096)
            sw.boundary *= 2;
        if (operation(fd, "SW_PARAMS", SNDRV_PCM_IOCTL_SW_PARAMS, &sw) < 0) { status = 1; goto cleanup; }
    }
    if (stage >= 3 && operation(fd, "PREPARE", SNDRV_PCM_IOCTL_PREPARE, NULL) < 0) { status = 1; goto cleanup; }
    if (stage >= 4) {
        int16_t silence[1024 * 2] = {0};
        struct snd_xferi transfer = {.buf = silence, .frames = 1024};
        if (operation(fd, "WRITE_IOCTL", SNDRV_PCM_IOCTL_WRITEI_FRAMES, &transfer) < 0) { status = 1; goto cleanup; }
        mark("WRITE_RESULT", transfer.result == 1024 ? "AFTER" : "ERROR", (long)transfer.result,
             transfer.result < 0 ? (int)-transfer.result : 0);
        if (transfer.result != 1024) { status = 1; goto cleanup; }
    }
    if (stage >= 5 && operation(fd, "START", SNDRV_PCM_IOCTL_START, NULL) < 0) { status = 1; goto cleanup; }
    if (stage >= 6 && operation(fd, "STOP_DROP", SNDRV_PCM_IOCTL_DROP, NULL) < 0) status = 1;
cleanup:
    mark("CLOSE", "BEFORE", 0, 0);
    int result = close(fd);
    saved = result < 0 ? errno : 0;
    mark("CLOSE", result < 0 ? "ERROR" : "AFTER", result, saved);
    if (result < 0) status = 1;
finish:
    mark("DONE", "AFTER", status, 0);
    if (kmsg_fd >= 0) (void)close(kmsg_fd);
    return status;
}
