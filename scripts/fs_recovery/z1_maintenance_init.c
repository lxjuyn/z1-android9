/* SPDX-License-Identifier: MIT
 * Z1 maintenance PID1. No Android init, fsck, journal replay or block writes.
 * Boot integration replaces /sbin/z1_charge_ui; the DTS rdinit stays unchanged.
 * --help and --self-check never run setup, including under qemu-user.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <linux/magic.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/statfs.h>
#include <sys/sysmacros.h>
#include <sys/types.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

#define Z1_VERSION "z1-maintenance-init/1"
#define WAIT_TRIES 101U
#define WAIT_NS 200000000L
#define STAGE "/dev/z1stage"
#define SHELL "/system/bin/sh"

static void note(const char *fmt, ...)
{
    va_list ap;
    fputs("[z1maint] ", stderr);
    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
    fputc('\n', stderr);
    fflush(stderr);
}

static int fail(const char *what)
{
    note("FAIL %s: %s", what, strerror(errno));
    return -1;
}

static bool option(const char *list, const char *name)
{
    size_t n = strlen(name);
    const char *p = list;
    while (*p) {
        const char *end = strchr(p, ',');
        size_t len = end ? (size_t)(end - p) : strlen(p);
        if (len == n && !memcmp(p, name, n))
            return true;
        if (!end)
            break;
        p = end + 1;
    }
    return false;
}

/* mountinfo escapes whitespace and backslash, never follow path symlinks. */
static int unescape(char *s)
{
    char *out = s;
    while (*s) {
        if (*s == '\\') {
            unsigned v;
            if (s[1] < '0' || s[1] > '7' || !s[2] || !s[3] ||
                s[2] < '0' || s[2] > '7' || s[3] < '0' || s[3] > '7')
                return -1;
            v = (unsigned)(s[1] - '0') * 64 + (s[2] - '0') * 8 + s[3] - '0';
            if (!v || v > 255)
                return -1;
            *out++ = (char)v;
            s += 4;
        } else {
            *out++ = *s++;
        }
    }
    *out = 0;
    return 0;
}

struct mounted {
    unsigned count, maj, min;
    char type[32], opts[256], super[512];
};

enum { PROC, SYS, DEV, SYSTEM, STAGING, MOUNT_COUNT };
static const char *const mount_paths[MOUNT_COUNT] = {
    "/proc", "/sys", "/dev", "/system", STAGE
};

static bool below(const char *path, const char *root)
{
    size_t n = strlen(root);
    return !strncmp(path, root, n) && (!path[n] || path[n] == '/');
}

/* Every setup/restart rechecks device numbers, so alternate mount paths fail. */
static int read_mounts(struct mounted m[MOUNT_COUNT])
{
    FILE *f;
    char line[8192];
    int result = -1;
    memset(m, 0, sizeof(*m) * MOUNT_COUNT);
    f = fopen("/proc/self/mountinfo", "re");
    if (!f)
        return fail("read mountinfo");
    while (fgets(line, sizeof(line), f)) {
        char *v[80], *save = NULL, *p;
        unsigned n = 0, sep, a, b;
        char trailing;
        if (!strchr(line, '\n')) {
            errno = EOVERFLOW;
            goto bad;
        }
        for (p = strtok_r(line, " \n", &save); p; p = strtok_r(NULL, " \n", &save)) {
            if (n == sizeof(v) / sizeof(v[0])) {
                errno = EOVERFLOW;
                goto bad;
            }
            v[n++] = p;
        }
        for (sep = 6; sep < n && strcmp(v[sep], "-"); ++sep)
            ;
        if (n < 10 || sep + 4 != n ||
            sscanf(v[2], "%u:%u%c", &a, &b, &trailing) != 2 || unescape(v[4])) {
            errno = EINVAL;
            goto bad;
        }
        if ((a == 179 && (b == 5 || b == 6)) ||
            below(v[4], "/data") || below(v[4], "/cache")) {
            note("UNSAFE mounted userdata/cache: %u:%u at %s", a, b, v[4]);
            errno = EBUSY;
            goto bad;
        }
        if (a == 179 && b == 4 && strcmp(v[4], "/system")) {
            note("UNSAFE system partition mounted at %s", v[4]);
            errno = EBUSY;
            goto bad;
        }
        for (unsigned i = 0; i < MOUNT_COUNT; ++i) {
            if (strcmp(v[4], mount_paths[i]))
                continue;
            if (++m[i].count != 1 || strlen(v[sep + 1]) >= sizeof(m[i].type) ||
                strlen(v[5]) >= sizeof(m[i].opts) ||
                strlen(v[sep + 3]) >= sizeof(m[i].super)) {
                errno = EINVAL;
                goto bad;
            }
            m[i].maj = a;
            m[i].min = b;
            strcpy(m[i].type, v[sep + 1]);
            strcpy(m[i].opts, v[5]);
            strcpy(m[i].super, v[sep + 3]);
        }
    }
    if (ferror(f))
        goto bad;
    result = 0;
    goto done;
bad:
    fail("mount safety check");
done:
    fclose(f);
    return result;
}

static int directory(const char *path, mode_t mode)
{
    struct stat st;
    if (lstat(path, &st)) {
        if (errno != ENOENT || mkdir(path, mode))
            return fail(path);
        if (lstat(path, &st))
            return fail(path);
    }
    if (!S_ISDIR(st.st_mode)) {
        errno = ENOTDIR;
        return fail(path);
    }
    return 0;
}

static bool mount_valid(unsigned i, const struct mounted *m)
{
    bool ro = option(m->opts, "ro") && !option(m->opts, "rw");
    if (m->count != 1)
        return false;
    switch (i) {
    case PROC: return !strcmp(m->type, "proc") && ro;
    case SYS: return !strcmp(m->type, "sysfs") && ro;
    case DEV: return (!strcmp(m->type, "devtmpfs") || !strcmp(m->type, "tmpfs")) &&
                     option(m->opts, "rw") && !ro;
    case SYSTEM:
        return m->maj == 179 && m->min == 4 && !strcmp(m->type, "ext4") && ro &&
            option(m->super, "ro") &&
            (option(m->super, "noload") || option(m->super, "norecovery"));
    case STAGING: return !strcmp(m->type, "tmpfs") && option(m->opts, "rw") &&
                        option(m->opts, "nosuid") && option(m->opts, "nodev");
    default: return false;
    }
}

static int ensure_mount(unsigned i, const char *src, const char *type,
                        unsigned long flags, const char *data)
{
    struct mounted m[MOUNT_COUNT];
    if (directory(mount_paths[i], i == STAGING ? 0700 : 0755) || read_mounts(m))
        return -1;
    if (!m[i].count) {
        if (mount(src, mount_paths[i], type, flags, data))
            return fail(mount_paths[i]);
        if (read_mounts(m))
            return -1;
    }
    if (!mount_valid(i, &m[i])) {
        errno = EINVAL;
        return fail("unexpected existing/new mount");
    }
    if (i == STAGING) {
        struct statfs fs;
        if (statfs(STAGE, &fs))
            return fail("statfs staging tmpfs");
        if ((unsigned long)fs.f_type != TMPFS_MAGIC || fs.f_bsize <= 0 ||
            !fs.f_blocks || fs.f_blocks > 67108864ULL / (unsigned long)fs.f_bsize) {
            errno = EINVAL;
            return fail("staging tmpfs must be bounded to at most 64MiB");
        }
    }
    note("mount verified %s type=%s options=%s super=%s", mount_paths[i],
         m[i].type, m[i].opts, m[i].super);
    return 0;
}

static int ensure_node(const char *path, mode_t kind, unsigned maj, unsigned min)
{
    struct stat st;
    if (lstat(path, &st)) {
        if (errno != ENOENT)
            return fail(path);
        if (mknod(path, kind | 0600, makedev(maj, min)) && errno != EEXIST)
            return fail(path);
        if (lstat(path, &st))
            return fail(path);
    }
    if ((st.st_mode & S_IFMT) != kind || major(st.st_rdev) != maj || minor(st.st_rdev) != min) {
        errno = ENODEV;
        return fail(path);
    }
    note("node verified %s %u:%u", path, maj, min);
    return 0;
}

/* 0=not enumerated, 1=matching live sysfs partition, -1=bad metadata. */
static int partition_present(unsigned part)
{
    char path[128], line[96], extra;
    unsigned a, b, p;
    FILE *f;
    snprintf(path, sizeof(path), "/sys/class/block/mmcblk0p%u/dev", part);
    f = fopen(path, "re");
    if (!f) {
        if (errno == ENOENT)
            return 0;
        return fail(path);
    }
    bool got = fgets(line, sizeof(line), f) != NULL;
    fclose(f);
    if (!got || sscanf(line, "%u:%u %c", &a, &b, &extra) != 2 || a != 179 || b != part) {
        errno = ENODEV;
        return fail(path);
    }
    snprintf(path, sizeof(path), "/sys/class/block/mmcblk0p%u/partition", part);
    f = fopen(path, "re");
    if (!f) {
        if (errno == ENOENT)
            return 0;
        return fail(path);
    }
    got = fgets(line, sizeof(line), f) != NULL;
    fclose(f);
    if (!got || sscanf(line, "%u %c", &p, &extra) != 1 || p != part) {
        errno = ENODEV;
        return fail(path);
    }
    return 1;
}

static void delay(long ns)
{
    struct timespec t = { .tv_sec = ns / 1000000000L, .tv_nsec = ns % 1000000000L };
    while (nanosleep(&t, &t) && errno == EINTR)
        ;
}

static int wait_partitions(void)
{
    for (unsigned attempt = 0; attempt < WAIT_TRIES; ++attempt) {
        bool all = true;
        for (unsigned p = 4; p <= 6; ++p) {
            int r = partition_present(p);
            if (r < 0)
                return -1;
            if (!r)
                all = false;
        }
        if (all) {
            for (unsigned p = 4; p <= 6; ++p) {
                char path[64];
                snprintf(path, sizeof(path), "/dev/mmcblk0p%u", p);
                if (ensure_node(path, S_IFBLK, 179, p))
                    return -1;
            }
            return 0;
        }
        if (attempt + 1 < WAIT_TRIES)
            delay(WAIT_NS);
    }
    errno = ETIMEDOUT;
    return fail("mmcblk0p4/p5/p6 enumeration (20 seconds)");
}

/* ext4 ro+noload can still attempt orphan cleanup; block RO forbids writes.
 * Only the in-kernel p4 read-only flag changes; no p5/p6 flag or block content.
 */
static int protect_system(void)
{
    struct stat st;
    int ro = 1, fd, saved;
    const char *error = NULL;
    fd = open("/dev/mmcblk0p4", O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0)
        return fail("open system for block read-only guard");
    if (fstat(fd, &st))
        error = "fstat system block device";
    else if (!S_ISBLK(st.st_mode) || major(st.st_rdev) != 179 || minor(st.st_rdev) != 4) {
        errno = ENODEV;
        error = "system fd must be block 179:4";
    } else if (ioctl(fd, BLKROSET, &ro))
        error = "BLKROSET system read-only";
    else {
        ro = 0;
        if (ioctl(fd, BLKROGET, &ro))
            error = "BLKROGET system read-only";
        else if (ro != 1) {
            errno = EROFS;
            error = "system block read-only guard did not stick";
        }
    }
    saved = errno;
    if (close(fd) && !error)
        return fail("close system guard fd");
    if (error) {
        errno = saved;
        return fail(error);
    }
    note("system block 179:4 BLKROSET=1 verified by BLKROGET before mount");
    return 0;
}

static int setup(void)
{
    struct statfs fs;
    struct mounted m[MOUNT_COUNT];
    unsigned long safe = MS_NOSUID | MS_NOEXEC | MS_NODEV;
    if (directory("/proc", 0755))
        return -1;
    if (statfs("/proc", &fs))
        return fail("statfs /proc");
    if ((unsigned long)fs.f_type != PROC_SUPER_MAGIC &&
        mount("proc", "/proc", "proc", MS_RDONLY | safe, NULL))
        return fail("mount proc");
    if (read_mounts(m) || !mount_valid(PROC, &m[PROC])) {
        errno = EINVAL;
        return fail("read-only proc verification");
    }
    if (ensure_mount(SYS, "sysfs", "sysfs", MS_RDONLY | safe, NULL) ||
        ensure_mount(DEV, "devtmpfs", "devtmpfs", MS_NOSUID | MS_NOEXEC, "mode=0755") ||
        ensure_node("/dev/null", S_IFCHR, 1, 3) ||
        ensure_node("/dev/ttyS0", S_IFCHR, 4, 64) ||
        wait_partitions() ||
        protect_system() ||
        ensure_mount(SYSTEM, "/dev/mmcblk0p4", "ext4", MS_RDONLY | MS_NOSUID | MS_NODEV, "noload") ||
        ensure_mount(STAGING, "tmpfs", "tmpfs", MS_NOSUID | MS_NODEV, "mode=0700,size=64m"))
        return -1;
    return 0;
}

static void show_file(const char *path)
{
    char buf[512];
    FILE *f = fopen(path, "re");
    note("BEGIN %s", path);
    if (!f) {
        fail(path);
        return;
    }
    for (unsigned n = 0; n < 128 && fgets(buf, sizeof(buf), f); ++n)
        fputs(buf, stderr);
    fclose(f);
    note("END %s", path);
}

static int shell_child(void)
{
    int fd;
    static char *const argv[] = { SHELL, "-i", NULL };
    static char *const env[] = {
        "PATH=/system/bin:/system/xbin", "HOME=" STAGE, "TMPDIR=" STAGE,
        "TMP=" STAGE, "TEMP=" STAGE, "ANDROID_ROOT=/system", "TERM=vt100",
        "ENV=/dev/null", "PS1=z1-maint# ", NULL
    };
    const int defaults[] = { SIGCHLD, SIGINT, SIGQUIT, SIGHUP, SIGTERM,
                             SIGTSTP, SIGTTIN, SIGTTOU, SIGPIPE };
    sigset_t empty;
    for (unsigned i = 0; i < sizeof(defaults) / sizeof(defaults[0]); ++i)
        if (signal(defaults[i], SIG_DFL) == SIG_ERR)
            return fail("reset child signal");
    sigemptyset(&empty);
    if (sigprocmask(SIG_SETMASK, &empty, NULL) || setsid() < 0)
        return fail("shell session");
    fd = open("/dev/ttyS0", O_RDWR | O_NOCTTY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0)
        return fail("open ttyS0");
    if (ioctl(fd, TIOCSCTTY, 0) || tcsetpgrp(fd, getpgrp())) {
        close(fd);
        return fail("acquire controlling ttyS0");
    }
    for (int n = 0; n < 3; ++n) {
        if (dup2(fd, n) < 0 || fcntl(n, F_SETFD, 0) < 0) {
            close(fd);
            return fail("shell stdio");
        }
    }
    if (fd > 2)
        close(fd);
    if (chdir(STAGE))
        return fail("shell cwd");
    execve(SHELL, argv, env);
    return fail("exec /system/bin/sh (no Android fallback)");
}

/* One reaping event, also used by the fault harness to test shell restarts. */
static int reap(pid_t *shell)
{
    int status;
    pid_t p = waitpid(-1, &status, 0);
    if (p < 0) {
        if (errno == EINTR)
            return 0;
        return fail("waitpid");
    }
    note("reaped pid=%ld status=0x%x%s", (long)p, status, p == *shell ? " (shell)" : "");
    if (p == *shell)
        *shell = -1;
    return 0;
}

static void hold(void)
{
    note("HOLD: Android remains stopped; no repair/format/fsck; no fallback. PID1 stays alive.");
    for (;;) {
        int status;
        while (waitpid(-1, &status, WNOHANG) > 0)
            note("reaped child while holding");
        delay(1000000000L);
    }
}

#ifndef Z1_MAINT_TEST
int main(int argc, char **argv)
{
    struct utsname u;
    struct mounted m[MOUNT_COUNT];
    pid_t shell = -1;
    if (argc == 2 && (!strcmp(argv[1], "--help") || !strcmp(argv[1], "--self-check"))) {
        puts(Z1_VERSION "\nPID1-only maintenance; /system ext4 ro,noload; userdata/cache unmounted.\n"
             "Only --help/--self-check are safe outside PID1. No fsck/format/repair is automatic.");
        return 0;
    }
    if (getpid() != 1) {
        note("Refusing setup: must be PID1; use --help or --self-check for harmless inspection.");
        return 2;
    }
    umask(077);
    note("%s PID1 starting; Android init will not execute", Z1_VERSION);
    if (argc != 1) {
        note("Unexpected arguments; refusing setup");
        hold();
    }
    if (setup())
        hold();
    if (!uname(&u))
        note("kernel=%s %s machine=%s", u.sysname, u.release, u.machine);
    show_file("/proc/cmdline");
    show_file("/proc/partitions");
    show_file("/proc/self/mountinfo");
    note("READY: root shell on ttyS0; /system=ro,noload; /data and /cache UNMOUNTED; "
         "TMPDIR=" STAGE " (64MiB tmpfs). No automated filesystem check or repair.");
    for (;;) {
        if (shell < 0) {
            bool safe = read_mounts(m) == 0;
            for (unsigned i = 0; safe && i < MOUNT_COUNT; ++i)
                safe = mount_valid(i, &m[i]);
            if (!safe) {
                note("Refusing shell restart after mount safety changed");
                hold();
            }
            shell = fork();
            if (!shell) {
                shell_child();
                _exit(127);
            }
            if (shell < 0) {
                fail("fork shell");
                delay(1000000000L);
                continue;
            }
            note("shell pid=%ld", (long)shell);
        }
        if (reap(&shell)) {
            /* ECHILD should not occur, but keep PID1 alive and retry safely. */
            shell = -1;
        }
        if (shell < 0)
            delay(1000000000L);
    }
}
#endif
