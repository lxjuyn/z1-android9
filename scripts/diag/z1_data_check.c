// Only called by the early storage gate, before Android starts using /data.
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <linux/fs.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/wait.h>
#include <unistd.h>
#include "frame.h"

#define DEV "/dev/block/mmcblk0p6"
#define TOOL "/system/bin/e2fsck"
#define REPAIR 10
#define BLOCK 8

// MT6572 is little endian. Reject unknown formats, impossible geometry and
// unsupported states instead of passing arbitrary media to a repair tool.
static int inspect(const unsigned char *sb, uint64_t bytes)
{
    uint16_t magic, state;
    uint32_t shift, incompat, low, high;
    memcpy(&magic, sb+56, 2);
    memcpy(&state, sb+58, 2);
    memcpy(&shift, sb+24, 4);
    memcpy(&incompat, sb+96, 4);
    memcpy(&low, sb+4, 4);
    memcpy(&high, sb+336, 4);
    uint64_t blocks = low;
    if (incompat & 0x80) blocks |= (uint64_t)high << 32;
    if (magic != 0xef53 || shift > 2 || !(incompat & 0x40) ||
        blocks < 1024 || blocks > (bytes >> (10+shift)) ||
        (state & ~7U) || (incompat & 8)) return BLOCK;
    return state != 1 || (incompat & 4) ? REPAIR : 0;
}

static int check_device(void)
{
    // O_EXCL on a block device fails when mounted, including via aliases.
    int fd = open(DEV, O_RDONLY | O_EXCL | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return BLOCK;
    struct stat st;
    uint64_t bytes;
    int ro;
    unsigned char sb[1024];
    unsigned int maj, min;
    FILE *id = fopen("/sys/class/block/mmcblk0p6/dev", "r");
    int rc = BLOCK;
    if (id && fscanf(id, "%u:%u", &maj, &min) == 2 &&
        !fstat(fd, &st) && S_ISBLK(st.st_mode) &&
        major(st.st_rdev) == maj && minor(st.st_rdev) == min &&
        !ioctl(fd, BLKGETSIZE64, &bytes) && !ioctl(fd, BLKROGET, &ro) && !ro &&
        pread(fd, sb, sizeof(sb), 1024) == sizeof(sb))
        rc = inspect(sb, bytes);
    if (id) fclose(id);
    close(fd);
    return rc;
}

// Paint only the active 240x320 RGB565 viewport, then restore its old pixels.
// Failure to access the optional early panel must not block storage recovery.
static void *mapped;
static unsigned char *screen;
static unsigned char saved[320][480];
static struct fb_fix_screeninfo fix;
static void show(void)
{
    int fd = open("/dev/graphics/fb0", O_RDWR | O_CLOEXEC);
    if (fd < 0) fd = open("/dev/fb0", O_RDWR | O_CLOEXEC);
    if (fd < 0) return;
    struct fb_var_screeninfo v;
    if (ioctl(fd, FBIOGET_VSCREENINFO, &v) || ioctl(fd, FBIOGET_FSCREENINFO, &fix) ||
        fix.type != FB_TYPE_PACKED_PIXELS || fix.visual != FB_VISUAL_TRUECOLOR ||
        v.nonstd || v.grayscale || v.bits_per_pixel != 16 || v.xres != 240 || v.yres != 320 ||
        v.red.offset != 11 || v.green.offset != 5 || v.blue.offset != 0 ||
        v.red.length != 5 || v.green.length != 6 || v.blue.length != 5 ||
        v.xoffset || fix.line_length < 480 || fix.line_length > 4096 ||
        (uint64_t)v.yoffset + 320 > v.yres_virtual ||
        (uint64_t)v.yoffset + 320 > fix.smem_len / fix.line_length) {
        close(fd);
        return;
    }
    mapped = mmap(NULL, fix.smem_len, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (mapped == MAP_FAILED) return;
    screen = (unsigned char *)mapped + v.yoffset * fix.line_length;
    for (int y=0; y<320; y++) {
        memcpy(saved[y], screen + y*fix.line_length, 480);
        memcpy(screen + y*fix.line_length, frame + y*480, 480);
    }
}

static int repair(void)
{
    if (access(TOOL, X_OK)) return BLOCK;
    pid_t pid = fork();
    if (!pid) {
        execl(TOOL, TOOL, "-f", "-p", DEV, (char *)NULL);
        _exit(BLOCK);
    }
    int status, rc = BLOCK;
    if (pid > 0) {
        // Fast journal replay should not flash the optimization page.
        // Run fsck immediately. Only paint if the child is still running.
        pid_t got;
        for (unsigned tick = 0; ; tick++) {
            do { got = waitpid(pid, &status, WNOHANG); } while (got < 0 && errno == EINTR);
            if (got != 0) break;
            if (tick == 15) {
                show();
                do { got = waitpid(pid, &status, 0); } while (got < 0 && errno == EINTR);
                break;
            }
            usleep(100000);
        }
        if (got == pid && WIFEXITED(status)) rc = WEXITSTATUS(status);
    }
    if (screen) {
        for (int y=0; y<320; y++) memcpy(screen + y*fix.line_length, saved[y], 480);
        munmap(mapped, fix.smem_len);
    }
    return rc;
}

int main(void)
{
    int rc = check_device();
    if (rc != REPAIR) return rc;
    int log = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
    if (log >= 0) dprintf(log, "<5>[z1data] ext4 recovery needed on p6\n");
    rc = repair();
    if (log >= 0) dprintf(log, "<5>[z1data] e2fsck=%d display=%d\n", rc, !!screen);
    if (rc != 0 && rc != 1) return rc == 2 || rc == 3 ? 2 : BLOCK;
    return check_device() == 0 ? 0 : BLOCK;
}
