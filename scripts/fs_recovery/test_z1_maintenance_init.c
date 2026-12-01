/* Host-only syscall stubs around the actual production implementation.
 * No host mount, mknod, tty open/ioctl, chdir, or exec is possible here.
 */
#define _GNU_SOURCE
#include <assert.h>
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

static int fake_mount(const char *, const char *, const char *, unsigned long, const void *);
static int fake_lstat(const char *, struct stat *);
static int fake_fstat(int, struct stat *);
static int fake_mkdir(const char *, mode_t);
static int fake_mknod(const char *, mode_t, dev_t);
static int fake_statfs(const char *, struct statfs *);
static FILE *fake_fopen(const char *, const char *);
static int fake_nanosleep(const struct timespec *, struct timespec *);
static pid_t fake_setsid(void);
static int fake_open(const char *, int, ...);
static int fake_ioctl(int, unsigned long, ...);
static int fake_tcsetpgrp(int, pid_t);
static int fake_dup2(int, int);
static int fake_fcntl(int, int, ...);
static int fake_close(int);
static int fake_chdir(const char *);
static int fake_execve(const char *, char *const[], char *const[]);
static pid_t fake_waitpid(pid_t, int *, int);

#define mount fake_mount
#define lstat fake_lstat
#define fstat fake_fstat
#define mkdir fake_mkdir
#define mknod fake_mknod
#define statfs(...) fake_statfs(__VA_ARGS__)
#define fopen fake_fopen
#define nanosleep fake_nanosleep
#define setsid fake_setsid
#define open fake_open
#define ioctl fake_ioctl
#define tcsetpgrp fake_tcsetpgrp
#define dup2 fake_dup2
#define fcntl fake_fcntl
#define close fake_close
#define chdir fake_chdir
#define execve fake_execve
#define waitpid fake_waitpid
#define Z1_MAINT_TEST 1
#include "z1_maintenance_init.c"
#undef mount
#undef lstat
#undef fstat
#undef mkdir
#undef mknod
#undef statfs
#undef fopen
#undef nanosleep
#undef setsid
#undef open
#undef ioctl
#undef tcsetpgrp
#undef dup2
#undef fcntl
#undef close
#undef chdir
#undef execve
#undef waitpid

static char mount_text[16384];
static unsigned sleeps, mounts, nodes, ready_after, sys_corrupt, shell_calls;
static unsigned mount_failure, mknod_failure, bad_node, race_node, shell_failure;
static bool oversized_stage;
static unsigned protect_failure;
static char protect_events[16];
static bool dirs[5], added[5];
static pid_t wait_return;
static int wait_status, wait_errno;
static struct { char path[64]; mode_t mode; dev_t dev; } node[8];

static void add_mount(unsigned i, const char *type, const char *opts, const char *super,
                      unsigned maj, unsigned min)
{
    char buf[1024];
    snprintf(buf, sizeof(buf), "%u 1 %u:%u / %s %s - %s source %s\n",
             i + 10, maj, min, mount_paths[i], opts, type, super);
    assert(strlen(mount_text) + strlen(buf) < sizeof(mount_text));
    strcat(mount_text, buf);
    added[i] = true;
}

static void reset(void)
{
    strcpy(mount_text, "1 0 0:1 / / rw - rootfs rootfs rw\n");
    sleeps = mounts = nodes = ready_after = sys_corrupt = shell_calls = 0;
    mount_failure = mknod_failure = bad_node = race_node = shell_failure = 0;
    oversized_stage = false;
    protect_failure = 0;
    protect_events[0] = 0;
    memset(dirs, 0, sizeof(dirs));
    memset(added, 0, sizeof(added));
    memset(node, 0, sizeof(node));
    wait_return = 55;
    wait_status = wait_errno = 0;
}

static int index_dir(const char *path)
{
    for (unsigned i = 0; i < MOUNT_COUNT; ++i)
        if (!strcmp(path, mount_paths[i]))
            return (int)i;
    return -1;
}

static int fake_mount(const char *src, const char *target, const char *type,
                       unsigned long flags, const void *data)
{
    int i = index_dir(target);
    assert(i >= 0);
    ++mounts;
    if (mount_failure == mounts) {
        errno = EIO;
        return -1;
    }
    if (i == SYSTEM) {
        assert(!strcmp(protect_events, "OFSGC"));
        assert(!strcmp(src, "/dev/mmcblk0p4"));
        assert(!strcmp(type, "ext4"));
        assert(flags == (MS_RDONLY | MS_NOSUID | MS_NODEV));
        assert(data && !strcmp(data, "noload"));
        add_mount(i, type, "ro,nosuid,nodev", "ro,noload", 179, 4);
    } else {
        assert(i != STAGING || (data && !strcmp(data, "mode=0700,size=64m")));
        assert(i != PROC || flags == (MS_RDONLY | MS_NOSUID | MS_NOEXEC | MS_NODEV));
        assert(i != SYS || flags == (MS_RDONLY | MS_NOSUID | MS_NOEXEC | MS_NODEV));
        assert(i != DEV || flags == (MS_NOSUID | MS_NOEXEC));
        add_mount(i, type, flags & MS_RDONLY ? "ro,nosuid,nodev,noexec" :
                  i == STAGING ? "rw,nosuid,nodev" : "rw,nosuid",
                  flags & MS_RDONLY ? "ro" : "rw", 0, i + 2);
    }
    return 0;
}

static int fake_lstat(const char *path, struct stat *st)
{
    int i = index_dir(path);
    memset(st, 0, sizeof(*st));
    if (i >= 0 && dirs[i]) {
        st->st_mode = S_IFDIR | 0755;
        return 0;
    }
    for (unsigned n = 0; n < nodes; ++n) {
        if (strcmp(path, node[n].path))
            continue;
        st->st_mode = node[n].mode;
        st->st_rdev = node[n].dev;
        if (bad_node == 1)
            st->st_mode = S_IFREG | 0600;
        if (bad_node == 2)
            st->st_mode = S_IFLNK | 0777;
        if (bad_node == 3)
            st->st_rdev = makedev(179, 99);
        return 0;
    }
    errno = ENOENT;
    return -1;
}

static int fake_mkdir(const char *path, mode_t mode)
{
    int i = index_dir(path);
    assert(i >= 0 && (mode == 0755 || mode == 0700));
    dirs[i] = true;
    return 0;
}

static int fake_fstat(int fd, struct stat *st)
{
    assert(fd == 8);
    strcat(protect_events, "F");
    if (protect_failure == 2) { errno = EIO; return -1; }
    memset(st, 0, sizeof(*st));
    st->st_mode = protect_failure == 3 ? S_IFREG : S_IFBLK;
    st->st_rdev = makedev(179, protect_failure == 8 ? 6 : 4);
    return 0;
}

static int fake_mknod(const char *path, mode_t mode, dev_t dev)
{
    assert(nodes < 8);
    assert((mode & 0777) == 0600);
    if (mknod_failure) {
        errno = EPERM;
        return -1;
    }
    snprintf(node[nodes].path, sizeof(node[nodes].path), "%s", path);
    node[nodes].mode = mode;
    node[nodes].dev = dev;
    ++nodes;
    if (race_node) {
        errno = EEXIST;
        return -1;
    }
    return 0;
}

static int fake_statfs(const char *path, struct statfs *fs)
{
    assert(!strcmp(path, "/proc") || !strcmp(path, STAGE));
    memset(fs, 0, sizeof(*fs));
    if (!strcmp(path, STAGE)) {
        fs->f_type = TMPFS_MAGIC;
        fs->f_bsize = 4096;
        fs->f_blocks = oversized_stage ? 32768 : 16384;
        return 0;
    }
    fs->f_type = added[PROC] ? PROC_SUPER_MAGIC : TMPFS_MAGIC;
    return 0;
}

static FILE *fake_fopen(const char *path, const char *mode)
{
    static char text[96];
    unsigned p;
    int n = 0;
    assert(!strcmp(mode, "re"));
    if (!strcmp(path, "/proc/self/mountinfo"))
        return fmemopen(mount_text, strlen(mount_text), "r");
    if (sleeps < ready_after) {
        errno = ENOENT;
        return NULL;
    }
    if (sscanf(path, "/sys/class/block/mmcblk0p%u/dev%n", &p, &n) == 1 && n && !path[n])
        snprintf(text, sizeof(text), "%u:%u\n", sys_corrupt == 1 ? 180 : 179, p);
    else {
        n = 0;
        if (sscanf(path, "/sys/class/block/mmcblk0p%u/partition%n", &p, &n) != 1 || !n || path[n]) {
            errno = ENOENT;
            return NULL;
        }
        snprintf(text, sizeof(text), "%u\n", sys_corrupt == 2 ? p + 1 : p);
    }
    return fmemopen(text, strlen(text), "r");
}

static int fake_nanosleep(const struct timespec *req, struct timespec *rem)
{
    (void)rem;
    assert(req->tv_sec == 0 && req->tv_nsec == WAIT_NS);
    ++sleeps;
    return 0;
}

static pid_t fake_setsid(void)
{
    ++shell_calls;
    if (shell_failure == 1) { errno = EPERM; return -1; }
    return 99;
}

static int fake_open(const char *path, int flags, ...)
{
    if (!strcmp(path, "/dev/mmcblk0p4")) {
        assert(flags == (O_RDONLY | O_CLOEXEC | O_NOFOLLOW));
        strcat(protect_events, "O");
        if (protect_failure == 1) { errno = EACCES; return -1; }
        return 8;
    }
    assert(!strcmp(path, "/dev/ttyS0"));
    assert(flags == (O_RDWR | O_NOCTTY | O_CLOEXEC | O_NOFOLLOW));
    ++shell_calls;
    if (shell_failure == 2) { errno = ENXIO; return -1; }
    return 9;
}

static int fake_ioctl(int fd, unsigned long request, ...)
{
    if (fd == 8) {
        va_list ap;
        int *ro;
        va_start(ap, request);
        ro = va_arg(ap, int *);
        va_end(ap);
        if (request == BLKROSET) {
            assert(*ro == 1);
            strcat(protect_events, "S");
            if (protect_failure == 4) { errno = EPERM; return -1; }
        } else {
            assert(request == BLKROGET);
            strcat(protect_events, "G");
            if (protect_failure == 5) { errno = EIO; return -1; }
            *ro = protect_failure == 6 ? 0 : 1;
        }
        return 0;
    }
    assert(fd == 9 && request == TIOCSCTTY);
    ++shell_calls;
    if (shell_failure == 3) { errno = EBUSY; return -1; }
    return 0;
}

static int fake_tcsetpgrp(int fd, pid_t p)
{
    assert(fd == 9 && p > 0);
    ++shell_calls;
    return 0;
}

static int fake_dup2(int fd, int dest)
{
    assert(fd == 9 && dest >= 0 && dest <= 2);
    ++shell_calls;
    if (shell_failure == 4) { errno = EBADF; return -1; }
    return dest;
}

static int fake_fcntl(int fd, int cmd, ...)
{
    assert(fd >= 0 && fd <= 2 && cmd == F_SETFD);
    ++shell_calls;
    return 0;
}

static int fake_close(int fd)
{
    if (fd == 8) {
        strcat(protect_events, "C");
        if (protect_failure == 7) { errno = EIO; return -1; }
        return 0;
    }
    assert(fd == 9);
    return 0;
}

static int fake_chdir(const char *path)
{
    assert(!strcmp(path, STAGE));
    ++shell_calls;
    return 0;
}

static int fake_execve(const char *path, char *const argv[], char *const env[])
{
    assert(!strcmp(path, SHELL));
    assert(!strcmp(argv[0], SHELL) && !strcmp(argv[1], "-i") && !argv[2]);
    assert(!strcmp(env[0], "PATH=/system/bin:/system/xbin"));
    assert(!strcmp(env[2], "TMPDIR=" STAGE));
    ++shell_calls;
    errno = ENOEXEC;
    return -1;
}

static pid_t fake_waitpid(pid_t p, int *status, int flags)
{
    assert(p == -1 && flags == 0);
    *status = wait_status;
    errno = wait_errno;
    return wait_return;
}

static unsigned passed;
static void pass(const char *s) { ++passed; printf("PASS %02u %s\n", passed, s); }

int main(void)
{
    struct mounted m[MOUNT_COUNT];
    pid_t shell;
    reset();
    assert(setup() == 0 && mounts == 5 && nodes == 5 && sleeps == 0);
    assert(read_mounts(m) == 0 && mount_valid(SYSTEM, &m[SYSTEM]));
    pass("complete setup only mounts system ro,noload; no userdata/cache mount");
    for (unsigned i = 1; i <= 5; ++i) {
        reset(); mount_failure = i;
        assert(setup() == -1 && mounts == i);
    }
    pass("each of five mount failures stops setup without fallback/retry-rw");
    reset(); add_mount(PROC, "proc", "ro", "ro", 0, 2);
    add_mount(SYS, "sysfs", "ro", "ro", 0, 3);
    add_mount(DEV, "tmpfs", "rw", "rw", 0, 4);
    assert(setup() == 0 && mounts == 2);
    pass("already mounted read-only proc/sys and writable tmpfs dev accepted");
    reset(); add_mount(PROC, "proc", "rw", "rw", 0, 2);
    assert(setup() == -1 && mounts == 0);
    pass("already mounted writable proc rejected");
    reset(); add_mount(DEV, "ext4", "rw", "rw", 179, 9);
    assert(setup() == -1);
    pass("already mounted disk-backed dev rejected");
    reset(); add_mount(SYSTEM, "ext4", "ro", "ro,norecovery", 179, 4);
    assert(setup() == 0 && mounts == 4);
    pass("existing system ro,norecovery accepted (kernel noload alias)");
    for (unsigned t = 0; t < 4; ++t) {
        reset(); add_mount(SYSTEM, t == 3 ? "tmpfs" : "ext4", t == 0 ? "rw" : "ro",
                          t == 1 ? "ro" : "ro,noload", 179, t == 2 ? 3 : 4);
        assert(setup() == -1);
    }
    pass("existing system rejects rw, missing noload, wrong device or type");
    reset(); strcat(mount_text, "20 1 179:6 / /other rw - ext4 alias rw\n");
    assert(setup() == -1 && nodes == 0);
    reset(); strcat(mount_text, "20 1 179:5 / /other ro - ext4 alias ro\n");
    assert(setup() == -1);
    reset(); strcat(mount_text, "20 1 0:9 / /data/nested rw - tmpfs none rw\n");
    assert(setup() == -1);
    reset(); strcat(mount_text, "20 1 0:9 / /cache ro - tmpfs none ro\n");
    assert(setup() == -1);
    pass("userdata/cache alias device mounts and nested mount paths rejected");
    reset(); strcat(mount_text, "20 1 179:4 / /other ro - ext4 alias ro,noload\n");
    assert(setup() == -1);
    pass("system mounted under alternate path rejected");
    reset(); strcat(mount_text, "bad mountinfo\n"); assert(setup() == -1);
    reset(); add_mount(PROC, "proc", "ro", "ro", 0, 2);
    add_mount(PROC, "proc", "ro", "ro", 0, 2);
    assert(setup() == -1);
    pass("malformed or stacked mountinfo fails closed");
    reset(); ready_after = 7;
    assert(wait_partitions() == 0 && sleeps == 7 && nodes == 3);
    pass("delayed sysfs enumeration followed by verified device node creation");
    reset(); ready_after = 1000;
    assert(wait_partitions() == -1 && sleeps == 100 && nodes == 0 && errno == ETIMEDOUT);
    pass("missing sysfs times out after exactly 100 x 200ms, creates no nodes");
    reset(); ready_after = 100;
    assert(wait_partitions() == 0 && sleeps == 100);
    pass("last bounded enumeration attempt can succeed");
    for (unsigned t = 1; t <= 2; ++t) {
        reset(); sys_corrupt = t;
        assert(wait_partitions() == -1 && nodes == 0 && sleeps == 0);
    }
    pass("wrong sysfs device number or partition identity rejected");
    reset(); mknod_failure = 1;
    assert(wait_partitions() == -1 && nodes == 0);
    pass("mknod permission failure stops without system mount");
    for (unsigned t = 1; t <= 3; ++t) {
        reset(); bad_node = t;
        assert(wait_partitions() == -1);
    }
    pass("node readback rejects regular file, symlink and wrong major/minor");
    reset(); race_node = 1;
    assert(wait_partitions() == 0 && nodes == 3);
    pass("devtmpfs creation race EEXIST requires successful node readback");
    reset(); assert(wait_partitions() == 0); nodes = 3;
    assert(wait_partitions() == 0 && nodes == 3);
    pass("existing correct block nodes reused");
    reset(); oversized_stage = true;
    assert(setup() == -1);
    pass("staging tmpfs larger than 64MiB rejected");
    reset();
    assert(protect_system() == 0 && !strcmp(protect_events, "OFSGC"));
    pass("p4 guard uses read-only open, fd identity, BLKROSET/GET, then closes before mount");
    for (unsigned t = 1; t <= 8; ++t) {
        reset(); protect_failure = t;
        assert(setup() == -1 && mounts == 3);
        assert(!added[SYSTEM]);
        if (t == 1)
            assert(!strcmp(protect_events, "O"));
        else
            assert(protect_events[strlen(protect_events) - 1] == 'C');
    }
    pass("p4 open/fstat/wrong type/dev/set/get/readback/close failures prevent system mount");
    reset(); assert(shell_child() == -1 && shell_calls == 12 && errno == ENOEXEC);
    pass("shell setsid/TIOCSCTTY/stdio/TMPDIR then exec failure returns no fallback");
    for (unsigned t = 1; t <= 4; ++t) {
        reset(); shell_failure = t;
        assert(shell_child() == -1);
        assert(shell_calls < 12);
    }
    pass("shell setsid/open/controlling-tty/stdio failures prevent exec");
    reset(); shell = 55; assert(reap(&shell) == 0 && shell == -1);
    shell = 55; wait_status = SIGABRT; assert(reap(&shell) == 0 && shell == -1);
    pass("normal or signalled shell exit requests respawn");
    shell = 66; wait_return = 55; assert(reap(&shell) == 0 && shell == 66);
    pass("orphan child reaped while active shell remains");
    wait_return = -1; wait_errno = EINTR; assert(reap(&shell) == 0 && shell == 66);
    wait_errno = ECHILD; assert(reap(&shell) == -1);
    pass("interrupted wait preserves shell and unexpected ECHILD reported");
    assert(option("ro,noload", "ro") && !option("noro,noload", "ro"));
    char escaped[] = "/a\\040b\\134c";
    assert(unescape(escaped) == 0 && !strcmp(escaped, "/a b\\c"));
    char invalid[] = "/a\\000b"; assert(unescape(invalid) == -1);
    pass("mount option tokens and escaped mount paths parsed exactly");
    printf("RESULT %u groups passed; all privileged host syscalls stubbed\n", passed);
    return 0;
}
