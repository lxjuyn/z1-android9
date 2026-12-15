"""Exercise the release watcher's actual /proc parsing and boot property handshake."""
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def run_movie_test():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root/'sys').mkdir()
        (root/'sys/system_properties.h').write_text(r'''
#include <assert.h>
#define PROP_VALUE_MAX 92
static int frame, switches, mode;
static int __system_property_get(const char *name, char *buf) {
    const char *answer = "";
    if (!strcmp(name, "init.svc.bootanim")) answer="running";
    if (!strcmp(name, "service.bootanim.exit") && frame >= 6) answer = "1";
    return sprintf(buf, "%s", answer);
}
static int __system_property_set(const char *name, const char *value) {
    assert(!strcmp(value,"z1_art_overlay"));
    assert(!strcmp(name, switches ? "ctl.stop" : "ctl.start"));
    assert(mode && frame == (switches ? (mode==2 ? 6 : 4) : 2));
    switches++;
    return 0;
}
static int mock_clock(int clk, struct timespec *ts) {
    assert(clk==CLOCK_BOOTTIME);
    ts->tv_sec=100;
    ts->tv_nsec=0;
    return 0;
}
static void sample_frame(void) {
    FILE *fp=fopen("proc/123/stat","w");
    assert(fp);
    int age = frame < 2 ? 100 : ((mode && (mode==2 || frame < 4)) ? 101 : 20);
    fprintf(fp,"123 (dex2oat) R 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 %d 0 0\n",10000-age);
    fclose(fp);
}
static void mock_sleep(int n) { frame++; sample_frame(); }
#define clock_gettime mock_clock
#define sysconf(n) 100
#define usleep mock_sleep
#define main watcher
''')
        (root/'proc/123').mkdir(parents=True)
        (root/'dev').mkdir()
        for name in ('z1normal.zip','z1opt.zip'):
            (root/'dev'/name).write_text('mock')
        src = (HERE/'z1_art_watch.c').read_text().replace('"/dev/', '"dev/').replace('"/proc"', '"proc"')
        src += r'''
#undef main
int main(void) {
    for (mode=0;mode<3;mode++) {
        switches=frame=0;
        sample_frame();
        assert(watcher()==0);
        assert(switches==(mode==0 ? 0 : 2));
    }
}
'''
        subprocess.run(['cc','-Wall','-Werror','-D__ANDROID__','-I.', '-x','c','-', '-o','watch'],
                       input=src, text=True, cwd=root, check=True)
        subprocess.run(['./watch'],cwd=root,timeout=5,check=True)
