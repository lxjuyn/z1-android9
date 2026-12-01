/*
 * z1hwc2 — HWC2 hardware composer for the Z1 (MT6572 + mediatek-drm).
 *
 * Rewrite 2026-11-10.  The previous revision could never be loaded: it did not
 * implement HWC2_FUNCTION_CREATE_VIRTUAL_DISPLAY, and the HIDL passthrough
 * implementation (vendor/lib/hw/android.hardware.graphics.composer@2.1-impl.so)
 * rejects the module at ComposerHal::init() when any of the functions it
 * dispatches is NULL ("failed to get hwcomposer2 function 3").  This revision
 * implements every HWC2 2.1 function descriptor.
 *
 * Data path
 * ---------
 *   SurfaceFlinger --HIDL composer 2.1--> this HAL --DRM atomic--> MT6572 OVL
 *   plane 0 : client target (GPU-composited bottom layer)
 *   plane 1..N : HWC2_COMPOSITION_DEVICE layers, bottom-to-top, private copies
 *
 * Hard kernel constraints (verified against fork_linux/drivers/gpu/drm/mediatek):
 *  - zpos is immutable and equals the plane index; compositing order == plane order.
 *  - no scaling: src(crop) size must equal dst(display frame) size.
 *  - per-plane position IS supported (OVL_Lx_OFFSET gets (y << 16) | x).
 *  - a plane that is not part of a commit keeps scanning its old buffer, so
 *    unused planes must be disabled explicitly (FB_ID = 0, CRTC_ID = 0).
 *  - every plane scans a HAL-owned contiguous dumb buffer. Producer buffers
 *    are copied after their acquire fences complete. This also protects the
 *    Android 9 present-error path, which can release a producer's prior buffer.
 *
 * Composition policy
 * ------------------
 * The client target is always the bottom-most plane, therefore CLIENT layers
 * must form the bottom of the z order and DEVICE layers a contiguous top
 * suffix.  validateDisplay() walks from the top of the stack downwards and
 * keeps layers DEVICE while (a) they are deviceable, (b) no CLIENT layer is
 * above them and (c) planes remain; everything below is demoted to CLIENT.
 * Per the HWC2 contract the device may only *demote* DEVICE/CURSOR layers, and
 * must never touch layers the client already marked CLIENT.
 *
 * Layers that arrive with HWC2_COMPOSITION_INVALID (first frame) are assigned
 * a type and reported through getChangedCompositionTypes(): Android 9
 * SurfaceFlinger defaults every layer to INVALID and relies on the HAL to make
 * the first decision (Layer.h: HWCInfo::compositionType(Composition::Invalid)).
 *
 * Fences
 * ------
 * KMS OUT_FENCE_PTR supplies the completion fence for each atomic commit.
 * Source reads finish before return, so HWC2 release fences can be -1.
 * The present fence is a real KMS completion, never a timer or a future frame.
 * Private copy slots and retired FBs remain pinned until their commit completes.
 * Any lost completion freezes private scanout; no producer buffer stays pinned
 * merely because SurfaceFlinger is told that a present failed.
 *
 * Diagnostics: klog() writes to /dev/kmsg, which is the only log channel that
 * reliably reaches the board's UART.  Verbosity follows the system property
 * debug.z1.hwc.verbose (0=errors, 1=summary, 2=per layer, 3=per plane state).
 */

#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <poll.h>
#include <pthread.h>
#include <time.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include <algorithm>
#include <atomic>
#include <map>
#include <type_traits>
#include <vector>

#include <sys/ioctl.h>
#include <linux/sync_file.h>
#include <sys/mman.h>
#include <sys/stat.h>
/*
 * The build shadows <log/log.h> with a no-op stub (scripts/hal_stub/log/log.h)
 * that redefines the ANDROID_LOG_* enum, so including <android/log.h> here
 * clashes.  Declare liblog's entry point directly: it is exported by
 * /system/lib/liblog.so, which is already in NEEDED.
 */
extern "C" int __android_log_write(int prio, const char *tag, const char *text);

/* android/log.h priorities; spelled out because this tree builds against a
 * reduced <log/log.h> shim. */
#define Z1_LOG_DEBUG 3
#define Z1_LOG_INFO 4
#define Z1_LOG_WARN 5
#define Z1_LOG_ERROR 6
#include <sys/types.h>
#include <sys/system_properties.h>

#include <hardware/hardware.h>
#include <hardware/hwcomposer2.h>
#include <hardware/hwcomposer_defs.h>

#include <cutils/native_handle.h>

#include <xf86drm.h>
#include <xf86drmMode.h>
#include <drm_fourcc.h>

#include <linux/dma-buf.h>

#include "z1_policy.h"

#define LOG_TAG "z1hwc2"
#include <log/log.h>

#define Z1_HWC_VERSION "2026-11-23-r25-wake"
#define Z1_BACKLIGHT_PATH "/sys/class/leds/lcd-backlight/brightness"
#define Z1_BACKLIGHT_MAX_PATH "/sys/class/leds/lcd-backlight/max_brightness"
#define Z1_DISPLAY_BLANK_PATH "/sys/class/leds/lcd-backlight/display_blank"

/* ------------------------------------------------------------ constants --- */

/* android_pixel_format_t — the stub header tree does not carry
 * <system/graphics.h>, so name the values we care about locally. */
#ifndef HAL_PIXEL_FORMAT_RGBA_8888
#define HAL_PIXEL_FORMAT_RGBA_8888 1
#define HAL_PIXEL_FORMAT_RGBX_8888 2
#define HAL_PIXEL_FORMAT_RGB_888   3
#define HAL_PIXEL_FORMAT_RGB_565   4
#define HAL_PIXEL_FORMAT_BGRA_8888 5
#endif

/* hwc2_blend_mode_t (hwcomposer2.h already defines these). */
#ifndef HWC2_BLEND_MODE_INVALID
#define HWC2_BLEND_MODE_INVALID      0
#define HWC2_BLEND_MODE_NONE         1
#define HWC2_BLEND_MODE_PREMULTIPLIED 2
#define HWC2_BLEND_MODE_COVERAGE     3
#endif

/* drm_blend.h mode values (stable kernel ABI). */
#define Z1_DRM_BLEND_PREMULTI    0
#define Z1_DRM_BLEND_COVERAGE    1
#define Z1_DRM_BLEND_PIXEL_NONE  2

#define Z1_HANDLE_MAGIC 0x3141592
#define Z1_MAX_PLANES   8
#define Z1_MAX_LAYERS   32

/* gralloc private_handle_t — must stay byte-identical to
 * z1a9_gpt/graphics/gralloc/gralloc_priv.h (64 bytes, numFds=1, numInts=12). */
struct z1_handle {
	int version;
	int numFds;
	int numInts;
	int fd;
	int magic;
	int flags;
	int size;
	int offset;
	uint64_t base __attribute__((aligned(8)));
	int pid;
	int width;
	int height;
	int stride;	/* pixels */
	int format;	/* HAL_PIXEL_FORMAT_* */
	int reserved;
};

/*
 * ABI self-checks.  A wrong struct layout would be invisible at compile time
 * but fatal at run time: the composer HIDL adapter calls getFunction() at
 * byte offset 68 of our hwc2_device_t and close() at 60 of hw_device_t (both
 * confirmed in android.hardware.graphics.composer@2.1-impl.so), and the HAL
 * parses gralloc's private_handle_t by hand.
 */
static_assert(sizeof(hw_device_t) == 64, "hw_device_t must be 64 bytes");
static_assert(offsetof(hw_device_t, close) == 60, "close() must be at 60");
static_assert(offsetof(hwc2_device_t, getCapabilities) == 64,
	      "getCapabilities() must be at 64");
static_assert(offsetof(hwc2_device_t, getFunction) == 68,
	      "getFunction() must be at 68");
static_assert(sizeof(struct z1_handle) == 64,
	      "gralloc private_handle_t must be 64 bytes");
static_assert(offsetof(struct z1_handle, fd) == 12, "handle.fd must be at 12");
static_assert(offsetof(struct z1_handle, width) == 44,
	      "handle.width must be at 44");
static_assert(offsetof(struct z1_handle, height) == 48,
	      "handle.height must be at 48");
static_assert(offsetof(struct z1_handle, stride) == 52,
	      "handle.stride must be at 52");
static_assert(offsetof(struct z1_handle, format) == 56,
	      "handle.format must be at 56");

/* --------------------------------------------------------------- logging --- */

static int g_verbose = 1;

/*
 * /dev/kmsg applies the printk ratelimit to userspace writes as well
 * (~10 messages per 5 s), and a dropped message is gone for good -- which is
 * how a chatty HAL ends up blind in the field.  So the HAL keeps its own,
 * stricter budget (5 lines/s) and reports how many lines it had to drop.
 */
static void klog_raw(int fd, const char *buf)
{
	size_t n = strlen(buf);

	if (n == 0)
		return;
	if (n > 900)
		n = 900;
	if (write(fd, buf, n) < 0) {
		/* kmsg full or unavailable: stay silent */
	}
}

static void klogf(int level, const char *fmt, ...)
{
	static int fd = -2;
	static long last_sec;
	static int used;
	static int dropped;
	struct timespec ts;
	char buf[512];
	va_list ap;
	int n;

	if (level > g_verbose)
		return;
	/*
	 * The composer service runs as `system` and /dev/kmsg is root-only, so
	 * the kernel log is only a bonus (it works when the HAL is run by hand
	 * as root).  logd is the channel that always works, and this image's
	 * /z1_klog_relay.sh mirrors logcat to the serial console, so `logcat -s
	 * z1hwc2` and the serial capture both see every line.
	 */
	if (fd == -2)
		fd = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
	clock_gettime(CLOCK_MONOTONIC, &ts);
	if (ts.tv_sec != last_sec) {
		last_sec = ts.tv_sec;
		used = 0;
		if (dropped) {
			char note[96];

			snprintf(note, sizeof(note),
				 "z1hwc2: (%d earlier line(s) dropped by klog budget)",
				 dropped);
			__android_log_write(Z1_LOG_WARN, "z1hwc2", note);
			dropped = 0;
		}
	}
	if (used >= 5) {
		dropped++;
		return;
	}
	used++;
	va_start(ap, fmt);
	n = vsnprintf(buf, sizeof(buf), fmt, ap);
	va_end(ap);
	if (n > 0) {
		if (n > (int)sizeof(buf) - 1)
			n = (int)sizeof(buf) - 1;
		buf[n] = '\0';
		bool had_nl = n > 0 && buf[n - 1] == '\n';

		if (had_nl)
			buf[n - 1] = '\0';
		/*
		 * Level 1 is deliberately WARN, not INFO: this image's
		 * /z1_klog_relay.sh mirrors logcat to the serial console with a
		 * '*:W' priority filter, so INFO lines never reach the only
		 * always-on log channel this board has.  Level 1 is used only
		 * for milestones (rate-limited to 5 lines/s), never for
		 * per-frame chatter -- that is level 2/3 (DEBUG, retrievable
		 * with `logcat -s z1hwc2` over the console shell).
		 */
		__android_log_write(level == 0 ? Z1_LOG_ERROR
				   : level == 1 ? Z1_LOG_WARN
						: Z1_LOG_DEBUG,
				    "z1hwc2", buf);
		if (fd >= 0) {
			if (had_nl) {
				buf[n - 1] = '\n';
				buf[n] = '\0';
			}
			klog_raw(fd, buf);
		}
	}
}

static int prop_int(const char *name, int def)
{
	char buf[PROP_VALUE_MAX];

	memset(buf, 0, sizeof(buf));
	if (__system_property_get(name, buf) <= 0)
		return def;
	return atoi(buf);
}

/* --------------------------------------------------------------- formats --- */

static int hal_bpp(int fmt)
{
	switch (fmt) {
	case HAL_PIXEL_FORMAT_RGBA_8888:
	case HAL_PIXEL_FORMAT_RGBX_8888:
	case HAL_PIXEL_FORMAT_BGRA_8888:
		return 4;
	case HAL_PIXEL_FORMAT_RGB_888:
		return 3;
	case HAL_PIXEL_FORMAT_RGB_565:
		return 2;
	default:
		return 0;
	}
}

/*
 * HAL -> DRM fourcc.
 *
 * The HAL formats describe the byte order in memory, e.g. RGBA_8888 stores
 * R,G,B,A at increasing addresses, which little-endian is a 32-bit word
 * 0xAABBGGRR = DRM_FORMAT_ABGR8888.
 *
 * RGB_565 is deliberately DRM_FORMAT_RGB565 (red in the high bits), NOT
 * BGR565: the kernel's mt8173_formats[] (used by mt6572_ovl_driver_data)
 * contains RGB565 and would reject BGR565 with -EINVAL.  The old revision
 * mapped it to BGR565, which could never have displayed correctly.
 */
static uint32_t hal_to_drm(int fmt)
{
	switch (fmt) {
	case HAL_PIXEL_FORMAT_RGBA_8888:
		return DRM_FORMAT_ABGR8888;
	case HAL_PIXEL_FORMAT_RGBX_8888:
		return DRM_FORMAT_XBGR8888;
	case HAL_PIXEL_FORMAT_BGRA_8888:
		return DRM_FORMAT_ARGB8888;
	case HAL_PIXEL_FORMAT_RGB_888:
		return DRM_FORMAT_BGR888;
	case HAL_PIXEL_FORMAT_RGB_565:
		return DRM_FORMAT_RGB565;
	default:
		return 0;
	}
}

static const char *hal_fmt_name(int fmt)
{
	switch (fmt) {
	case HAL_PIXEL_FORMAT_RGBA_8888: return "RGBA_8888";
	case HAL_PIXEL_FORMAT_RGBX_8888: return "RGBX_8888";
	case HAL_PIXEL_FORMAT_BGRA_8888: return "BGRA_8888";
	case HAL_PIXEL_FORMAT_RGB_888:   return "RGB_888";
	case HAL_PIXEL_FORMAT_RGB_565:   return "RGB_565";
	default:                         return "other";
	}
}

/* ----------------------------------------------------------- drm objects --- */

struct z1_plane {
	uint32_t id;
	uint32_t zpos_val;
	bool has_zpos;
	bool has_alpha;
	bool has_blend;
	/* property ids, 0 = missing */
	uint32_t p_fb, p_crtc, p_cx, p_cy, p_cw, p_ch;
	uint32_t p_sx, p_sy, p_sw, p_sh;
	uint32_t p_zpos, p_alpha, p_blend, p_rotation;
};

struct z1_fb {
	buffer_handle_t handle;
	int src_fd;
	uint32_t w, h, pitch, fourcc;
	uint32_t gem;		/* prime-imported handle, 0 if none */
	uint32_t fb_id;
};

struct z1_dumb {
	uint32_t handle;
	uint32_t fb_id;
	uint32_t pitch;
	uint32_t w, h;
	uint32_t fourcc;
	void *map;
	size_t size;
};

struct z1_layer {
	hwc2_layer_t id;
	buffer_handle_t handle;
	int acquire_fence;		/* dup()ed, -1 = none */
	hwc2_composition_t composition;
	hwc_rect_t frame;
	hwc_frect_t crop;
	float alpha;
	int32_t blend;
	int32_t dataspace;
	uint32_t z;
	uint32_t transform;
	int visible_rects;
	bool have_crop;
	int release_fence;	/* source reads finish synchronously; normally -1 */
	int import_failed_fd;	/* fd whose import already failed (-1 = none) */
	z1_dumb staging[2];	/* HAL-owned scanout, padded to the KMS minimum */
	int copy_slot;
	bool lost_fb;		/* present had to skip it: force CLIENT next */
	bool damage_is_empty;	/* latest setLayerSurfaceDamage was [0,0,0,0] */
	bool staging_synced;	/* staging[copy_slot ^ 1] matches last_copied_* */
	buffer_handle_t last_copied_handle;
	int last_copied_fd;
	int last_copied_w;
	int last_copied_h;
	int last_copied_stride;
	int last_copied_format;
	int last_copied_offset;
	z1_fb fb;
};

struct z1_mutex {
	pthread_mutex_t mu = PTHREAD_MUTEX_INITIALIZER;
	void lock() { pthread_mutex_lock(&mu); }
	void unlock() { pthread_mutex_unlock(&mu); }
	bool try_lock() { return pthread_mutex_trylock(&mu) == 0; }
};

struct z1_cond {
	pthread_cond_t cv = PTHREAD_COND_INITIALIZER;
	void notify_one() { pthread_cond_signal(&cv); }
	void wait_locked(z1_mutex &m) { pthread_cond_wait(&cv, &m.mu); }
};

struct z1_lock_guard {
	z1_mutex &m;
	explicit z1_lock_guard(z1_mutex &mutex) : m(mutex) { m.lock(); }
	~z1_lock_guard() { m.unlock(); }
	z1_lock_guard(const z1_lock_guard &) = delete;
	z1_lock_guard &operator=(const z1_lock_guard &) = delete;
};

struct z1_try_lock {
	z1_mutex &m;
	bool locked;
	explicit z1_try_lock(z1_mutex &mutex) : m(mutex), locked(m.try_lock()) {}
	~z1_try_lock() { if (locked) m.unlock(); }
	bool owns_lock() const { return locked; }
	z1_try_lock(const z1_try_lock &) = delete;
	z1_try_lock &operator=(const z1_try_lock &) = delete;
};

struct z1_text {
	static constexpr size_t npos = (size_t)-1;
	char buf[4096];
	size_t len;
	size_t size() const { return len; }
	const char *data() const { return buf; }
	void assign(const char *s, size_t n) {
		if (!s)
			n = 0;
		if (n >= sizeof(buf))
			n = sizeof(buf) - 1;
		if (n)
			memcpy(buf, s, n);
		buf[n] = '\0';
		len = n;
	}
	z1_text &operator=(const char *s) {
		assign(s, s ? strlen(s) : 0);
		return *this;
	}
	size_t find(const char *needle) const {
		if (!needle)
			return npos;
		const char *p = strstr(buf, needle);
		return p ? (size_t)(p - buf) : npos;
	}
	bool operator==(const char *s) const {
		if (!s)
			return false;
		size_t n = strlen(s);
		return n == len && memcmp(buf, s, n) == 0;
	}
};

struct z1_hwc2 : public hwc2_device_t {
	/* callbacks */
	z1_mutex callback_registration_lock;
	z1_mutex vsync_callback_lock;
	z1_cond vsync_callback_idle;
	bool vsync_callback_active;
	hwc2_callback_data_t hotplug_data;
	hwc2_callback_data_t vsync_data;
	hwc2_callback_data_t refresh_data;
	hwc2_function_pointer_t cb_hotplug;
	hwc2_function_pointer_t cb_vsync;
	hwc2_function_pointer_t cb_refresh;

	/* layers */
	std::map<hwc2_layer_t, z1_layer> layers;
	hwc2_layer_t next_layer_id;
	std::vector<std::pair<hwc2_layer_t, int32_t> > changed;

	/* client target */
	buffer_handle_t client_target;
	int client_acquire_fence;
	int32_t client_dataspace;
	z1_fb client_fb;
	int client_copy_slot;
	z1_dumb shadow[2];
	bool client_damage_empty;
	bool client_synced;
	buffer_handle_t last_client_handle;
	int last_client_fd;
	int last_client_w;
	int last_client_h;
	int last_client_stride;
	int last_client_format;
	int last_client_offset;

	/* drm */
	int drm_fd;
	const char *drm_path;
	char drm_path_buf[64];
	uint32_t crtc_id;
	uint32_t connector_id;
	uint32_t connector_type;
	drmModeModeInfo mode;
	uint32_t width;
	uint32_t height;
	z1_plane planes[Z1_MAX_PLANES];
	int plane_count;
	uint32_t connector_crtc_prop;
	uint32_t crtc_mode_prop;
	uint32_t crtc_active_prop;
	uint32_t crtc_out_fence_prop;
	uint32_t mode_blob;
	bool modeset_done;
	bool powered_on;
	bool wake_pending;
	bool backlight_blank_applied;
	bool backlight_gate_applied;
	int backlight_saved;
	bool validated;
	bool client_expected;	/* SurfaceFlinger will supply a client target */
	bool color_transform;	/* a non-identity colour matrix is in effect */
	const char *client_how_last;

	/* deferred framebuffer release: an fb that was replaced this frame may
	 * still be referenced by the state the display is scanning, so it is
	 * only destroyed on the next present. */
	std::vector<std::pair<uint32_t, uint32_t> > pending_release; /* fb, gem */
	std::vector<std::pair<uint32_t, uint32_t> > submitted_release;
	int commit_fence;	/* HAL-owned completion of the accepted commit */
	bool commit_broken;	/* missing/invalid KMS completion: refuse new writes */
	int modeset_tries;
	/* Vsync callbacks are independent of commit completion. */
	std::atomic<bool> vsync_on{false};	/* SurfaceFlinger asked for vsync reports */
	bool vsync_err_logged;	/* one-shot error report */
	bool vsync_reported;	/* first delivered vsync logged */
	std::atomic<bool> vsync_stop{false};
	pthread_t vsync_thread;
	bool vsync_started;
	uint64_t last_present_ms;


	/* Cumulative statistics, reset when the HWC device instance opens. */
	uint64_t opened_ms;
	uint64_t frames;
	uint64_t commit_fail;
	uint64_t present_calls;
	uint64_t present_ok;
	uint64_t present_busy;
	uint64_t present_error;
	uint64_t present_skipped;
	uint64_t device_only_frames;
	uint64_t client_frames;
	uint32_t last_device_layers;
	uint32_t last_client_layers;
	uint64_t device_layers_total;
	uint64_t client_layers_total;
	uint32_t max_device_layers;
	uint32_t max_client_layers;
	uint64_t acquire_waits;
	uint64_t acquire_wait_ok;
	uint64_t acquire_wait_fail;
	uint64_t acquire_wait_ns;
	uint64_t acquire_wait_max_ns;
	uint64_t copy_calls;
	uint64_t copy_ok;
	uint64_t copy_fail;
	uint64_t copy_skipped;
	uint64_t copy_bytes;
	uint64_t copy_wall_ns;
	uint64_t copy_cpu_ns;
	uint64_t copy_wall_max_ns;
	uint64_t copy_cpu_max_ns;
	uint64_t commit_calls;
	uint64_t commit_ok;
	uint64_t commit_wall_ns;
	uint64_t commit_wall_max_ns;
	uint64_t kms_waits;
	uint64_t kms_wait_ok;
	uint64_t kms_wait_fail;
	uint64_t kms_wait_ns;
	uint64_t kms_wait_max_ns;
	uint32_t vsync_callbacks;
	uint32_t vsync_failures;
	uint32_t vsync_intervals;
	uint64_t vsync_interval_ns;
	uint64_t vsync_interval_max_ns;
	z1_text dump_text;
	bool first_commit_logged;
	int mode_force_client;		/* debug.z1.hwc.mode == 0 */
};

/* ----------------------------------------------------- commit completion --- */

/* Composer debug dumps can run outside the display command thread. Keep
 * diagnostics synchronized without ever taking the present lock in vsync. */
static z1_mutex present_stats_lock;
static z1_mutex vsync_stats_lock;

static uint64_t now_ms(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (uint64_t)ts.tv_sec * 1000u + (uint64_t)ts.tv_nsec / 1000000u;
}

static uint64_t read_clock_ns(clockid_t id)
{
	struct timespec ts;

	if (clock_gettime(id, &ts) != 0)
		return 0;
	return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

static uint64_t elapsed_ns(uint64_t start, uint64_t end)
{
	return start && end >= start ? end - start : 0;
}

static void record_copy(z1_hwc2 *h, size_t bytes, uint64_t wall_start,
			uint64_t wall_end, uint64_t cpu_start,
			uint64_t cpu_end, int ret)
{
	uint64_t wall = elapsed_ns(wall_start, wall_end);
	uint64_t cpu = elapsed_ns(cpu_start, cpu_end);

	h->copy_calls++;
	h->copy_wall_ns += wall;
	h->copy_cpu_ns += cpu;
	h->copy_wall_max_ns = std::max(h->copy_wall_max_ns, wall);
	h->copy_cpu_max_ns = std::max(h->copy_cpu_max_ns, cpu);
	if (ret == 0) {
		h->copy_ok++;
		h->copy_bytes += bytes;
	} else {
		h->copy_fail++;
	}
}

static void record_acquire_wait(z1_hwc2 *h, uint64_t start, int ret)
{
	uint64_t duration = elapsed_ns(start, read_clock_ns(CLOCK_MONOTONIC));

	h->acquire_waits++;
	h->acquire_wait_ns += duration;
	h->acquire_wait_max_ns = std::max(h->acquire_wait_max_ns, duration);
	if (ret == 0)
		h->acquire_wait_ok++;
	else
		h->acquire_wait_fail++;
}

static void record_commit(z1_hwc2 *h, uint64_t start, int ret)
{
	int saved_errno = errno;
	uint64_t duration = elapsed_ns(start, read_clock_ns(CLOCK_MONOTONIC));

	h->commit_calls++;
	h->commit_wall_ns += duration;
	h->commit_wall_max_ns = std::max(h->commit_wall_max_ns, duration);
	if (ret == 0)
		h->commit_ok++;
	errno = saved_errno;
}

/*
 * Vsync reporting.
 *
 * Without it SurfaceFlinger falls back to its software model ("Timed out
 * waiting for hw vsync; faking it"), which shows up as jittery animation and
 * a scheduler that never locks phase.  DRM_IOCTL_WAIT_VBLANK (flags 0, no
 * DRM_MASTER needed) blocks until the next vblank and hands back the kernel's
 * own CLOCK_MONOTONIC timestamp, which is exactly what HWC2 wants.
 *
 * These callbacks report display timing only. They never retire buffers or
 * signal present fences: only the KMS fence of that commit can do that.
 */
static void *vsync_thread_fn(void *arg)
{
	z1_hwc2 *h = static_cast<z1_hwc2 *>(arg);
	uint64_t last_vblank_ns = 0;

	while (!h->vsync_stop) {
		drmVBlank vbl;

		if (!h->vsync_on) {
			last_vblank_ns = 0;
			usleep(5 * 1000);
			continue;
		}
		memset(&vbl, 0, sizeof(vbl));
		vbl.request.type = DRM_VBLANK_RELATIVE;
		/*
		 * sequence must be 1, not 0: the kernel treats
		 * (RELATIVE, sequence 0) as a *query* -- req_seq == seq, so it
		 * returns the cached count immediately instead of waiting, and
		 * this loop would spin instead of following the vblank.
		 */
		vbl.request.sequence = 1;
		if (ioctl(h->drm_fd, DRM_IOCTL_WAIT_VBLANK, &vbl) != 0) {
			int err = errno;
			last_vblank_ns = 0;
			__atomic_fetch_add(&h->vsync_failures, 1, __ATOMIC_RELAXED);
			if (!h->vsync_err_logged) {
				h->vsync_err_logged = true;
				klogf(1, "z1hwc2: WAIT_VBLANK failed: %s\n",
				      strerror(err));
			}
			usleep(5 * 1000);
			continue;
		}
		const uint64_t vblank_ns = (uint64_t)vbl.reply.tval_sec * 1000000000ull +
					  (uint64_t)vbl.reply.tval_usec * 1000ull;
		if (last_vblank_ns && vblank_ns > last_vblank_ns) {
			uint64_t interval = vblank_ns - last_vblank_ns;
			z1_lock_guard lock(vsync_stats_lock);

			h->vsync_interval_ns += interval;
			h->vsync_interval_max_ns =
				std::max(h->vsync_interval_max_ns, interval);
			h->vsync_intervals++;
		}
		last_vblank_ns = vblank_ns;
		hwc2_function_pointer_t callback;
		hwc2_callback_data_t data;
		{
			z1_lock_guard lock(h->vsync_callback_lock);
			if (!h->vsync_on || h->vsync_stop || !h->cb_vsync)
				continue;
			callback = h->cb_vsync;
			data = h->vsync_data;
			h->vsync_callback_active = true;
		}
		{
			typedef void (*vsync_fn)(hwc2_callback_data_t,
						 hwc2_display_t, int64_t);
			int64_t ts = (int64_t)vblank_ns;

			if (!h->vsync_reported) {
				h->vsync_reported = true;
				klogf(1, "z1hwc2: first vsync ts=%lld\n",
				      (long long)ts);
			}
			__atomic_fetch_add(&h->vsync_callbacks, 1, __ATOMIC_RELAXED);
			((vsync_fn)callback)(data, 0, ts);
		}
		{
			z1_lock_guard lock(h->vsync_callback_lock);
			h->vsync_callback_active = false;
			h->vsync_callback_idle.notify_one();
		}
	}
	return nullptr;
}

static void vsync_init(z1_hwc2 *h)
{
	if (prop_int("debug.z1.hwc.vsync", 1) != 0 &&
	    pthread_create(&h->vsync_thread, nullptr, vsync_thread_fn, h) == 0)
		h->vsync_started = true;
	klogf(1, "z1hwc2: KMS commit fences enabled, vsync=%d\n",
	      h->vsync_started ? 1 : 0);
}

/* ---------------------------------------------------------------- helpers --- */

static inline z1_hwc2 *H(hwc2_device_t *d)
{
	return static_cast<z1_hwc2 *>(d);
}

static uint32_t prop_id(int fd, uint32_t obj, uint32_t type, const char *name,
			uint64_t *value, bool *found)
{
	drmModeObjectProperties *props = drmModeObjectGetProperties(fd, obj, type);
	uint32_t id = 0;

	if (found)
		*found = false;
	if (!props)
		return 0;
	for (uint32_t i = 0; i < props->count_props; i++) {
		drmModePropertyRes *p = drmModeGetProperty(fd, props->props[i]);

		if (!p)
			continue;
		if (!strcmp(p->name, name)) {
			id = p->prop_id;
			if (value)
				*value = props->prop_values[i];
			if (found)
				*found = true;
			drmModeFreeProperty(p);
			break;
		}
		drmModeFreeProperty(p);
	}
	drmModeFreeObjectProperties(props);
	return id;
}

static void fb_forget(z1_hwc2 *h, z1_fb *fb)
{
	if (fb->fb_id) {
		/* Retire only after a successful replacement commit completes. */
		h->pending_release.push_back(std::make_pair(fb->fb_id, fb->gem));
	}
	memset(fb, 0, sizeof(*fb));
	fb->src_fd = -1;
}

static void dumb_forget(z1_hwc2 *h, z1_dumb *d)
{
	if (d->map && d->map != MAP_FAILED)
		munmap(d->map, d->size);
	if (d->fb_id || d->handle)
		h->pending_release.push_back(std::make_pair(d->fb_id, d->handle));
	memset(d, 0, sizeof(*d));
}

static int dumb_ensure(z1_hwc2 *h, z1_dumb *d, uint32_t w, uint32_t hgt,
		       uint32_t fourcc, int hal_format)
{
	struct drm_mode_create_dumb create;
	struct drm_mode_map_dumb map;

	if (d->fb_id && d->w == w && d->h == hgt && d->fourcc == fourcc)
		return 0;
	if (d->fb_id) {
		if (d->map && d->map != MAP_FAILED)
			munmap(d->map, d->size);
		d->map = nullptr;
		h->pending_release.push_back(std::make_pair(d->fb_id, 0u));
		d->fb_id = 0;
	}
	if (d->handle) {
		struct drm_mode_destroy_dumb destroy;

		memset(&destroy, 0, sizeof(destroy));
		destroy.handle = d->handle;
		ioctl(h->drm_fd, DRM_IOCTL_MODE_DESTROY_DUMB, &destroy);
		d->handle = 0;
	}

	memset(&create, 0, sizeof(create));
	create.width = w;
	create.height = hgt;
	/* Take the bpp from the Android format that is actually being copied;
	 * deriving it from the fourcc silently created a 32bpp dumb buffer for
	 * RGB_888 (24bpp content) and drmModeAddFB2 does not cross-check the
	 * pitch against the format. */
	create.bpp = hal_bpp(hal_format) * 8;
	if (!create.bpp)
		return -EINVAL;
	if (ioctl(h->drm_fd, DRM_IOCTL_MODE_CREATE_DUMB, &create)) {
		klogf(0, "z1hwc2: CREATE_DUMB %ux%u bpp=%u failed: %s\n", w, hgt,
		      create.bpp, strerror(errno));
		return -errno;
	}

	memset(&map, 0, sizeof(map));
	map.handle = create.handle;
	if (ioctl(h->drm_fd, DRM_IOCTL_MODE_MAP_DUMB, &map)) {
		int err = -errno;
		struct drm_mode_destroy_dumb destroy;

		memset(&destroy, 0, sizeof(destroy));
		destroy.handle = create.handle;
		ioctl(h->drm_fd, DRM_IOCTL_MODE_DESTROY_DUMB, &destroy);
		klogf(0, "z1hwc2: MAP_DUMB failed: %s\n", strerror(-err));
		return err;
	}
	d->map = mmap(nullptr, create.size, PROT_READ | PROT_WRITE, MAP_SHARED,
		      h->drm_fd, (off_t)map.offset);
	if (d->map == MAP_FAILED) {
		int err = -errno;
		struct drm_mode_destroy_dumb destroy;

		memset(&destroy, 0, sizeof(destroy));
		destroy.handle = create.handle;
		ioctl(h->drm_fd, DRM_IOCTL_MODE_DESTROY_DUMB, &destroy);
		klogf(0, "z1hwc2: mmap dumb %u bytes failed: %s\n", create.size,
		      strerror(-err));
		d->map = nullptr;
		return err;
	}
	{
		uint32_t handles[4] = { create.handle, 0, 0, 0 };
		uint32_t pitches[4] = { create.pitch, 0, 0, 0 };
		uint32_t offsets[4] = { 0, 0, 0, 0 };

		if (drmModeAddFB2(h->drm_fd, w, hgt, fourcc, handles, pitches,
				  offsets, &d->fb_id, 0)) {
			int err = -errno;
			struct drm_mode_destroy_dumb destroy;

			klogf(0, "z1hwc2: AddFB2(dumb %ux%u fourcc=%#x) "
			     "failed: %s\n", w, hgt, fourcc, strerror(-err));
			munmap(d->map, create.size);
			d->map = nullptr;
			memset(&destroy, 0, sizeof(destroy));
			destroy.handle = create.handle;
			ioctl(h->drm_fd, DRM_IOCTL_MODE_DESTROY_DUMB, &destroy);
			return err;
		}
	}
	d->handle = create.handle;
	d->pitch = create.pitch;
	d->size = create.size;
	d->w = w;
	d->h = hgt;
	d->fourcc = fourcc;
	klogf(1, "z1hwc2: dumb shadow %ux%u fourcc=%#x pitch=%u fb=%u\n", w, hgt,
	      fourcc, create.pitch, d->fb_id);
	return 0;
}

/*
 * Copy a client target into a local dumb buffer.
 *
 * Only used when the gralloc buffer cannot be imported (lima GEM/ashmem), so a
 * HAL update never leaves the panel black during bring-up.  The source is read
 * through the dma-buf CPU access path so GPU writes are visible.
 */
/* Producer buffers are never scanned directly. Android 9 can release the
 * previous buffer even after a failed present; only private copies make that
 * error path safe without changing SurfaceFlinger itself. */
static int copy_into_dumb(z1_hwc2 *h, z1_dumb *d, buffer_handle_t handle)
{
	auto gh = (const z1_handle *)handle;
	if (!gh || gh->numFds != 1 || gh->numInts != 12 ||
	    gh->magic != Z1_HANDLE_MAGIC || gh->fd < 0 ||
	    gh->width <= 0 || gh->width > 4096 ||
	    gh->height <= 0 || gh->height > 4096 ||
	    gh->stride < gh->width || gh->stride > 8192 ||
	    gh->offset < 0 || gh->size <= 0)
		return -EINVAL;
	int bpp = hal_bpp(gh->format);
	uint32_t fourcc = hal_to_drm(gh->format);
	if (!bpp || !fourcc)
		return -EINVAL;
	size_t pitch = (size_t)gh->stride * (unsigned)bpp;
	size_t bytes = (size_t)gh->width * (unsigned)bpp;
	size_t end = (size_t)gh->offset +
		     (size_t)(gh->height - 1) * pitch + bytes;
	if (end > (size_t)gh->size)
		return -EINVAL;
	uint32_t aw = ((uint32_t)gh->width + 15u) & ~15u;
	uint32_t ah = std::max((uint32_t)gh->height, 64u);
	aw = std::max(aw, 64u);
	if (dumb_ensure(h, d, aw, ah, fourcc, gh->format))
		return -ENOMEM;
	if (!d->map || d->map == MAP_FAILED || d->pitch < bytes ||
	    (size_t)(gh->height - 1) * d->pitch + bytes > d->size)
		return -EINVAL;

	auto src = (uint8_t *)mmap(nullptr, (size_t)gh->size, PROT_READ,
				 MAP_SHARED, gh->fd, 0);
	if (src == MAP_FAILED)
		return -errno;
	struct dma_buf_sync sync{};
	sync.flags = DMA_BUF_SYNC_START | DMA_BUF_SYNC_READ;
	int synced;
	do {
		synced = ioctl(gh->fd, DMA_BUF_IOCTL_SYNC, &sync);
	} while (synced < 0 && errno == EINTR);
	/* ashmem is coherent and has no DMA_BUF_IOCTL_SYNC; real DMA-buf
	 * failures must abort the frame rather than display stale cache data. */
	if (synced < 0 && errno != ENOTTY) {
		int err = -errno;
		munmap(src, (size_t)gh->size);
		return err;
	}
	auto dst = static_cast<uint8_t *>(d->map);
	const uint8_t *pixels = src + gh->offset;

	if (pitch == bytes && d->pitch == bytes) {
		memcpy(dst, pixels, bytes * gh->height);
	} else {
		for (int y = 0; y < gh->height; y++)
			memcpy(dst + (size_t)y * d->pitch,
			       pixels + (size_t)y * pitch, bytes);
	}
	__sync_synchronize();
	int ret = 0;
	if (synced == 0) {
		sync.flags = DMA_BUF_SYNC_END | DMA_BUF_SYNC_READ;
		do {
			ret = ioctl(gh->fd, DMA_BUF_IOCTL_SYNC, &sync);
		} while (ret < 0 && errno == EINTR);
		if (ret < 0)
			ret = -errno;
	}
	munmap(src, (size_t)gh->size);
	return ret;
}

/* ------------------------------------------------------------------ probe --- */

static int drm_open(z1_hwc2 *h)
{
	static const char *const kCards[] = { "/dev/dri/card0", "/dev/dri/card1",
					      "/dev/dri/card2", "/dev/dri/card3" };
	char prop[PROP_VALUE_MAX];
	char forced[PROP_VALUE_MAX];
	drmModeRes *res = nullptr;
	drmModePlaneRes *pres = nullptr;
	int waited_ms = 0;
	int i;

	memset(prop, 0, sizeof(prop));
	memset(forced, 0, sizeof(forced));
	__system_property_get("hwc.drm.device", prop);
	if (prop[0]) {
		memcpy(forced, prop, sizeof(forced) - 1);
		forced[sizeof(forced) - 1] = 0;
	}

	/*
	 * The cardN numbers are NOT stable.  Both lima (render-only, no KMS) and
	 * mediatek-drm register as /dev/dri/cardN in probe order: before the
	 * IOMMU fix mediatek bound at ~35 s and got card1 with lima on card0;
	 * now it binds at 0.3 s and gets card0 while lima moves to card1.
	 * Identify the node by capability (universal planes + atomic), never by
	 * a hard-coded name, and only then take DRM master.
	 */
	for (i = 0; i < 120; i++) {
		size_t c;

		for (c = 0; c <= sizeof(kCards) / sizeof(kCards[0]); c++) {
			const char *path = (c == 0)
				? (forced[0] ? forced : NULL) : kCards[c - 1];
			drmVersion *v;
			int fd;

			if (!path)
				continue;
			fd = open(path, O_RDWR | O_CLOEXEC);
			if (fd < 0)
				continue;
			if (drmSetClientCap(fd, DRM_CLIENT_CAP_UNIVERSAL_PLANES, 1) ||
			    drmSetClientCap(fd, DRM_CLIENT_CAP_ATOMIC, 1)) {
				/* e.g. lima: a render node with no KMS at all */
				close(fd);
				continue;
			}
			/*
			 * DRM_IOCTL_MODE_ATOMIC is DRM_MASTER-gated
			 * (drm_ioctl.c).  The kernel hands master to the FIRST
			 * opener without CAP_SYS_ADMIN (drm_auth.c:
			 * drm_master_open()), and the composer only has
			 * CAP_SYS_NICE, so if somebody else holds it we must
			 * close and retry until they release it.
			 */
			if (drmSetMaster(fd) != 0) {
				close(fd);
				continue;
			}
			h->drm_fd = fd;
			memcpy(h->drm_path_buf, path, sizeof(h->drm_path_buf) - 1);
			h->drm_path_buf[sizeof(h->drm_path_buf) - 1] = 0;
			h->drm_path = h->drm_path_buf;
			v = drmGetVersion(fd);
			klogf(1, "z1hwc2: opened %s fd=%d driver=%s "
			     "(waited %d ms)\n", path, fd,
			      v && v->name ? v->name : "?", waited_ms);
			if (v)
				drmFreeVersion(v);
			break;
		}
		if (h->drm_fd >= 0)
			break;
		if (i == 0 || i % 20 == 19)
			klogf(1, "z1hwc2: waiting for an atomic DRM node "
			     "(%d ms elapsed)\n", waited_ms);
		usleep(500 * 1000);
		waited_ms += 500;
	}
	if (h->drm_fd < 0) {
		klogf(0, "z1hwc2: no atomic-capable DRM node became available "
		     "within %d ms\n", waited_ms);
		return -1;
	}

	if (drmSetClientCap(h->drm_fd, DRM_CLIENT_CAP_UNIVERSAL_PLANES, 1) ||
	    drmSetClientCap(h->drm_fd, DRM_CLIENT_CAP_ATOMIC, 1)) {
		klogf(0, "z1hwc2: %s has no atomic modesetting (%s)\n",
		      h->drm_path, strerror(errno));
		return -1;
	}

	res = drmModeGetResources(h->drm_fd);
	if (!res) {
		klogf(0, "z1hwc2: drmModeGetResources failed: %s\n",
		      strerror(errno));
		return -1;
	}
	klogf(1, "z1hwc2: resources crtcs=%d encoders=%d connectors=%d\n",
	      res->count_crtcs, res->count_encoders, res->count_connectors);
	if (res->count_crtcs < 1) {
		klogf(0, "z1hwc2: no CRTC\n");
		drmModeFreeResources(res);
		return -1;
	}
	h->crtc_id = res->crtcs[0];

	for (i = 0; i < res->count_connectors; i++) {
		drmModeConnector *c = drmModeGetConnector(h->drm_fd,
							  res->connectors[i]);

		if (!c)
			continue;
		if (c->connection == DRM_MODE_CONNECTED && c->count_modes > 0) {
			h->connector_id = c->connector_id;
			h->connector_type = (uint32_t)c->connector_type;
			h->mode = c->modes[0];
			h->width = (uint32_t)h->mode.hdisplay;
			h->height = (uint32_t)h->mode.vdisplay;
			drmModeFreeConnector(c);
			break;
		}
		drmModeFreeConnector(c);
	}
	if (!h->connector_id) {
		klogf(0, "z1hwc2: no connected connector with modes\n");
		drmModeFreeResources(res);
		return -1;
	}
	klogf(1, "z1hwc2: crtc=%u connector=%u mode=%s %ux%u@%u\n", h->crtc_id,
	      h->connector_id, h->mode.name, h->width, h->height,
	      h->mode.vrefresh);

	h->connector_crtc_prop = prop_id(h->drm_fd, h->connector_id,
					 DRM_MODE_OBJECT_CONNECTOR, "CRTC_ID",
					 nullptr, nullptr);
	/* The DRM core creates this blob property as "MODE_ID"
	 * (drm_mode_config.c: drm_property_create(..., "MODE_ID", 0)), not
	 * "MODE".  Looking up the wrong name yields property id 0 and
	 * drmModeAtomicAddProperty(req, crtc, 0, blob) then fails the whole
	 * commit.  Keep "MODE" as a fallback for older kernels. */
	h->crtc_mode_prop = prop_id(h->drm_fd, h->crtc_id, DRM_MODE_OBJECT_CRTC,
				    "MODE_ID", nullptr, nullptr);
	if (!h->crtc_mode_prop)
		h->crtc_mode_prop = prop_id(h->drm_fd, h->crtc_id,
					    DRM_MODE_OBJECT_CRTC, "MODE", nullptr,
					    nullptr);
	h->crtc_active_prop = prop_id(h->drm_fd, h->crtc_id,
				      DRM_MODE_OBJECT_CRTC, "ACTIVE", nullptr,
				      nullptr);
	h->crtc_out_fence_prop = prop_id(h->drm_fd, h->crtc_id,
				       DRM_MODE_OBJECT_CRTC, "OUT_FENCE_PTR",
				       nullptr, nullptr);
	if (!h->crtc_out_fence_prop) {
		klogf(0, "z1hwc2: CRTC lacks OUT_FENCE_PTR; refusing unsafe scanout\n");
		drmModeFreeResources(res);
		return -1;
	}

	pres = drmModeGetPlaneResources(h->drm_fd);
	if (!pres) {
		klogf(0, "z1hwc2: drmModeGetPlaneResources failed: %s\n",
		      strerror(errno));
		drmModeFreeResources(res);
		return -1;
	}
	for (uint32_t p = 0; p < pres->count_planes && h->plane_count < Z1_MAX_PLANES;
	     p++) {
		drmModePlane *pl = drmModeGetPlane(h->drm_fd, pres->planes[p]);
		z1_plane *zp;
		uint64_t val = 0;
		bool found = false;

		if (!pl)
			continue;
		/* The Z1 has a single CRTC (index 0). */
		if (!(pl->possible_crtcs & 1)) {
			drmModeFreePlane(pl);
			continue;
		}
		zp = &h->planes[h->plane_count];
		memset(zp, 0, sizeof(*zp));
		zp->id = pl->plane_id;
		zp->p_fb = prop_id(h->drm_fd, zp->id, DRM_MODE_OBJECT_PLANE,
				   "FB_ID", nullptr, nullptr);
		zp->p_crtc = prop_id(h->drm_fd, zp->id, DRM_MODE_OBJECT_PLANE,
				     "CRTC_ID", nullptr, nullptr);
		zp->p_cx = prop_id(h->drm_fd, zp->id, DRM_MODE_OBJECT_PLANE,
				   "CRTC_X", nullptr, nullptr);
		zp->p_cy = prop_id(h->drm_fd, zp->id, DRM_MODE_OBJECT_PLANE,
				   "CRTC_Y", nullptr, nullptr);
		zp->p_cw = prop_id(h->drm_fd, zp->id, DRM_MODE_OBJECT_PLANE,
				   "CRTC_W", nullptr, nullptr);
		zp->p_ch = prop_id(h->drm_fd, zp->id, DRM_MODE_OBJECT_PLANE,
				   "CRTC_H", nullptr, nullptr);
		zp->p_sx = prop_id(h->drm_fd, zp->id, DRM_MODE_OBJECT_PLANE,
				   "SRC_X", nullptr, nullptr);
		zp->p_sy = prop_id(h->drm_fd, zp->id, DRM_MODE_OBJECT_PLANE,
				   "SRC_Y", nullptr, nullptr);
		zp->p_sw = prop_id(h->drm_fd, zp->id, DRM_MODE_OBJECT_PLANE,
				   "SRC_W", nullptr, nullptr);
		zp->p_sh = prop_id(h->drm_fd, zp->id, DRM_MODE_OBJECT_PLANE,
				   "SRC_H", nullptr, nullptr);
		zp->p_zpos = prop_id(h->drm_fd, zp->id, DRM_MODE_OBJECT_PLANE,
				     "zpos", &val, &found);
		zp->has_zpos = found;
		zp->zpos_val = found ? (uint32_t)val : (uint32_t)h->plane_count;
		zp->p_alpha = prop_id(h->drm_fd, zp->id, DRM_MODE_OBJECT_PLANE,
				      "alpha", nullptr, nullptr);
		zp->has_alpha = zp->p_alpha != 0;
		zp->p_blend = prop_id(h->drm_fd, zp->id, DRM_MODE_OBJECT_PLANE,
				      "pixel blend mode", nullptr, nullptr);
		zp->has_blend = zp->p_blend != 0;
		zp->p_rotation = prop_id(h->drm_fd, zp->id,
					 DRM_MODE_OBJECT_PLANE, "rotation",
					 nullptr, nullptr);
		h->plane_count++;
		drmModeFreePlane(pl);
	}
	drmModeFreePlaneResources(pres);
	drmModeFreeResources(res);

	/* zpos is immutable; the plane array order must follow it. */
	for (i = 0; i + 1 < h->plane_count; i++) {
		for (int j = 0; j + 1 < h->plane_count - i; j++) {
			if (h->planes[j].zpos_val > h->planes[j + 1].zpos_val) {
				z1_plane t = h->planes[j];

				h->planes[j] = h->planes[j + 1];
				h->planes[j + 1] = t;
			}
		}
	}

	if (h->plane_count < 2) {
		klogf(0, "z1hwc2: need >= 2 planes, found %d\n", h->plane_count);
		return -1;
	}
	for (i = 0; i < h->plane_count; i++) {
		z1_plane *zp = &h->planes[i];

		klogf(1, "z1hwc2: plane[%d] id=%u zpos=%u alpha=%d blend=%d\n", i,
		      zp->id, zp->zpos_val, zp->has_alpha ? 1 : 0,
		      zp->has_blend ? 1 : 0);
		if (!zp->p_fb || !zp->p_crtc || !zp->p_cx || !zp->p_cy ||
		    !zp->p_cw || !zp->p_ch || !zp->p_sx || !zp->p_sy ||
		    !zp->p_sw || !zp->p_sh) {
			klogf(0, "z1hwc2: plane %u is missing atomic properties "
			     "(fb=%u crtc=%u cw=%u sw=%u)\n", zp->id, zp->p_fb,
			      zp->p_crtc, zp->p_cw, zp->p_sw);
			return -1;
		}
	}
	/* The first commit only needs planes when the CRTC is already up (the
	 * DRM fbdev has done a full modeset), but check the props anyway. */
	if (!h->connector_crtc_prop || !h->crtc_mode_prop ||
	    !h->crtc_active_prop)
		klogf(1, "z1hwc2: crt/connector modeset props incomplete "
		     "(conn_crtc=%u mode=%u active=%u); plane-only commits only\n",
		      h->connector_crtc_prop, h->crtc_mode_prop,
		      h->crtc_active_prop);

	klogf(1, "z1hwc2: probe done: %ux%u planes=%d\n", h->width, h->height,
	      h->plane_count);
	return 0;
}

/* ------------------------------------------------------------- composition --- */

static const char *comp_name(hwc2_composition_t c)
{
	switch (c) {
	case HWC2_COMPOSITION_INVALID: return "INVALID";
	case HWC2_COMPOSITION_CLIENT: return "CLIENT";
	case HWC2_COMPOSITION_DEVICE: return "DEVICE";
	case HWC2_COMPOSITION_SOLID_COLOR: return "SOLID";
	case HWC2_COMPOSITION_CURSOR: return "CURSOR";
	case HWC2_COMPOSITION_SIDEBAND: return "SIDEBAND";
	default: return "?";
	}
}

/* ---------------------------------------------------------------- present --- */

static bool add_prop(drmModeAtomicReq *req, const char *name, uint32_t obj,
		     uint32_t prop, uint64_t val)
{
	if (!prop) {
		klogf(0, "z1hwc2: no DRM property for %s (object %u)\n", name,
		      obj);
		return false;
	}
	if (drmModeAtomicAddProperty(req, obj, prop, val) < 0) {
		klogf(0, "z1hwc2: atomic add %s(obj=%u prop=%u val=%" PRIu64
		     ") failed: %s\n", name, obj, prop, val, strerror(errno));
		return false;
	}
	return true;
}

static int wait_fence(int fd, int timeout_ms)
{
	struct pollfd pfd = { fd, POLLIN, 0 };
	struct timespec ts;
	int64_t deadline_ns;
	int remaining_ms = timeout_ms;

	if (fd < 0)
		return 0;
	/* Never turn an invalid budget into poll's infinite wait. */
	if (timeout_ms < 0)
		return -EINVAL;
	if (clock_gettime(CLOCK_MONOTONIC, &ts) < 0)
		return -errno;
	deadline_ns = (int64_t)ts.tv_sec * 1000000000LL + ts.tv_nsec +
		      (int64_t)timeout_ms * 1000000LL;

	for (;;) {
		int ret;
		int64_t remaining_ns;

		pfd.revents = 0;
		ret = poll(&pfd, 1, remaining_ms);
		if (ret > 0) {
			/* Error bits take precedence even when POLLIN is set. */
			if (pfd.revents & POLLNVAL)
				return -EBADF;
			if (pfd.revents & (POLLERR | POLLHUP))
				return -EIO;
			if (!(pfd.revents & POLLIN))
				return -EIO;
			/* poll signals failed fences as readable too. Only a
			 * positive sync_file status means successful completion. */
			struct sync_file_info info{};
			int checked;
			do {
				checked = ioctl(fd, SYNC_IOC_FILE_INFO, &info);
			} while (checked < 0 && errno == EINTR);
			if (checked < 0)
				return -errno;
			return info.status > 0 ? 0 :
			       (info.status < 0 ? info.status : -EIO);
		}
		if (ret == 0)
			return -ETIME;
		if (errno != EINTR)
			return -errno;

		/* EINTR consumes the same finite monotonic budget; it must
		 * neither restart nor exponentially extend the timeout. */
		if (clock_gettime(CLOCK_MONOTONIC, &ts) < 0)
			return -errno;
		remaining_ns = deadline_ns -
			((int64_t)ts.tv_sec * 1000000000LL + ts.tv_nsec);
		if (remaining_ns <= 0)
			return -ETIME;
		remaining_ms = (int)((remaining_ns + 999999LL) / 1000000LL);
	}
}

/* Drop only resources retired by a commit whose OWN fence has completed.
 * pending_release may already contain objects from the next validate pass. */
static bool complete_commit(z1_hwc2 *h, int timeout_ms)
{
	if (h->commit_broken)
		return false;
	if (h->commit_fence >= 0) {
		uint64_t start = read_clock_ns(CLOCK_MONOTONIC);
		int ret = wait_fence(h->commit_fence, timeout_ms);

		/* A zero-time poll after a fresh commit normally returns -ETIME.
		 * Keep that expected probe out of the failure counters. */
		if (timeout_ms > 0 || ret != -ETIME) {
			uint64_t duration =
				elapsed_ns(start, read_clock_ns(CLOCK_MONOTONIC));

			h->kms_waits++;
			h->kms_wait_ns += duration;
			h->kms_wait_max_ns =
				std::max(h->kms_wait_max_ns, duration);
			if (ret == 0)
				h->kms_wait_ok++;
			else
				h->kms_wait_fail++;
		}
		if (ret < 0) {
			if (ret != -ETIME)
				h->commit_broken = true;
			return false;
		}
		close(h->commit_fence);
		h->commit_fence = -1;
	}
	for (const auto &fb : h->submitted_release) {
		if (fb.first)
			drmModeRmFB(h->drm_fd, fb.first);
		if (fb.second)
			drmCloseBufferHandle(h->drm_fd, fb.second);
	}
	h->submitted_release.clear();
	return true;
}

static void close_fence_slots(std::vector<int> *slots)
{
	for (int fd : *slots)
		if (fd >= 0)
			close(fd);
	slots->clear();
}

/* Reserve all return descriptors BEFORE changing display state. dup3 below
 * replaces already-open slots, avoiding post-commit EMFILE/ENFILE failures. */
static bool reserve_fence_slots(int fd, size_t count, std::vector<int> *slots)
{
	for (size_t i = 0; i < count; i++) {
		int copy = fcntl(fd, F_DUPFD_CLOEXEC, 0);

		if (copy < 0) {
			close_fence_slots(slots);
			return false;
		}
		slots->push_back(copy);
	}
	return true;
}

static int commit_with_fence(z1_hwc2 *h, drmModeAtomicReq *req,
			     uint32_t flags, int32_t *fence)
{
	*fence = -1;
	if (!add_prop(req, "OUT_FENCE_PTR", h->crtc_id,
		      h->crtc_out_fence_prop, (uint64_t)(uintptr_t)fence)) {
		errno = EINVAL;
		return -1;
	}
	if (flags & DRM_MODE_ATOMIC_ALLOW_MODESET)
		return drmModeAtomicCommit(h->drm_fd, req, flags, h);

	/* Page flips run nonblocking so SurfaceFlinger does not stall 9+ ms per
	 * frame waiting for vblank. Retry briefly on -EBUSY (OUT_FENCE signals
	 * slightly before flip_done) and fall back synchronously if still busy. */
	uint32_t nb_flags = flags | DRM_MODE_ATOMIC_NONBLOCK;
	for (int attempt = 0; attempt < 4; attempt++) {
		*fence = -1;
		int ret = drmModeAtomicCommit(h->drm_fd, req, nb_flags, h);
		if (ret == 0 || errno != EBUSY)
			return ret;
		usleep(500);
	}
	*fence = -1;
	return drmModeAtomicCommit(h->drm_fd, req, flags, h);
}

static bool program_plane(z1_hwc2 *h, drmModeAtomicReq *req, int idx,
			  uint32_t fb_id, int x, int y, int w, int hgt,
			  const hwc_frect_t *crop, float alpha, int32_t blend,
			  bool has_alpha_channel)
{
	z1_plane *p = &h->planes[idx];
	int32_t sx, sy, sw, sh;
	uint32_t a8;
	uint32_t bmode;
	bool ok = true;

	if (!fb_id) {
		/* Explicitly disable: a plane that is not committed keeps its
		 * previous SRC_CON bit and would keep scanning the old
		 * buffer. */
		ok &= add_prop(req, "FB_ID", p->id, p->p_fb, 0);
		ok &= add_prop(req, "CRTC_ID", p->id, p->p_crtc, 0);
		return ok;
	}

	sx = crop ? (int32_t)crop->left : 0;
	sy = crop ? (int32_t)crop->top : 0;
	sw = crop ? (int32_t)(crop->right - crop->left) : w;
	sh = crop ? (int32_t)(crop->bottom - crop->top) : hgt;
	if (sw <= 0)
		sw = w;
	if (sh <= 0)
		sh = hgt;
	/* Defensive clamp: nothing here may overflow the int arithmetic above or
	 * leave the CRTC rectangle outside the display (a rect starting at
	 * INT_MIN would otherwise be rewritten as a huge unsigned property). */
	if (x < 0)
		x = 0;
	if (y < 0)
		y = 0;
	if (w <= 0 || w > (int)h->width || x > (int)h->width - w)
		w = (int)h->width - x;
	if (hgt <= 0 || hgt > (int)h->height || y > (int)h->height - hgt)
		hgt = (int)h->height - y;
	if (w <= 0 || hgt <= 0) {
		ok &= add_prop(req, "FB_ID", p->id, p->p_fb, 0);
		ok &= add_prop(req, "CRTC_ID", p->id, p->p_crtc, 0);
		return ok;
	}

	ok &= add_prop(req, "FB_ID", p->id, p->p_fb, fb_id);
	ok &= add_prop(req, "CRTC_ID", p->id, p->p_crtc, h->crtc_id);
	ok &= add_prop(req, "CRTC_X", p->id, p->p_cx, (uint64_t)(uint32_t)x);
	ok &= add_prop(req, "CRTC_Y", p->id, p->p_cy, (uint64_t)(uint32_t)y);
	ok &= add_prop(req, "CRTC_W", p->id, p->p_cw, (uint32_t)w);
	ok &= add_prop(req, "CRTC_H", p->id, p->p_ch, (uint32_t)hgt);
	/* SRC_* are 16.16 fixed point */
	ok &= add_prop(req, "SRC_X", p->id, p->p_sx, ((uint32_t)sx << 16));
	ok &= add_prop(req, "SRC_Y", p->id, p->p_sy, ((uint32_t)sy << 16));
	ok &= add_prop(req, "SRC_W", p->id, p->p_sw, ((uint32_t)sw << 16));
	ok &= add_prop(req, "SRC_H", p->id, p->p_sh, ((uint32_t)sh << 16));

	/*
	 * Plane alpha: the MT6572 OVL driver takes the LOW 8 BITS of the
	 * 0..0xffff DRM alpha value (mtk_disp_ovl.c: `con |= state->base.alpha
	 * & OVL_CON_ALPHA` with OVL_CON_ALPHA == 0xff), so the value must be
	 * quantised to 0..255 or a 50% layer would become fully transparent.
	 */
	a8 = (uint32_t)(alpha * 255.0f + 0.5f);
	if (a8 > 255)
		a8 = 255;
	(void)has_alpha_channel;
	if (p->has_alpha)
		ok &= add_prop(req, "alpha", p->id, p->p_alpha, a8);

	if (p->has_blend) {
		switch (blend) {
		case HWC2_BLEND_MODE_NONE:
			bmode = Z1_DRM_BLEND_PIXEL_NONE;
			break;
		case HWC2_BLEND_MODE_COVERAGE:
			bmode = Z1_DRM_BLEND_COVERAGE;
			break;
		case HWC2_BLEND_MODE_PREMULTIPLIED:
		default:
			bmode = Z1_DRM_BLEND_PREMULTI;
			break;
		}
		ok &= add_prop(req, "pixel blend mode", p->id, p->p_blend, bmode);
	}
	return ok;
}

static bool region_is_empty_damage(hwc_region_t damage)
{
	if (damage.numRects != 1 || !damage.rects)
		return false;
	const hwc_rect_t &r = damage.rects[0];
	return r.left == 0 && r.top == 0 && r.right == 0 && r.bottom == 0;
}

static bool handle_matches_cached(const z1_handle *gh, buffer_handle_t cur,
				  buffer_handle_t cached_handle, int fd, int w,
				  int hgt, int stride, int format, int offset)
{
	return gh && cur && cur == cached_handle &&
	       gh->magic == Z1_HANDLE_MAGIC && gh->fd == fd &&
	       gh->width == w && gh->height == hgt &&
	       gh->stride == stride && gh->format == format &&
	       gh->offset == offset;
}

static bool layer_can_reuse_staging(const z1_layer *l)
{
	const auto *gh = (const z1_handle *)l->handle;
	if (!l->staging_synced || !l->damage_is_empty ||
	    !handle_matches_cached(gh, l->handle, l->last_copied_handle,
				   l->last_copied_fd, l->last_copied_w,
				   l->last_copied_h, l->last_copied_stride,
				   l->last_copied_format, l->last_copied_offset))
		return false;
	return l->staging[l->copy_slot ^ 1].fb_id != 0;
}

static bool client_can_reuse_shadow(const z1_hwc2 *h)
{
	const auto *gh = (const z1_handle *)h->client_target;
	if (!h->client_synced || !h->client_damage_empty ||
	    !handle_matches_cached(gh, h->client_target, h->last_client_handle,
				   h->last_client_fd, h->last_client_w,
				   h->last_client_h, h->last_client_stride,
				   h->last_client_format, h->last_client_offset))
		return false;
	return h->shadow[h->client_copy_slot ^ 1].fb_id != 0;
}

/* Return a fb_id for the client target, importing it or (fallback) copying
 * it into a local dumb buffer.  0 on success. */
static int client_target_fb(z1_hwc2 *h, uint32_t *out_fb, uint32_t *out_w,
			    uint32_t *out_h, const char **how)
{
	auto gh = (const z1_handle *)h->client_target;

	*out_fb = 0;
	*out_w = h->width;
	*out_h = h->height;
	*how = "none";
	if (!gh)
		return 0;
	if (client_can_reuse_shadow(h)) {
		z1_dumb *cached = &h->shadow[h->client_copy_slot ^ 1];
		*out_w = (uint32_t)gh->width;
		*out_h = (uint32_t)gh->height;
		*out_fb = cached->fb_id;
		*how = "cached";
		return 0;
	}
	z1_dumb *copy = &h->shadow[h->client_copy_slot];
	if (copy_into_dumb(h, copy, h->client_target)) {
		*how = "unusable";
		return -EINVAL;
	}
	*out_w = (uint32_t)gh->width;
	*out_h = (uint32_t)gh->height;
	*out_fb = copy->fb_id;
	*how = "copied";
	return 0;
}

static int32_t z1_present_display(hwc2_device_t *d, hwc2_display_t display,
				  int32_t *retire_fence);

/* ------------------------------------------------------------ HWC2 device --- */

static void z1_get_capabilities(hwc2_device_t *d, uint32_t *out_count,
				int32_t *out_caps)
{
	(void)d;
	(void)out_caps;
	/* No capabilities: SKIP_VALIDATE in particular is unsafe for a HAL that
	 * decides composition types itself, because SurfaceFlinger would then
	 * never call validateDisplay() and every layer would stay INVALID. */
	*out_count = 0;
}

static int32_t z1_register_callback(hwc2_device_t *d, int32_t descriptor,
				 hwc2_callback_data_t data,
				 hwc2_function_pointer_t fn)
{
	z1_hwc2 *h = H(d);

	switch (descriptor) {
	case HWC2_CALLBACK_HOTPLUG:
		h->cb_hotplug = fn;
		h->hotplug_data = data;
		if (fn) {
			typedef void (*hotplug_fn)(hwc2_callback_data_t,
						  hwc2_display_t, int32_t);

			klogf(1, "z1hwc2: hotplug callback registered, "
			     "reporting display 0 connected\n");
			((hotplug_fn)fn)(data, 0, HWC2_CONNECTION_CONNECTED);
		}
		break;
	case HWC2_CALLBACK_REFRESH:
		h->cb_refresh = fn;
		h->refresh_data = data;
		break;
	case HWC2_CALLBACK_VSYNC: {
		z1_lock_guard registration(h->callback_registration_lock);
		z1_lock_guard lock(h->vsync_callback_lock);
		/* HwcHal can destroy the old receiver as soon as this returns. */
		h->cb_vsync = nullptr;
		while (h->vsync_callback_active)
			h->vsync_callback_idle.wait_locked(h->vsync_callback_lock);
		h->vsync_data = data;
		h->cb_vsync = fn;
		break;
	}
	default:
		klogf(1, "z1hwc2: register_callback: unknown descriptor %d\n",
		      descriptor);
		return HWC2_ERROR_BAD_PARAMETER;
	}
	return HWC2_ERROR_NONE;
}

static_assert(std::is_same<decltype(&z1_register_callback),
			   HWC2_PFN_REGISTER_CALLBACK>::value,
	      "registerCallback must match the HWC2 ABI");

static int32_t z1_accept_display_changes(hwc2_device_t *d,
					 hwc2_display_t display)
{
	z1_hwc2 *h = H(d);

	(void)display;
	/* Our validateDisplay() already committed the decisions to the layer
	 * objects; accepting just forgets about the pending change list. */
	h->changed.clear();
	h->validated = true;
	klogf(2, "z1hwc2: acceptDisplayChanges\n");
	return HWC2_ERROR_NONE;
}

static int32_t z1_create_layer(hwc2_device_t *d, hwc2_display_t display,
			       hwc2_layer_t *out_layer)
{
	z1_hwc2 *h = H(d);

	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	if (h->layers.size() >= Z1_MAX_LAYERS)
		return HWC2_ERROR_NO_RESOURCES;

	hwc2_layer_t id = h->next_layer_id++;

	z1_layer l;
	memset(&l, 0, sizeof(l));
	l.id = id;
	l.acquire_fence = -1;
	l.import_failed_fd = -1;
	l.release_fence = -1;
	l.composition = HWC2_COMPOSITION_INVALID;
	l.blend = HWC2_BLEND_MODE_INVALID;
	l.alpha = 1.0f;
	l.fb.src_fd = -1;
	h->layers[id] = l;
	*out_layer = id;
	klogf(2, "z1hwc2: createLayer -> %" PRIu64 "\n", (uint64_t)id);
	return HWC2_ERROR_NONE;
}

static_assert(std::is_same<decltype(&z1_create_layer),
			   HWC2_PFN_CREATE_LAYER>::value,
	      "createLayer must match the HWC2 ABI");

static z1_layer *layer_get(z1_hwc2 *h, hwc2_layer_t id)
{
	std::map<hwc2_layer_t, z1_layer>::iterator it = h->layers.find(id);

	if (it == h->layers.end())
		return nullptr;
	return &it->second;
}

static int32_t z1_destroy_layer(hwc2_device_t *d, hwc2_display_t display,
				hwc2_layer_t layer)
{
	z1_hwc2 *h = H(d);
	z1_layer *l;

	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	l = layer_get(h, layer);
	if (!l)
		return HWC2_ERROR_BAD_LAYER;
	if (l->fb.fb_id)
		fb_forget(h, &l->fb);
	if (l->acquire_fence >= 0)
		close(l->acquire_fence);
	if (l->release_fence >= 0)
		close(l->release_fence);
	for (int i = 0; i < 2; i++)
		dumb_forget(h, &l->staging[i]);
	h->layers.erase(layer);
	klogf(2, "z1hwc2: destroyLayer %" PRIu64 "\n", (uint64_t)layer);
	return HWC2_ERROR_NONE;
}

static int32_t z1_get_display_attribute(hwc2_device_t *d,
					hwc2_display_t display, int32_t config,
					int32_t attribute, int32_t *out_value)
{
	z1_hwc2 *h = H(d);

	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	if (config != 0)
		return HWC2_ERROR_BAD_CONFIG;
	switch (attribute) {
	case HWC2_ATTRIBUTE_WIDTH:
		*out_value = (int32_t)h->width;
		return HWC2_ERROR_NONE;
	case HWC2_ATTRIBUTE_HEIGHT:
		*out_value = (int32_t)h->height;
		return HWC2_ERROR_NONE;
	case HWC2_ATTRIBUTE_VSYNC_PERIOD:
		*out_value = h->mode.vrefresh ?
			     (int32_t)(1000000000 / h->mode.vrefresh) : 16666667;
		return HWC2_ERROR_NONE;
	case HWC2_ATTRIBUTE_DPI_X:
		*out_value = 160 * 1000;
		return HWC2_ERROR_NONE;
	case HWC2_ATTRIBUTE_DPI_Y:
		*out_value = 160 * 1000;
		return HWC2_ERROR_NONE;
	default:
		/* hwcomposer2.h lists no BAD_PARAMETER for this call: an
		 * attribute we do not know must report -1 and succeed. */
		*out_value = -1;
		return HWC2_ERROR_NONE;
	}
}

static int32_t z1_get_display_configs(hwc2_device_t *d,
				      hwc2_display_t display,
				      uint32_t *out_num_configs,
				      hwc2_config_t *out_configs)
{
	(void)d;
	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	if (out_configs)
		out_configs[0] = 0;
	*out_num_configs = 1;
	return HWC2_ERROR_NONE;
}

static int32_t z1_get_active_config(hwc2_device_t *d, hwc2_display_t display,
				    hwc2_config_t *out_config)
{
	(void)d;
	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	*out_config = 0;
	return HWC2_ERROR_NONE;
}

static int32_t z1_set_active_config(hwc2_device_t *d, hwc2_display_t display,
				    hwc2_config_t config)
{
	(void)d;
	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	return config == 0 ? HWC2_ERROR_NONE : HWC2_ERROR_BAD_CONFIG;
}

static int32_t z1_get_display_type(hwc2_device_t *d, hwc2_display_t display,
				   int32_t *out_type)
{
	(void)d;
	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	*out_type = HWC2_DISPLAY_TYPE_PHYSICAL;
	return HWC2_ERROR_NONE;
}

static int32_t z1_get_display_name(hwc2_device_t *d, hwc2_display_t display,
				   uint32_t *out_size, char *out_name)
{
	static const char name[] = "Z1 DSI (mediatek-drm)";
	uint32_t cap = out_size ? *out_size : 0;

	(void)d;
	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	if (out_name && cap > 0) {
		uint32_t n = (uint32_t)sizeof(name);

		if (n > cap)
			n = cap;
		memcpy(out_name, name, n);
		if (cap >= (uint32_t)sizeof(name))
			out_name[sizeof(name) - 1] = '\0';
		else
			out_name[cap - 1] = '\0';
		*out_size = n;
	} else {
		*out_size = (uint32_t)sizeof(name);
	}
	return HWC2_ERROR_NONE;
}

static uint32_t z1_get_max_virtual_display_count(hwc2_device_t *d)
{
	(void)d;
	return 0;
}

static int32_t z1_create_virtual_display(hwc2_device_t *d, uint32_t width,
					 uint32_t height, int32_t *format,
					 hwc2_display_t *out_display)
{
	(void)d;
	(void)width;
	(void)height;
	(void)format;
	(void)out_display;
	return HWC2_ERROR_UNSUPPORTED;
}

static int32_t z1_destroy_virtual_display(hwc2_device_t *d,
					  hwc2_display_t display)
{
	(void)d;
	(void)display;
	return HWC2_ERROR_UNSUPPORTED;
}

static int32_t z1_get_doze_support(hwc2_device_t *d, hwc2_display_t display,
				   int32_t *out_support)
{
	(void)d;
	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	*out_support = 0;
	return HWC2_ERROR_NONE;
}

static int32_t z1_get_hdr_capabilities(hwc2_device_t *d,
				       hwc2_display_t display,
				       uint32_t *out_num_types,
				       int32_t *out_types, float *max_lum,
				       float *max_avg_lum, float *min_lum)
{
	(void)d;
	(void)out_types;
	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	*out_num_types = 0;
	if (max_lum)
		*max_lum = 100.0f;
	if (max_avg_lum)
		*max_avg_lum = 100.0f;
	if (min_lum)
		*min_lum = 0.0f;
	return HWC2_ERROR_NONE;
}

static int32_t z1_get_color_modes(hwc2_device_t *d, hwc2_display_t display,
				  uint32_t *out_num_modes, int32_t *out_modes)
{
	(void)d;
	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	if (out_modes)
		out_modes[0] = 0; /* HAL_COLOR_MODE_NATIVE */
	*out_num_modes = 1;
	return HWC2_ERROR_NONE;
}

static int32_t z1_set_color_mode(hwc2_device_t *d, hwc2_display_t display,
				 int32_t mode)
{
	(void)d;
	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	return mode == 0 ? HWC2_ERROR_NONE : HWC2_ERROR_UNSUPPORTED;
}

static int32_t z1_set_color_transform(hwc2_device_t *d, hwc2_display_t display,
				      const float *matrix, int32_t hint)
{
	z1_hwc2 *h = H(d);
	int identity = 1;

	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	if (matrix) {
		static const float id[16] = { 1, 0, 0, 0, 0, 1, 0, 0,
					      0, 0, 1, 0, 0, 0, 0, 1 };
		int i;

		for (i = 0; i < 16; i++) {
			float dv = matrix[i] - id[i];

			if ((dv < 0 ? -dv : dv) > 1e-4f) {
				identity = 0;
				break;
			}
		}
	}
	/*
	 * SurfaceFlinger applies the colour matrix in GL only when the display
	 * has NO device composition (SurfaceFlinger.cpp: applyColorMatrix =
	 * !hasDeviceComposition && !skipClientColorTransform).  We cannot
	 * program a CTM, so a non-identity matrix forces client composition --
	 * otherwise the transform would be silently dropped.
	 */
	h->color_transform = !identity;
	if (!identity)
		klogf(1, "z1hwc2: non-identity colour matrix (hint=%d) -> "
		     "forcing client composition\n", hint);
	return HWC2_ERROR_NONE;
}

static int32_t z1_set_cursor_position(hwc2_device_t *d, hwc2_display_t display,
				      hwc2_layer_t layer, int32_t x, int32_t y)
{
	(void)d;
	(void)layer;
	(void)x;
	(void)y;
	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	return HWC2_ERROR_UNSUPPORTED;
}

static int32_t z1_set_client_target(hwc2_device_t *d, hwc2_display_t display,
				    buffer_handle_t target,
				    int32_t acquire_fence, int32_t dataspace,
				    hwc_region_t damage)
{
	z1_hwc2 *h = H(d);
	struct z1_handle *gh = (struct z1_handle *)target;

	(void)damage;
	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;

	/*
	 * Ownership: once we return HWC2_ERROR_NONE the HIDL command engine
	 * sets closeFence=false (ComposerCommandEngine.h, executeSetClientTarget)
	 * and never closes the fd -- it is ours now.  Do NOT dup(): a dup()
	 * without closing the passed fd leaks one descriptor per call, and at
	 * 60 fps that is EMFILE in seconds.
	 */
	if (h->client_acquire_fence >= 0)
		close(h->client_acquire_fence);
	bool empty_dmg = region_is_empty_damage(damage);
	bool unchanged = target && target == h->last_client_handle &&
			 acquire_fence < 0 && empty_dmg;
	if (!unchanged)
		h->client_synced = false;
	h->client_damage_empty = empty_dmg;
	h->client_acquire_fence = acquire_fence;
	h->client_target = target;
	h->client_dataspace = dataspace;

	if (target) {
		klogf(2, "z1hwc2: setClientTarget handle=%p fd=%d %dx%d "
		     "stride=%d fmt=%s acquire=%d dataspace=%d\n", (void *)target,
		      gh ? gh->fd : -1, gh ? gh->width : -1,
		      gh ? gh->height : -1, gh ? gh->stride : -1,
		      gh ? hal_fmt_name(gh->format) : "?", acquire_fence,
		      dataspace);
	} else {
		klogf(2, "z1hwc2: setClientTarget null (no client layers)\n");
	}
	return HWC2_ERROR_NONE;
}

static int32_t z1_set_layer_buffer(hwc2_device_t *d, hwc2_display_t display,
				   hwc2_layer_t layer, buffer_handle_t buffer,
				   int32_t acquire_fence)
{
	z1_hwc2 *h = H(d);
	z1_layer *l = layer_get(h, layer);

	(void)display;
	if (!l)
		return HWC2_ERROR_BAD_LAYER;

	if (l->fb.handle != buffer && l->fb.fb_id)
		fb_forget(h, &l->fb);
	bool unchanged = buffer && buffer == l->last_copied_handle &&
			 acquire_fence < 0 && l->damage_is_empty;
	if (!unchanged)
		l->staging_synced = false;
	if (!buffer || buffer != l->handle || acquire_fence >= 0)
		l->damage_is_empty = false;
	l->handle = buffer;
	l->import_failed_fd = -1;
	if (l->acquire_fence >= 0)
		close(l->acquire_fence);
	/* Ownership transfers to us on HWC2_ERROR_NONE (see set_client_target). */
	l->acquire_fence = acquire_fence;
	return HWC2_ERROR_NONE;
}

static int32_t z1_set_layer_surface_damage(hwc2_device_t *d,
					   hwc2_display_t display,
					   hwc2_layer_t layer,
					   hwc_region_t damage)
{
	z1_hwc2 *h = H(d);
	z1_layer *l = layer_get(h, layer);

	(void)display;
	if (!l)
		return HWC2_ERROR_BAD_LAYER;
	if (region_is_empty_damage(damage)) {
		l->damage_is_empty = true;
	} else {
		l->damage_is_empty = false;
		l->staging_synced = false;
	}
	return HWC2_ERROR_NONE;
}

static int32_t z1_set_layer_blend_mode(hwc2_device_t *d, hwc2_display_t display,
				       hwc2_layer_t layer, int32_t mode)
{
	z1_hwc2 *h = H(d);
	z1_layer *l = layer_get(h, layer);

	(void)display;
	if (!l)
		return HWC2_ERROR_BAD_LAYER;
	l->blend = mode;
	return HWC2_ERROR_NONE;
}

static int32_t z1_set_layer_color(hwc2_device_t *d, hwc2_display_t display,
				  hwc2_layer_t layer, hwc_color_t color)
{
	(void)d;
	(void)display;
	(void)layer;
	(void)color;
	return HWC2_ERROR_NONE;
}

static int32_t z1_set_layer_composition_type(hwc2_device_t *d,
					     hwc2_display_t display,
					     hwc2_layer_t layer, int32_t type)
{
	z1_hwc2 *h = H(d);
	z1_layer *l = layer_get(h, layer);

	(void)display;
	if (!l)
		return HWC2_ERROR_BAD_LAYER;
	l->composition = (hwc2_composition_t)type;
	klogf(3, "z1hwc2: layer %" PRIu64 " requested %s\n", (uint64_t)layer,
	      comp_name(l->composition));
	return HWC2_ERROR_NONE;
}

static int32_t z1_set_layer_dataspace(hwc2_device_t *d, hwc2_display_t display,
				      hwc2_layer_t layer, int32_t dataspace)
{
	z1_hwc2 *h = H(d);
	z1_layer *l = layer_get(h, layer);

	(void)display;
	if (!l)
		return HWC2_ERROR_BAD_LAYER;
	l->dataspace = dataspace;
	return HWC2_ERROR_NONE;
}

static int32_t z1_set_layer_display_frame(hwc2_device_t *d,
					  hwc2_display_t display,
					  hwc2_layer_t layer, hwc_rect_t frame)
{
	z1_hwc2 *h = H(d);
	z1_layer *l = layer_get(h, layer);

	(void)display;
	if (!l)
		return HWC2_ERROR_BAD_LAYER;
	l->frame = frame;
	return HWC2_ERROR_NONE;
}

static int32_t z1_set_layer_plane_alpha(hwc2_device_t *d,
					hwc2_display_t display,
					hwc2_layer_t layer, float alpha)
{
	z1_hwc2 *h = H(d);
	z1_layer *l = layer_get(h, layer);

	(void)display;
	if (!l)
		return HWC2_ERROR_BAD_LAYER;
	l->alpha = alpha;
	return HWC2_ERROR_NONE;
}

static int32_t z1_set_layer_sidestream(hwc2_device_t *d, hwc2_display_t display,
				       hwc2_layer_t layer,
				       const native_handle_t *stream)
{
	(void)d;
	(void)display;
	(void)layer;
	(void)stream;
	return HWC2_ERROR_UNSUPPORTED;
}

static int32_t z1_set_layer_source_crop(hwc2_device_t *d,
					hwc2_display_t display,
					hwc2_layer_t layer, hwc_frect_t crop)
{
	z1_hwc2 *h = H(d);
	z1_layer *l = layer_get(h, layer);

	(void)display;
	if (!l)
		return HWC2_ERROR_BAD_LAYER;
	l->crop = crop;
	l->have_crop = true;
	return HWC2_ERROR_NONE;
}

static int32_t z1_set_layer_transform(hwc2_device_t *d, hwc2_display_t display,
				      hwc2_layer_t layer, int32_t transform)
{
	z1_hwc2 *h = H(d);
	z1_layer *l = layer_get(h, layer);

	(void)display;
	if (!l)
		return HWC2_ERROR_BAD_LAYER;
	l->transform = transform;
	return HWC2_ERROR_NONE;
}

static int32_t z1_set_layer_visible_region(hwc2_device_t *d,
					   hwc2_display_t display,
					   hwc2_layer_t layer,
					   hwc_region_t visible)
{
	z1_hwc2 *h = H(d);
	z1_layer *l = layer_get(h, layer);

	(void)display;
	if (!l)
		return HWC2_ERROR_BAD_LAYER;
	/* OVL has no occlusion support; we composite the full layer and let
	 * the layers above cover it.  Only the count is kept for diagnostics. */
	l->visible_rects = (int)visible.numRects;
	return HWC2_ERROR_NONE;
}

static int32_t z1_set_layer_z(hwc2_device_t *d, hwc2_display_t display,
			      hwc2_layer_t layer, uint32_t z)
{
	z1_hwc2 *h = H(d);
	z1_layer *l = layer_get(h, layer);

	(void)display;
	if (!l)
		return HWC2_ERROR_BAD_LAYER;
	l->z = z;
	return HWC2_ERROR_NONE;
}

static int32_t z1_set_output_buffer(hwc2_device_t *d, hwc2_display_t display,
				    buffer_handle_t buffer, int32_t fence)
{
	(void)d;
	(void)display;
	(void)buffer;
	(void)fence;
	return HWC2_ERROR_UNSUPPORTED;
}

static int z1_backlight_read(const char *path, int *value)
{
	char buf[32];
	int fd = open(path, O_RDONLY | O_CLOEXEC);
	if (fd < 0)
		return -errno;
	ssize_t n;
	do {
		n = read(fd, buf, sizeof(buf) - 1);
	} while (n < 0 && errno == EINTR);
	int error = n < 0 ? -errno : 0;
	close(fd);
	if (error)
		return error;
	if (n <= 0 || n == (ssize_t)sizeof(buf) - 1)
		return -EIO;
	buf[n] = '\0';
	char *end;
	errno = 0;
	long result = strtol(buf, &end, 10);
	if (errno || end == buf || result < 0 || result > INT_MAX)
		return -EINVAL;
	while (*end == ' ' || *end == '\n' || *end == '\r' || *end == '\t')
		end++;
	if (*end)
		return -EINVAL;
	*value = (int)result;
	return 0;
}

static int z1_backlight_write(int value)
{
	char buf[32];
	int length = snprintf(buf, sizeof(buf), "%d\n", value);
	int fd = open(Z1_BACKLIGHT_PATH, O_WRONLY | O_CLOEXEC);
	if (fd < 0)
		return -errno;
	ssize_t n;
	do {
		n = write(fd, buf, (size_t)length);
	} while (n < 0 && errno == EINTR);
	int error = n < 0 ? -errno : n != length ? -EIO : 0;
	close(fd);
	if (error)
		return error;
	int actual;
	error = z1_backlight_read(Z1_BACKLIGHT_PATH, &actual);
	return error ? error : actual != value ? -EIO : 0;
}

static int z1_display_blank_write(int value)
{
	char buf[8];
	int length = snprintf(buf, sizeof(buf), "%d\n", value);
	int fd = open(Z1_DISPLAY_BLANK_PATH, O_WRONLY | O_CLOEXEC);

	if (fd < 0)
		return -errno;
	ssize_t n;
	do {
		n = write(fd, buf, (size_t)length);
	} while (n < 0 && errno == EINTR);
	int error = n < 0 ? -errno : n != length ? -EIO : 0;
	close(fd);
	if (error)
		return error;

	/* Only an absent node at the initial open selects the legacy path.
	 * Once a gate write was accepted, require its state to agree. */
	int actual;
	error = z1_backlight_read(Z1_DISPLAY_BLANK_PATH, &actual);
	if (error == -ENOENT)
		return -EIO;
	return error ? error : actual != value ? -EIO : 0;
}

static int32_t z1_set_power_mode(hwc2_device_t *d, hwc2_display_t display,
				 int32_t mode)
{
	z1_hwc2 *h = H(d);
	int current = 0, error = 0;

	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	if (mode == HWC2_POWER_MODE_DOZE || mode == HWC2_POWER_MODE_DOZE_SUSPEND)
		return HWC2_ERROR_UNSUPPORTED;
	if (mode != HWC2_POWER_MODE_ON && mode != HWC2_POWER_MODE_OFF)
		return HWC2_ERROR_BAD_PARAMETER;

	/* Route B retains LK's DSI state. Blank the MT6323 backlight while
	 * the LED driver tracks the level requested by the light HAL. Older
	 * kernels need a saved brightness because OFF writes brightness=0.
	 */
	if (mode == HWC2_POWER_MODE_OFF) {
		error = z1_display_blank_write(1);
		if (!error) {
			h->backlight_gate_applied = true;
		} else if (error == -ENOENT) {
			error = 0;
			if (!h->backlight_blank_applied) {
				if (!z1_backlight_read(Z1_BACKLIGHT_PATH, &current) && current > 0)
					h->backlight_saved = current;
				if (h->backlight_saved <= 0) {
					error = z1_backlight_read(Z1_BACKLIGHT_MAX_PATH, &current);
					if (!error && current > 0)
						h->backlight_saved = current;
					else if (!error)
						error = -EINVAL;
				}
			}
			if (!error)
				error = z1_backlight_write(0);
		}
		if (!error)
			h->backlight_blank_applied = true;
	} else {
		/* The kernel gate survives a SurfaceFlinger/HWC restart. Always clear
		 * it on ON, even if this HWC instance did not apply OFF itself.
		 */
		error = z1_display_blank_write(0);
		if (!h->backlight_gate_applied && (!error || error == -ENOENT)) {
			error = 0;
			/* A legacy OFF wrote brightness=0. Restore it even if the
			 * gate appeared between OFF and ON. A gate-only OFF never
			 * owns the brightness and must not override an explicit zero.
			 */
			if (h->backlight_blank_applied) {
				error = z1_backlight_read(Z1_BACKLIGHT_PATH, &current);
				if (!error && current == 0)
					error = z1_backlight_write(h->backlight_saved);
			}
		}
		if (!error) {
			h->backlight_blank_applied = false;
			h->backlight_gate_applied = false;
		}
	}
	h->wake_pending = error && mode == HWC2_POWER_MODE_ON;
	if (error) {
		klogf(0, "z1hwc2: setPowerMode %d backlight failed: %s\n",
		      mode, strerror(-error));
		return HWC2_ERROR_NO_RESOURCES;
	}
	h->powered_on = mode == HWC2_POWER_MODE_ON;
	klogf(1, "z1hwc2: setPowerMode %d -> %s (backlight saved=%d)\n", mode,
	      h->powered_on ? "ON" : "OFF", h->backlight_saved);
	return HWC2_ERROR_NONE;
}

/* Pie records the ON request even if the HAL cannot clear the gate. Retry
 * before the next frame, since SurfaceFlinger may never send another ON. */
static int32_t z1_retry_pending_wake(z1_hwc2 *h)
{
	return h->wake_pending ? z1_set_power_mode(h, 0, HWC2_POWER_MODE_ON)
			       : HWC2_ERROR_NONE;
}

static int32_t z1_set_vsync_enabled(hwc2_device_t *d, hwc2_display_t display,
				    int32_t enabled)
{
	z1_hwc2 *h = H(d);

	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	h->vsync_on = (enabled == HWC2_VSYNC_ENABLE);
	if (g_verbose >= 1)
		klogf(1, "z1hwc2: setVsyncEnabled(%d) -> %s\n", enabled,
		      h->vsync_on ? "on" : "off");
	return HWC2_ERROR_NONE;
}

static int32_t z1_get_display_requests(hwc2_device_t *d,
				       hwc2_display_t display,
				       int32_t *out_display_requests,
				       uint32_t *out_num_elements,
				       hwc2_layer_t *out_layers,
				       int32_t *out_layer_requests)
{
	(void)d;
	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	*out_display_requests = 0;
	*out_num_elements = 0;
	(void)out_layers;
	(void)out_layer_requests;
	return HWC2_ERROR_NONE;
}

static int32_t z1_get_changed_composition_types(hwc2_device_t *d,
						hwc2_display_t display,
						uint32_t *out_num_elements,
						hwc2_layer_t *out_layers,
						int32_t *out_types)
{
	z1_hwc2 *h = H(d);
	uint32_t n;

	(void)display;
	if (!h->validated)
		return HWC2_ERROR_NOT_VALIDATED;
	n = (uint32_t)h->changed.size();
	if (!out_layers || !out_types) {
		*out_num_elements = n;
		return HWC2_ERROR_NONE;
	}
	if (*out_num_elements < n) {
		*out_num_elements = n;
		return HWC2_ERROR_NONE;
	}
	for (uint32_t i = 0; i < n; i++) {
		out_layers[i] = h->changed[i].first;
		out_types[i] = h->changed[i].second;
	}
	*out_num_elements = n;
	return HWC2_ERROR_NONE;
}

static int32_t z1_get_release_fences(hwc2_device_t *d, hwc2_display_t display,
				     uint32_t *out_num_elements,
				     hwc2_layer_t *out_layers,
				     int32_t *out_fences)
{
	z1_hwc2 *h = H(d);
	uint32_t n = 0;

	(void)display;
	if (!out_layers || !out_fences) {
		*out_num_elements = (uint32_t)h->layers.size();
		return HWC2_ERROR_NONE;
	}
	for (std::map<hwc2_layer_t, z1_layer>::iterator it = h->layers.begin();
	     it != h->layers.end(); ++it) {
		z1_layer *l = &it->second;

		if (n >= *out_num_elements)
			break;
		/* Every producer source has already been copied. This remains
		 * true when a layer changes from DEVICE to CLIENT. */
		out_layers[n] = it->first;
		out_fences[n] = l->release_fence;
		l->release_fence = -1;
		n++;
	}
	*out_num_elements = n;
	return HWC2_ERROR_NONE;
}

static int32_t z1_get_client_target_support(hwc2_device_t *d,
					    hwc2_display_t display,
					    uint32_t width, uint32_t height,
					    int32_t format, int32_t dataspace)
{
	z1_hwc2 *h = H(d);

	(void)dataspace;
	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	if (width == h->width && height == h->height &&
	    (format == HAL_PIXEL_FORMAT_RGBA_8888 ||
	     format == HAL_PIXEL_FORMAT_RGBX_8888))
		return HWC2_ERROR_NONE;
	/* Anything else may still be handled through the copy fallback. */
	if (hal_bpp(format) && width > 0 && height > 0)
		return HWC2_ERROR_NONE;
	return HWC2_ERROR_UNSUPPORTED;
}

/* -------------------------------------------------------------- validate --- */

/* Every layer uses private scanout. The common copy helper also pads staging
 * layers to the kernel's 64x64 framebuffer minimum without changing the crop. */
static int layer_copy_sync(z1_hwc2 *h, z1_layer *l)
{
	return copy_into_dumb(h, &l->staging[l->copy_slot], l->handle);
}

/*
 * True when this layer can be the bottom-most OVL plane with no client target
 * underneath: it must cover the whole display and be fully opaque.  Otherwise
 * whatever the OVL shows outside its rectangle is undefined, and the safe
 * choice is to keep plane 0 for the client target.
 */
static bool layer_can_be_background(const z1_layer *l, uint32_t w, uint32_t h)
{
	if (!l || !l->handle)
		return false;
	if (l->frame.left > 0 || l->frame.top > 0)
		return false;
	if (l->frame.right < (int)w || l->frame.bottom < (int)h)
		return false;
	if (l->alpha != 1.0f || l->blend != HWC2_BLEND_MODE_NONE)
		return false;
	return true;
}

static int32_t z1_validate_display(hwc2_device_t *d, hwc2_display_t display,
				   uint32_t *out_num_types,
				   uint32_t *out_num_requests)
{
	z1_hwc2 *h = H(d);
	std::vector<z1_layer *> order;
	std::vector<z1_policy_layer> pl;
	std::vector<z1_policy_result> pr;

	*out_num_types = 0;
	*out_num_requests = 0;
	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;

	h->changed.clear();
	h->mode_force_client = prop_int("debug.z1.hwc.mode", 1) == 0;
	g_verbose = prop_int("debug.z1.hwc.verbose", 1);

	/* ascend by z, ties by creation order (stable) */
	for (std::map<hwc2_layer_t, z1_layer>::iterator it = h->layers.begin();
	     it != h->layers.end(); ++it)
		order.push_back(&it->second);
	std::sort(order.begin(), order.end(),
		  [](const z1_layer *a, const z1_layer *b) {
			  if (a->z != b->z)
				  return a->z < b->z;
			  return a->id < b->id;
		  });

	pl.resize(order.size());
	pr.resize(order.size());

	for (size_t i = 0; i < order.size(); i++) {
		z1_layer *l = order[i];
		struct z1_handle *gh = (struct z1_handle *)l->handle;
		z1_policy_layer *p = &pl[i];

		memset(p, 0, sizeof(*p));
		p->id = l->id;
		p->z = l->z;
		p->requested_type = (int)l->composition;
		p->transform = (int)l->transform;
		p->frame_l = l->frame.left;
		p->frame_t = l->frame.top;
		p->frame_r = l->frame.right;
		p->frame_b = l->frame.bottom;
		p->have_crop = l->have_crop;
		p->display_w = (int)h->width;
		p->display_h = (int)h->height;

		if (l->handle && gh->magic == Z1_HANDLE_MAGIC && gh->fd >= 0 &&
		    gh->width > 0 && gh->height > 0 && gh->stride > 0) {
			p->handle_ok = 1;
			p->buf_w = gh->width;
			p->buf_h = gh->height;
		}
		if (p->have_crop && p->handle_ok)
			p->unsupported_crop =
				!z1_policy_crop_edge(l->crop.left, p->buf_w, &p->crop_l) ||
				!z1_policy_crop_edge(l->crop.right, p->buf_w, &p->crop_r) ||
				!z1_policy_crop_edge(l->crop.top, p->buf_h, &p->crop_t) ||
				!z1_policy_crop_edge(l->crop.bottom, p->buf_h, &p->crop_b);
		p->format_ok = hal_bpp(gh ? gh->format : -1) &&
			       hal_to_drm(gh ? gh->format : -1);

		/* Importability here means the private-copy path is supported.
		 * No producer GEM is ever handed to KMS, including on errors. */
		p->importable = p->handle_ok && p->format_ok;
		if (l->lost_fb) {
			p->importable = 0;
			l->lost_fb = false;
		}
	}

	/* setClientTarget runs after validate. Never infer the current frame's
	 * client composition from the previous frame's buffer. */
	h->client_expected = z1_policy_with_client_target(
		pl.data(), (int)pl.size(), h->plane_count,
		h->mode_force_client || h->color_transform,
		!order.empty() && layer_can_be_background(order[0], h->width, h->height),
		pr.data());

	for (size_t i = 0; i < order.size(); i++) {
		z1_layer *l = order[i];
		z1_policy_result *r = &pr[i];
		hwc2_composition_t want =
			(r->type == Z1_POLICY_DEVICE) ? HWC2_COMPOSITION_DEVICE
						      : HWC2_COMPOSITION_CLIENT;

		if (want != HWC2_COMPOSITION_DEVICE) {
			l->staging_synced = false;
			l->damage_is_empty = false;
			if (l->fb.fb_id) {
				/* Do not pin dma-bufs of layers that the GPU will
				 * composite. */
				fb_forget(h, &l->fb);
			}
		}
		if (l->composition != want && r->report) {
			h->changed.push_back(std::make_pair(l->id, (int32_t)want));
			if (g_verbose >= 1)
				klogf(1, "z1hwc2: report layer %" PRIu64
				      " %s -> %s (%s)\n", (uint64_t)l->id,
				      comp_name(l->composition), comp_name(want),
				      r->why ? r->why : "deviceable");
		}
		l->composition = want;

		if (g_verbose >= 2 && (h->frames < 3 || !h->changed.empty())) {
			struct z1_handle *gh = (struct z1_handle *)l->handle;

			if (want == HWC2_COMPOSITION_DEVICE)
				klogf(2, "z1hwc2: layer %" PRIu64 " z=%u DEVICE "
				     "(%dx%d+%d+%d src=%.0fx%.0f+%.0f+%.0f "
				     "fmt=%s alpha=%.2f blend=%d vis=%d)\n",
				      (uint64_t)l->id, l->z,
				      l->frame.right - l->frame.left,
				      l->frame.bottom - l->frame.top,
				      l->frame.left, l->frame.top,
				      l->crop.right - l->crop.left,
				      l->crop.bottom - l->crop.top, l->crop.left,
				      l->crop.top,
				      gh ? hal_fmt_name(gh->format) : "?",
				      l->alpha, l->blend, l->visible_rects);
			else
				klogf(2, "z1hwc2: layer %" PRIu64 " z=%u CLIENT "
				     "(%s)\n", (uint64_t)l->id, l->z,
				      r->why ? r->why : "?");
		}
	}

	h->validated = true;
	*out_num_types = (uint32_t)h->changed.size();
	*out_num_requests = 0;
	if (g_verbose >= 1 &&
	    (h->frames < 3 || !h->changed.empty() || h->frames % 600 == 0)) {
		size_t used = std::count_if(pr.begin(), pr.end(), [](const z1_policy_result &r) {
			return r.type == Z1_POLICY_DEVICE;
		});
		klogf(1, "z1hwc2: validate: layers=%zu device=%zu client=%zu "
		     "changes=%zu frame=%" PRIu64 "\n", order.size(), used,
		      order.size() - used, h->changed.size(), h->frames);
	}
	return h->changed.empty() ? HWC2_ERROR_NONE : HWC2_ERROR_HAS_CHANGES;
}

/* --------------------------------------------------------------- present --- */

static int32_t z1_present_display(hwc2_device_t *d, hwc2_display_t display,
				  int32_t *out_retire_fence)
{
	z1_hwc2 *h = H(d);
	drmModeAtomicReq *req;
	std::vector<z1_layer *> device_layers;
	std::vector<std::pair<z1_layer *, z1_dumb *> > scanned;
	std::vector<z1_layer *> copied_layers;
	std::vector<int> fence_slots;
	int32_t commit_fence = -1;
	uint32_t client_fb = 0;
	uint32_t client_w = 0, client_h = 0;
	const char *client_how = "none";
	uint32_t flags = 0;
	int slot = 0;
	int ret;
	bool plane_ok = true;

	*out_retire_fence = -1;
	if (display != 0)
		return HWC2_ERROR_BAD_DISPLAY;
	z1_lock_guard stats_lock(present_stats_lock);
	h->present_calls++;
	if (z1_retry_pending_wake(h) != HWC2_ERROR_NONE) {
		h->present_error++;
		return HWC2_ERROR_NO_RESOURCES;
	}
	if (!h->powered_on) {
		h->present_skipped++;
		klogf(3, "z1hwc2: present skipped (display off)\n");
		return HWC2_ERROR_NONE;
	}
	if (!h->crtc_out_fence_prop || !complete_commit(h, 100)) {
		h->present_busy++;
		klogf(0, "z1hwc2: previous commit is incomplete or invalid; retaining scanout\n");
		return HWC2_ERROR_NO_RESOURCES;
	}

	h->frames++;

	/* Wait for producers before touching their memory. */
	for (std::map<hwc2_layer_t, z1_layer>::iterator it = h->layers.begin();
	     it != h->layers.end(); ++it) {
		z1_layer *l = &it->second;

		if (l->composition != HWC2_COMPOSITION_DEVICE)
			continue;
		if (l->acquire_fence >= 0) {
			uint64_t wait_start =
				read_clock_ns(CLOCK_MONOTONIC);

			ret = wait_fence(l->acquire_fence, 100);
			record_acquire_wait(h, wait_start, ret);
			if (ret < 0) {
				h->present_error++;
				klogf(0, "z1hwc2: layer %" PRIu64
				      " acquire fence fd=%d failed: %s\n",
				      (uint64_t)l->id, l->acquire_fence,
				      strerror(-ret));
				/* Keep ownership for retry/replacement/destruction.
				 * HWC2 has no timeout error; preserve validation and
				 * report that this frame cannot be presented. */
				return HWC2_ERROR_NO_RESOURCES;
			}
			close(l->acquire_fence);
			l->acquire_fence = -1;
		}
	}
	if (h->client_expected && h->client_acquire_fence >= 0) {
		uint64_t wait_start = read_clock_ns(CLOCK_MONOTONIC);

		ret = wait_fence(h->client_acquire_fence, 100);
		record_acquire_wait(h, wait_start, ret);
		if (ret < 0) {
			h->present_error++;
			klogf(0, "z1hwc2: client target acquire fence fd=%d "
			      "failed: %s\n", h->client_acquire_fence,
			      strerror(-ret));
			return HWC2_ERROR_NO_RESOURCES;
		}
		close(h->client_acquire_fence);
		h->client_acquire_fence = -1;
	}

	/* The previous frame's client target must not be re-shown on a frame
	 * where the validate pass decided that every layer goes to hardware. */
	if (!h->client_expected) {
		client_fb = 0;
		h->client_synced = false;
		client_how = "unused (all layers on hardware planes)";
	} else {
		const z1_handle *cgh = (const z1_handle *)h->client_target;

		uint64_t wall_start = read_clock_ns(CLOCK_MONOTONIC);
		uint64_t cpu_start = read_clock_ns(CLOCK_THREAD_CPUTIME_ID);

		ret = client_target_fb(h, &client_fb, &client_w, &client_h,
				      &client_how);
		if (!strcmp(client_how, "cached")) {
			h->copy_skipped++;
		} else {
			size_t copy_bytes = !ret && client_fb && cgh
				? (size_t)client_w * client_h * hal_bpp(cgh->format) : 0;
			record_copy(h, copy_bytes, wall_start,
				    read_clock_ns(CLOCK_MONOTONIC), cpu_start,
				    read_clock_ns(CLOCK_THREAD_CPUTIME_ID), ret);
		}
		if (ret != 0 || !client_fb) {
			h->present_error++;
			h->client_synced = false;
			/* A required target may also be absent (success with fb=0).
			 * Neither failure permits a partial/blank frame commit. */
			klogf(0, "z1hwc2: required client target unavailable "
			      "(ret=%d fb=%u path=%s)\n", ret, client_fb,
			      client_how);
			return HWC2_ERROR_NO_RESOURCES;
		}
	}
	/* The client target path decides whether a client-composed frame can be
	 * shown at all, so make a change of path visible without verbose=3. */
	if (h->client_how_last != client_how && g_verbose >= 1) {
		h->client_how_last = client_how;
		klogf(1, "z1hwc2: client target path: %s (fb=%u %ux%u expected=%d)\n",
		      client_how, client_fb, client_w, client_h,
		      h->client_expected ? 1 : 0);
	}

	/* Collect device layers bottom-to-top. */
	for (std::map<hwc2_layer_t, z1_layer>::iterator it = h->layers.begin();
	     it != h->layers.end(); ++it) {
		z1_layer *l = &it->second;

		if (l->composition == HWC2_COMPOSITION_DEVICE)
			device_layers.push_back(l);
	}
	std::sort(device_layers.begin(), device_layers.end(),
		  [](const z1_layer *a, const z1_layer *b) {
			  if (a->z != b->z)
				  return a->z < b->z;
			  return a->id < b->id;
		  });

	req = drmModeAtomicAlloc();
	if (!req) {
		h->present_error++;
		return HWC2_ERROR_NO_RESOURCES;
	}

	if (!h->modeset_done && h->connector_crtc_prop && h->crtc_mode_prop &&
	    h->crtc_active_prop) {
		uint32_t blob = 0;

		/* Retried every frame until it succeeds: destroy the old blob
		 * first or each attempt leaks a kernel object. */
		if (h->mode_blob) {
			drmModeDestroyPropertyBlob(h->drm_fd, h->mode_blob);
			h->mode_blob = 0;
		}
		if (drmModeCreatePropertyBlob(h->drm_fd, &h->mode,
					      sizeof(h->mode), &blob) == 0) {
			h->mode_blob = blob;
			plane_ok &= add_prop(req, "connector CRTC_ID", h->connector_id,
				 h->connector_crtc_prop, h->crtc_id);
			plane_ok &= add_prop(req, "crtc MODE", h->crtc_id, h->crtc_mode_prop,
				 blob);
			plane_ok &= add_prop(req, "crtc ACTIVE", h->crtc_id, h->crtc_active_prop,
				 1);
			flags |= DRM_MODE_ATOMIC_ALLOW_MODESET;
		}
	}

	if (client_fb && slot < h->plane_count) {
		hwc_frect_t crop;

		memset(&crop, 0, sizeof(crop));
		crop.right = (float)client_w;
		crop.bottom = (float)client_h;
		plane_ok &= program_plane(h, req, slot, client_fb, 0, 0, (int)client_w,
			      (int)client_h, &crop, 1.0f,
			      HWC2_BLEND_MODE_NONE, false);
		slot++;
	}
	for (size_t i = 0; i < device_layers.size() &&
			   slot < h->plane_count; i++) {
		z1_layer *l = device_layers[i];
		auto gh = (const z1_handle *)l->handle;
		z1_dumb *copy = nullptr;

		if (layer_can_reuse_staging(l)) {
			copy = &l->staging[l->copy_slot ^ 1];
			h->copy_skipped++;
		} else {
			uint64_t wall_start = read_clock_ns(CLOCK_MONOTONIC);
			uint64_t cpu_start = read_clock_ns(CLOCK_THREAD_CPUTIME_ID);
			int copy_ret = layer_copy_sync(h, l);
			size_t copy_bytes = !copy_ret
				? (size_t)gh->width * gh->height * hal_bpp(gh->format) : 0;

			record_copy(h, copy_bytes, wall_start,
				    read_clock_ns(CLOCK_MONOTONIC), cpu_start,
				    read_clock_ns(CLOCK_THREAD_CPUTIME_ID), copy_ret);
			if (copy_ret) {
				h->present_error++;
				l->lost_fb = true;
				l->staging_synced = false;
				drmModeAtomicFree(req);
				return HWC2_ERROR_NO_RESOURCES;
			}
			copy = &l->staging[l->copy_slot];
			copied_layers.push_back(l);
		}
		hwc_frect_t whole{};
		whole.right = (float)gh->width;
		whole.bottom = (float)gh->height;
		plane_ok &= program_plane(h, req, slot, copy->fb_id,
				  l->frame.left, l->frame.top,
				  l->frame.right - l->frame.left,
				  l->frame.bottom - l->frame.top,
				  l->have_crop ? &l->crop : &whole,
				  l->alpha, l->blend,
				  copy->fourcc == DRM_FORMAT_ABGR8888 ||
					  copy->fourcc == DRM_FORMAT_ARGB8888);
		scanned.push_back(std::make_pair(l, copy));
		slot++;
	}
	for (int p = slot; p < h->plane_count; p++)
		plane_ok &= program_plane(h, req, p, 0, 0, 0, 0, 0, nullptr, 1.0f, 0, false);

	if (scanned.size() != device_layers.size() || !plane_ok) {
		h->present_error++;
		drmModeAtomicFree(req);
		return HWC2_ERROR_NO_RESOURCES;
	}
	if (!reserve_fence_slots(h->drm_fd, 1, &fence_slots)) {
		h->present_error++;
		drmModeAtomicFree(req);
		return HWC2_ERROR_NO_RESOURCES;
	}
	{
		uint64_t commit_start = read_clock_ns(CLOCK_MONOTONIC);

		ret = commit_with_fence(h, req, flags, &commit_fence);
		record_commit(h, commit_start, ret);
	}
	if (ret) {
		int err = errno;

		h->commit_fail++;
		klogf(0, "z1hwc2: atomic commit failed: %s "
		     "(flags=%#x planes_used=%d device=%zu client_fb=%u "
		     "first=%d)\n", strerror(err), flags, slot,
		      device_layers.size(), client_fb, h->modeset_done ? 0 : 1);
		if (!h->modeset_done) {
			/* Retry as a plain plane commit: the CRTC may already
			 * be active from the fbdev. */
			drmModeAtomicFree(req);
			req = drmModeAtomicAlloc();
			if (req) {
				plane_ok = true;
				slot = 0;
				if (client_fb && slot < h->plane_count) {
					hwc_frect_t crop;

					memset(&crop, 0, sizeof(crop));
					crop.right = (float)client_w;
					crop.bottom = (float)client_h;
					plane_ok &= program_plane(h, req, slot, client_fb,
						      0, 0, (int)client_w,
						      (int)client_h, &crop, 1.0f,
						      HWC2_BLEND_MODE_NONE, false);
					slot++;
				}
				for (const auto &entry : scanned) {
					z1_layer *l = entry.first;
					uint32_t fb = entry.second->fb_id;
					uint32_t fmt = entry.second->fourcc;
					hwc_frect_t small_crop{};
					auto gh = (const z1_handle *)l->handle;
					small_crop.right = (float)gh->width;
					small_crop.bottom = (float)gh->height;
					plane_ok &= program_plane(h, req, slot, fb,
						      l->frame.left, l->frame.top,
						      l->frame.right - l->frame.left,
						      l->frame.bottom - l->frame.top,
						      l->have_crop ? &l->crop : &small_crop,
						      l->alpha, l->blend,
						      fmt == DRM_FORMAT_ABGR8888 ||
							      fmt == DRM_FORMAT_ARGB8888);
					slot++;
				}
				for (int p = slot; p < h->plane_count; p++)
					plane_ok &= program_plane(h, req, p, 0, 0, 0, 0, 0,
						      nullptr, 1.0f, 0, false);
				if (commit_fence >= 0)
					close(commit_fence);
				{
					uint64_t commit_start =
						read_clock_ns(CLOCK_MONOTONIC);

					ret = plane_ok
						? commit_with_fence(h, req, 0,
								    &commit_fence)
						: -1;
					record_commit(h, commit_start, ret);
				}
				if (ret == 0) {
					klogf(1, "z1hwc2: plane-only commit "
					     "accepted (no modeset)\n");
					err = 0;
					flags = 0;
				}
			}
		}
		if (ret) {
			h->present_error++;
			drmModeAtomicFree(req);
			close_fence_slots(&fence_slots);
			if (commit_fence >= 0)
				close(commit_fence);
			h->last_device_layers = (uint32_t)device_layers.size();
			/*
			 * Tell the truth: the frame did NOT reach the display.
			 * Returning NONE here (as an earlier version did) makes
			 * SurfaceFlinger believe the frame is on screen and it
			 * silently freezes.
			 */
			return HWC2_ERROR_NO_RESOURCES;
		}
	}
	drmModeAtomicFree(req);

	/* KMS accepted this frame. Keep its resources even if completion is
	 * delayed. A following present must pass complete_commit() before it
	 * can copy another frame or retire these framebuffer objects. */
	if (commit_fence < 0) {
		h->present_error++;
		h->commit_broken = true;
		close_fence_slots(&fence_slots);
		klogf(0, "z1hwc2: successful commit returned no completion fence\n");
		return HWC2_ERROR_NO_RESOURCES;
	}
	for (int fd : fence_slots) {
		int copied;
		do {
			copied = dup3(commit_fence, fd, O_CLOEXEC);
		} while (copied < 0 && (errno == EINTR || errno == EBUSY));
		if (copied < 0) {
			h->present_error++;
			h->commit_broken = true;
			h->commit_fence = commit_fence;
			close_fence_slots(&fence_slots);
			return HWC2_ERROR_NO_RESOURCES;
		}
	}
	h->commit_fence = fence_slots[0];
	for (auto &entry : h->layers) {
		z1_layer *l = &entry.second;

		if (l->release_fence >= 0)
			close(l->release_fence);
		l->release_fence = -1; /* source read finished before KMS commit */
	}
	/* All reserved fds have transferred to the HAL/layers. */
	fence_slots.clear();
	*out_retire_fence = commit_fence;
	h->submitted_release.swap(h->pending_release);
	if (!strcmp(client_how, "copied")) {
		const auto *cgh = (const z1_handle *)h->client_target;
		h->client_copy_slot ^= 1;
		h->client_synced = (cgh && cgh->magic == Z1_HANDLE_MAGIC);
		if (h->client_synced) {
			h->last_client_handle = h->client_target;
			h->last_client_fd = cgh->fd;
			h->last_client_w = cgh->width;
			h->last_client_h = cgh->height;
			h->last_client_stride = cgh->stride;
			h->last_client_format = cgh->format;
			h->last_client_offset = cgh->offset;
		}
	}
	for (z1_layer *l : copied_layers) {
		const auto *lgh = (const z1_handle *)l->handle;
		l->copy_slot ^= 1;
		l->staging_synced = (lgh && lgh->magic == Z1_HANDLE_MAGIC);
		if (l->staging_synced) {
			l->last_copied_handle = l->handle;
			l->last_copied_fd = lgh->fd;
			l->last_copied_w = lgh->width;
			l->last_copied_h = lgh->height;
			l->last_copied_stride = lgh->stride;
			l->last_copied_format = lgh->format;
			l->last_copied_offset = lgh->offset;
		}
	}
	(void)complete_commit(h, 0);

	h->last_present_ms = now_ms();

	if (!h->modeset_done) {
		/*
		 * Latch only when the commit actually carried the modeset, or
		 * when there was nothing to modeset.  A plane-only fallback
		 * returns success even if the CRTC is disabled (every plane
		 * simply clips to nothing), so latching on it could leave the
		 * panel dark forever.  Retry the full modeset next frame, but
		 * give up after a few attempts so a kernel that keeps rejecting
		 * it does not double the commit count for every frame.
		 */
		if ((flags & DRM_MODE_ATOMIC_ALLOW_MODESET) ||
		    !h->crtc_mode_prop) {
			h->modeset_done = true;
			if (flags & DRM_MODE_ATOMIC_ALLOW_MODESET)
				klogf(1, "z1hwc2: first commit done with "
				     "modeset: %ux%u\n", h->width, h->height);
			else
				klogf(1, "z1hwc2: first commit done (no mode "
				     "property, plane-only): %ux%u\n",
				      h->width, h->height);
		} else if (++h->modeset_tries >= 5) {
			h->modeset_done = true;
			klogf(0, "z1hwc2: giving up on the modeset after %d "
			     "attempts; using plane-only commits\n",
			      h->modeset_tries);
		} else {
			klogf(1, "z1hwc2: plane-only commit accepted but the "
			     "modeset is still pending (attempt %d)\n",
			      h->modeset_tries);
		}
	}
	h->last_device_layers = (uint32_t)device_layers.size();
	{
		uint32_t client_layers = 0;

		for (std::map<hwc2_layer_t, z1_layer>::iterator it =
			     h->layers.begin();
		     it != h->layers.end(); ++it)
			if (it->second.composition ==
			    HWC2_COMPOSITION_CLIENT)
				client_layers++;
		h->last_client_layers = client_layers;
		h->present_ok++;
		h->device_layers_total += device_layers.size();
		h->client_layers_total += client_layers;
		h->max_device_layers =
			std::max(h->max_device_layers, h->last_device_layers);
		h->max_client_layers =
			std::max(h->max_client_layers, h->last_client_layers);
		if (h->client_expected)
			h->client_frames++;
		else
			h->device_only_frames++;
	}
	if (!h->first_commit_logged || h->frames % 600 == 0) {
		h->first_commit_logged = true;
		klogf(1, "z1hwc2: frame %" PRIu64 ": device=%zu client=%s "
		     "plane0=%s copies=%" PRIu64 " bytes=%" PRIu64
		     " copy_wall_ns=%" PRIu64 " copy_cpu_ns=%" PRIu64 "\n",
		      h->frames, device_layers.size(), client_how,
		      client_fb ? "used" : "none", h->copy_calls,
		      h->copy_bytes, h->copy_wall_ns, h->copy_cpu_ns);
	}
	return HWC2_ERROR_NONE;
}

static void z1_dump(hwc2_device_t *d, uint32_t *out_size, char *out_buffer)
{
	z1_hwc2 *h = H(d);

	if (!out_size)
		return;

	auto build_dump = [&]() {
		char text[4096];
		z1_try_lock stats(present_stats_lock);
		if (!stats.owns_lock()) {
			h->dump_text = "z1hwc2_metrics unavailable=present_in_progress\n";
			return;
		}
		uint64_t now = now_ms();
		uint64_t uptime = now >= h->opened_ms
			? now - h->opened_ms : 0;
		uint64_t copy_bps = uptime
			? h->copy_bytes * 1000ull / uptime : 0;
		uint32_t vsync_callbacks =
			__atomic_load_n(&h->vsync_callbacks, __ATOMIC_RELAXED);
		uint32_t vsync_failures =
			__atomic_load_n(&h->vsync_failures, __ATOMIC_RELAXED);
		uint32_t vsync_intervals;
		uint64_t avg_vsync_ns, max_vsync_ns;
		{
			z1_lock_guard lock(vsync_stats_lock);
			vsync_intervals = h->vsync_intervals;
			avg_vsync_ns = vsync_intervals
				? h->vsync_interval_ns / vsync_intervals : 0;
			max_vsync_ns = h->vsync_interval_max_ns;
		}
		int n;

		n = snprintf(text, sizeof(text),
			"z1hwc2_metrics version=%s opened_ms=%" PRIu64
			" uptime_ms=%" PRIu64
			" config=%ux%u@%u crtc=%u conn=%u planes=%d"
			" frames=%" PRIu64 " present_calls=%" PRIu64
			" present_ok=%" PRIu64 " present_busy=%" PRIu64
			" present_error=%" PRIu64 " present_skipped=%" PRIu64
			" commit_calls=%" PRIu64 " commit_ok=%" PRIu64
			" commit_fail=%" PRIu64
			" composition_last_device=%u composition_last_client=%u"
			" composition_max_device=%u composition_max_client=%u"
			" device_only_frames=%" PRIu64 " client_frames=%" PRIu64
			" device_layers_total=%" PRIu64
			" client_layers_total=%" PRIu64
			" direct_import=0 copy_path=1"
			" copy_calls=%" PRIu64 " copy_ok=%" PRIu64
			" copy_fail=%" PRIu64 " copy_skipped=%" PRIu64
			" copy_bytes=%" PRIu64
			" copy_wall_ns=%" PRIu64 " copy_cpu_ns=%" PRIu64
			" copy_wall_max_ns=%" PRIu64 " copy_cpu_max_ns=%" PRIu64
			" copy_bytes_per_sec=%" PRIu64
			" acquire_waits=%" PRIu64 " acquire_wait_ok=%" PRIu64
			" acquire_wait_fail=%" PRIu64
			" acquire_wait_ns=%" PRIu64
			" acquire_wait_max_ns=%" PRIu64
			" kms_waits=%" PRIu64 " kms_wait_ok=%" PRIu64
			" kms_wait_fail=%" PRIu64 " kms_wait_ns=%" PRIu64
			" kms_wait_max_ns=%" PRIu64
			" commit_wall_ns=%" PRIu64
			" commit_wall_max_ns=%" PRIu64
			" vsync_callbacks=%u vsync_failures=%u"
			" vsync_intervals=%u vsync_avg_interval_ns=%" PRIu64
			" vsync_max_interval_ns=%" PRIu64 "\n",
			Z1_HWC_VERSION, h->opened_ms, uptime, h->width,
			h->height, h->mode.vrefresh, h->crtc_id, h->connector_id,
			h->plane_count, h->frames, h->present_calls,
			h->present_ok, h->present_busy, h->present_error,
			h->present_skipped, h->commit_calls, h->commit_ok,
			h->commit_fail, h->last_device_layers,
			h->last_client_layers, h->max_device_layers,
			h->max_client_layers, h->device_only_frames,
			h->client_frames, h->device_layers_total,
			h->client_layers_total, h->copy_calls, h->copy_ok,
			h->copy_fail, h->copy_skipped, h->copy_bytes, h->copy_wall_ns,
			h->copy_cpu_ns, h->copy_wall_max_ns,
			h->copy_cpu_max_ns, copy_bps, h->acquire_waits,
			h->acquire_wait_ok, h->acquire_wait_fail,
			h->acquire_wait_ns, h->acquire_wait_max_ns,
			h->kms_waits, h->kms_wait_ok, h->kms_wait_fail,
			h->kms_wait_ns, h->kms_wait_max_ns,
			h->commit_wall_ns, h->commit_wall_max_ns,
			vsync_callbacks, vsync_failures, vsync_intervals,
			avg_vsync_ns, max_vsync_ns);
		if (n < 0)
			n = 0;
		if (n >= (int)sizeof(text))
			n = (int)sizeof(text) - 1;

		h->dump_text.assign(text, (size_t)n);
	};

	static z1_mutex dump_lock;
	z1_lock_guard dump_guard(dump_lock);
	if (!out_buffer) {
		build_dump();
		*out_size = (uint32_t)h->dump_text.size();
		return;
	}
	{
		size_t n = h->dump_text.size();

		if (n > *out_size)
			n = *out_size;
		if (n)
			memcpy(out_buffer, h->dump_text.data(), n);
		*out_size = (uint32_t)n;
	}
}

/* ------------------------------------------------------------- getFunction --- */

static hwc2_function_pointer_t z1_get_function(hwc2_device_t *d,
					       int32_t descriptor)
{
	(void)d;
	switch (descriptor) {
	case HWC2_FUNCTION_ACCEPT_DISPLAY_CHANGES:
		return (hwc2_function_pointer_t)z1_accept_display_changes;
	case HWC2_FUNCTION_CREATE_LAYER:
		return (hwc2_function_pointer_t)z1_create_layer;
	case HWC2_FUNCTION_CREATE_VIRTUAL_DISPLAY:
		return (hwc2_function_pointer_t)z1_create_virtual_display;
	case HWC2_FUNCTION_DESTROY_LAYER:
		return (hwc2_function_pointer_t)z1_destroy_layer;
	case HWC2_FUNCTION_DESTROY_VIRTUAL_DISPLAY:
		return (hwc2_function_pointer_t)z1_destroy_virtual_display;
	case HWC2_FUNCTION_DUMP:
		return (hwc2_function_pointer_t)z1_dump;
	case HWC2_FUNCTION_GET_ACTIVE_CONFIG:
		return (hwc2_function_pointer_t)z1_get_active_config;
	case HWC2_FUNCTION_GET_CHANGED_COMPOSITION_TYPES:
		return (hwc2_function_pointer_t)z1_get_changed_composition_types;
	case HWC2_FUNCTION_GET_CLIENT_TARGET_SUPPORT:
		return (hwc2_function_pointer_t)z1_get_client_target_support;
	case HWC2_FUNCTION_GET_COLOR_MODES:
		return (hwc2_function_pointer_t)z1_get_color_modes;
	case HWC2_FUNCTION_GET_DISPLAY_ATTRIBUTE:
		return (hwc2_function_pointer_t)z1_get_display_attribute;
	case HWC2_FUNCTION_GET_DISPLAY_CONFIGS:
		return (hwc2_function_pointer_t)z1_get_display_configs;
	case HWC2_FUNCTION_GET_DISPLAY_NAME:
		return (hwc2_function_pointer_t)z1_get_display_name;
	case HWC2_FUNCTION_GET_DISPLAY_REQUESTS:
		return (hwc2_function_pointer_t)z1_get_display_requests;
	case HWC2_FUNCTION_GET_DISPLAY_TYPE:
		return (hwc2_function_pointer_t)z1_get_display_type;
	case HWC2_FUNCTION_GET_DOZE_SUPPORT:
		return (hwc2_function_pointer_t)z1_get_doze_support;
	case HWC2_FUNCTION_GET_HDR_CAPABILITIES:
		return (hwc2_function_pointer_t)z1_get_hdr_capabilities;
	case HWC2_FUNCTION_GET_MAX_VIRTUAL_DISPLAY_COUNT:
		return (hwc2_function_pointer_t)z1_get_max_virtual_display_count;
	case HWC2_FUNCTION_GET_RELEASE_FENCES:
		return (hwc2_function_pointer_t)z1_get_release_fences;
	case HWC2_FUNCTION_PRESENT_DISPLAY:
		return (hwc2_function_pointer_t)z1_present_display;
	case HWC2_FUNCTION_REGISTER_CALLBACK:
		return (hwc2_function_pointer_t)z1_register_callback;
	case HWC2_FUNCTION_SET_ACTIVE_CONFIG:
		return (hwc2_function_pointer_t)z1_set_active_config;
	case HWC2_FUNCTION_SET_CLIENT_TARGET:
		return (hwc2_function_pointer_t)z1_set_client_target;
	case HWC2_FUNCTION_SET_COLOR_MODE:
		return (hwc2_function_pointer_t)z1_set_color_mode;
	case HWC2_FUNCTION_SET_COLOR_TRANSFORM:
		return (hwc2_function_pointer_t)z1_set_color_transform;
	case HWC2_FUNCTION_SET_CURSOR_POSITION:
		return (hwc2_function_pointer_t)z1_set_cursor_position;
	case HWC2_FUNCTION_SET_LAYER_BLEND_MODE:
		return (hwc2_function_pointer_t)z1_set_layer_blend_mode;
	case HWC2_FUNCTION_SET_LAYER_BUFFER:
		return (hwc2_function_pointer_t)z1_set_layer_buffer;
	case HWC2_FUNCTION_SET_LAYER_COLOR:
		return (hwc2_function_pointer_t)z1_set_layer_color;
	case HWC2_FUNCTION_SET_LAYER_COMPOSITION_TYPE:
		return (hwc2_function_pointer_t)z1_set_layer_composition_type;
	case HWC2_FUNCTION_SET_LAYER_DATASPACE:
		return (hwc2_function_pointer_t)z1_set_layer_dataspace;
	case HWC2_FUNCTION_SET_LAYER_DISPLAY_FRAME:
		return (hwc2_function_pointer_t)z1_set_layer_display_frame;
	case HWC2_FUNCTION_SET_LAYER_PLANE_ALPHA:
		return (hwc2_function_pointer_t)z1_set_layer_plane_alpha;
	case HWC2_FUNCTION_SET_LAYER_SIDEBAND_STREAM:
		return (hwc2_function_pointer_t)z1_set_layer_sidestream;
	case HWC2_FUNCTION_SET_LAYER_SOURCE_CROP:
		return (hwc2_function_pointer_t)z1_set_layer_source_crop;
	case HWC2_FUNCTION_SET_LAYER_SURFACE_DAMAGE:
		return (hwc2_function_pointer_t)z1_set_layer_surface_damage;
	case HWC2_FUNCTION_SET_LAYER_TRANSFORM:
		return (hwc2_function_pointer_t)z1_set_layer_transform;
	case HWC2_FUNCTION_SET_LAYER_VISIBLE_REGION:
		return (hwc2_function_pointer_t)z1_set_layer_visible_region;
	case HWC2_FUNCTION_SET_LAYER_Z_ORDER:
		return (hwc2_function_pointer_t)z1_set_layer_z;
	case HWC2_FUNCTION_SET_OUTPUT_BUFFER:
		return (hwc2_function_pointer_t)z1_set_output_buffer;
	case HWC2_FUNCTION_SET_POWER_MODE:
		return (hwc2_function_pointer_t)z1_set_power_mode;
	case HWC2_FUNCTION_SET_VSYNC_ENABLED:
		return (hwc2_function_pointer_t)z1_set_vsync_enabled;
	case HWC2_FUNCTION_VALIDATE_DISPLAY:
		return (hwc2_function_pointer_t)z1_validate_display;
	default:
		/* HWC2 2.2+ descriptors (float colour, per-frame metadata,
		 * readback, render intents).  The device's composer is 2.1 and
		 * never asks for them. */
		if (descriptor >= HWC2_FUNCTION_SET_LAYER_FLOAT_COLOR)
			return nullptr;
		klogf(0, "z1hwc2: getFunction(%d): not implemented\n",
		      descriptor);
		return nullptr;
	}
}

/* ----------------------------------------------------------------- module --- */

static int z1_close(hw_device_t *dev)
{
	z1_hwc2 *h = reinterpret_cast<z1_hwc2 *>(dev);

	klogf(1, "z1hwc2: close (frames=%" PRIu64 " present_ok=%" PRIu64
	      " commit_fail=%" PRIu64 " copy_bytes=%" PRIu64
	      " acquire_wait_fail=%" PRIu64 " kms_wait_fail=%" PRIu64 ")\n",
	      h->frames, h->present_ok, h->commit_fail, h->copy_bytes,
	      h->acquire_wait_fail, h->kms_wait_fail);
	h->vsync_on = false;	/* let a blocked WAIT_VBLANK wake up first */
	h->vsync_stop = true;
	if (h->vsync_started) {
		pthread_join(h->vsync_thread, nullptr);
		h->vsync_started = false;
	}
	if (h->commit_fence >= 0) {
		(void)complete_commit(h, 1000);
		if (h->commit_fence >= 0)
			close(h->commit_fence);
	}
	/* RmFB/DRM close retain kernel references as required; never forge a
	 * successful fence when closing after a failed or stalled commit. */
	for (const auto &fb : h->submitted_release) {
		if (fb.first)
			drmModeRmFB(h->drm_fd, fb.first);
		if (fb.second)
			drmCloseBufferHandle(h->drm_fd, fb.second);
	}
	for (std::map<hwc2_layer_t, z1_layer>::iterator it = h->layers.begin();
	     it != h->layers.end(); ++it) {
		if (it->second.fb.fb_id)
			fb_forget(h, &it->second.fb);
		for (int i = 0; i < 2; i++)
			dumb_forget(h, &it->second.staging[i]);
		if (it->second.acquire_fence >= 0)
			close(it->second.acquire_fence);
	}
	if (h->client_fb.fb_id)
		fb_forget(h, &h->client_fb);
	if (h->client_acquire_fence >= 0)
		close(h->client_acquire_fence);
	for (size_t i = 0; i < h->pending_release.size(); i++) {
		if (h->pending_release[i].first)
			drmModeRmFB(h->drm_fd, h->pending_release[i].first);
		if (h->pending_release[i].second)
			drmCloseBufferHandle(h->drm_fd, h->pending_release[i].second);
	}
	for (int i = 0; i < 2; i++) {
		if (h->shadow[i].map && h->shadow[i].map != MAP_FAILED)
			munmap(h->shadow[i].map, h->shadow[i].size);
		if (h->shadow[i].fb_id)
			drmModeRmFB(h->drm_fd, h->shadow[i].fb_id);
		if (h->shadow[i].handle) {
			struct drm_mode_destroy_dumb destroy;

			memset(&destroy, 0, sizeof(destroy));
			destroy.handle = h->shadow[i].handle;
			ioctl(h->drm_fd, DRM_IOCTL_MODE_DESTROY_DUMB, &destroy);
		}
	}
	for (std::map<hwc2_layer_t, z1_layer>::iterator it = h->layers.begin();
	     it != h->layers.end(); ++it)
		if (it->second.release_fence >= 0)
			close(it->second.release_fence);
	if (h->mode_blob)
		drmModeDestroyPropertyBlob(h->drm_fd, h->mode_blob);
	if (h->drm_fd >= 0)
		close(h->drm_fd);
	delete h;
	return 0;
}

static int z1_open(const hw_module_t *module, const char *name,
		   hw_device_t **device)
{
	z1_hwc2 *h;

	klogf(1, "z1hwc2: open(%s) version %s\n", name ? name : "(null)",
	      Z1_HWC_VERSION);

	if (!name || strcmp(name, HWC_HARDWARE_COMPOSER)) {
		klogf(0, "z1hwc2: invalid module name %s\n",
		      name ? name : "(null)");
		return -EINVAL;
	}

	h = new z1_hwc2();
	if (!h)
		return -ENOMEM;
	h->drm_fd = -1;
	h->client_expected = true;
	h->commit_fence = -1;
	h->client_acquire_fence = -1;
	h->client_copy_slot = 0;
	h->next_layer_id = 1;
	h->powered_on = true;
	h->opened_ms = now_ms();
	/* Cache the initial level in case the light HAL clears it before OFF. */
	(void)z1_backlight_read(Z1_BACKLIGHT_PATH, &h->backlight_saved);
	h->mode_force_client = 0;

	h->common.tag = HARDWARE_DEVICE_TAG;
	h->common.version = HWC_DEVICE_API_VERSION_2_0;
	h->common.module = const_cast<hw_module_t *>(module);
	h->common.close = z1_close;
	h->getCapabilities = z1_get_capabilities;
	h->getFunction = z1_get_function;

	g_verbose = prop_int("debug.z1.hwc.verbose", 1);

	if (drm_open(h) < 0) {
		if (h->drm_fd >= 0)
			close(h->drm_fd);
		delete h;
		return -ENODEV;
	}

	vsync_init(h);

	*device = &h->common;
	return 0;
}

static struct hw_module_methods_t z1_module_methods = {
	.open = z1_open,
};

hw_module_t HAL_MODULE_INFO_SYM = {
	.tag = HARDWARE_MODULE_TAG,
	.module_api_version = HARDWARE_MODULE_API_VERSION(2, 1),
	.hal_api_version = 0,
	.id = HWC_HARDWARE_MODULE_ID,
	.name = "z1 HWC2 (mediatek-drm)",
	.author = "z1",
	.methods = &z1_module_methods,
	.dso = nullptr,
	.reserved = {0},
};
