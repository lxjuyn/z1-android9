// Android 9 early boot. Process age instead of accumulated pidof hits.
#include <dirent.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#ifdef __ANDROID__
#include <sys/system_properties.h>
#endif

static bool old_compiler(const char *stat, unsigned long long now, long hz)
{
    const char *name = strchr(stat, '(');
    if (!name || (strncmp(name, "(dex2oat) ", 10) &&
                  strncmp(name, "(dex2oatd) ", 11))) return false;
    const char *s = strchr(name, ')') + 2;
    if (*s == 'Z' || *s == 'X') return false;
    for (int field = 3; field < 22; field++) {
        s = strchr(s, ' ');
        if (!s) return false;
        s++;
    }
    char *end;
    unsigned long long start = strtoull(s, &end, 10);
    return hz > 0 && start && end != s && *end == ' ' &&
           start < now && now - start > (unsigned long long)hz;
}

#ifdef __ANDROID__
static int compiler(void)
{
    struct timespec ts;
    long hz = sysconf(_SC_CLK_TCK);
    if (hz <= 0 || clock_gettime(CLOCK_BOOTTIME, &ts)) return 0;
    unsigned long long now = (unsigned long long)ts.tv_sec * hz +
                             (unsigned long long)ts.tv_nsec * hz / 1000000000;
    DIR *d = opendir("/proc");
    if (!d) return 0;
    struct dirent *e;
    int pid = 0;
    while ((e = readdir(d))) {
        if (e->d_name[0] < '1' || e->d_name[0] > '9') continue;
        char path[48], buf[512];
        int id = atoi(e->d_name);
        snprintf(path, sizeof(path), "%d/stat", id);
        int fd = openat(dirfd(d), path, O_RDONLY | O_CLOEXEC);
        if (fd < 0) continue;
        ssize_t n = read(fd, buf, sizeof(buf)-1);
        close(fd);
        if (n <= 0) continue;
        buf[n] = 0;
        if (old_compiler(buf, now, hz)) { pid = id; break; }
    }
    closedir(d);
    return pid;
}

static bool prop(const char *key, const char *wanted)
{
    char value[PROP_VALUE_MAX] = {};
    __system_property_get(key, value);
    return strcmp(value, wanted) == 0;
}

static bool booting(void)
{
    return !prop("service.bootanim.exit", "1") && !prop("sys.boot_completed", "1") &&
           prop("sys.powerctl", "");
}

int main(void)
{
    if (access("/dev/z1normal.zip", R_OK) || access("/dev/z1opt.zip", R_OK)) return 1;
    bool showing = false;
    int log = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
    while (booting()) {
        int pid = compiler();
        if ((pid != 0) != showing && booting()) {
            const char *src = pid ? "/dev/z1opt.zip" : "/dev/z1normal.zip";
            if (symlink(src, "/dev/z1next") || rename("/dev/z1next", "/dev/z1cover.zip"))
                return 2;
            if (log >= 0) dprintf(log, "<6>[z1artwatch] movie=%s compiler=%d\n",
                                  pid ? "opt" : "normal", pid);
            if (prop("init.svc.bootanim", "running") && booting() &&
                __system_property_set("ctl.restart", "bootanim")) return 3;
            if (!pid) break;
            showing = true;
        }
        usleep(200000);
    }
    return 0;
}
#endif
