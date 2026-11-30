"""Exercise the real PCM probe using substituted device syscalls, without audio."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'z1a9_gpt/scripts/audio_runtime_probe/pcm_step.c'

HARNESS = r'''
#include <assert.h>
#include <stdarg.h>
#include <fcntl.h>
#include <string.h>
#include <errno.h>
#include <sys/ioctl.h>
#include <sound/asound.h>
#include <stdlib.h>
#include <unistd.h>
static int calls, opens, closes;
static int fail_at;
static int fake_open(const char *path, int flags, ...) {
 (void)flags;
 if (!strcmp(path, "/dev/kmsg")) { errno = EACCES; return -1; }
 assert(!strcmp(path, "/dev/snd/pcmC0D0p")); ++opens; return 7;
}
static int fake_close(int fd) { assert(fd == 7); ++closes; return 0; }
static int fake_ioctl(int fd, unsigned long request, ...) {
 assert(fd == 7);
 const unsigned long requests[] = {SNDRV_PCM_IOCTL_HW_PARAMS, SNDRV_PCM_IOCTL_SW_PARAMS,
 SNDRV_PCM_IOCTL_PREPARE, SNDRV_PCM_IOCTL_WRITEI_FRAMES, SNDRV_PCM_IOCTL_START, SNDRV_PCM_IOCTL_DROP};
 assert(calls < 6 && request == requests[calls]); ++calls;
 if (calls == fail_at) { errno = EIO; return -1; }
 va_list ap; va_start(ap, request); void *arg = va_arg(ap, void *); va_end(ap);
 if (calls == 1) {
  struct snd_pcm_hw_params *p = arg;
  assert(p->intervals[SNDRV_PCM_HW_PARAM_BUFFER_BYTES-SNDRV_PCM_HW_PARAM_FIRST_INTERVAL].max == 16384);
  assert(p->intervals[SNDRV_PCM_HW_PARAM_PERIOD_SIZE-SNDRV_PCM_HW_PARAM_FIRST_INTERVAL].min == 1024);
 }
 if (calls == 2) {
  struct snd_pcm_sw_params *s = arg;
  assert(s->start_threshold > 4096 && s->boundary > 4096);
 }
 if (calls == 4) {
  struct snd_xferi *t = arg;
  assert(t->frames == 1024);
  unsigned char *bytes = t->buf;
  for (int i=0;i<4096;++i) assert(bytes[i] == 0);
  t->result = getenv("SHORT_WRITE") ? 512 : 1024;
 }
 return 0;
}
#define open fake_open
#define close fake_close
#define ioctl fake_ioctl
#define main probe_main
#include "PRODUCTION_SOURCE"
#undef main
int main(int argc, char **argv) {
 if (getenv("FAIL_AT")) fail_at = atoi(getenv("FAIL_AT"));
 int rc = probe_main(argc, argv);
 assert(closes == opens);
 const char *expected = getenv("EXPECTED_CALLS");
 if (expected) assert(calls == atoi(expected));
 return rc;
}
'''


class PcmStepTests(unittest.TestCase):
    def test_stages_failures_and_arguments(self):
        import os
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            c = root / 'test.c'
            c.write_text(HARNESS.replace('PRODUCTION_SOURCE', str(SOURCE)))
            binary = root / 'test'
            subprocess.run(['cc', '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                            str(c), '-o', str(binary)], check=True)
            def run(args, calls, rc=0, **env):
                result = subprocess.run([str(binary), *args], capture_output=True, text=True,
                                        env={**os.environ, 'EXPECTED_CALLS': str(calls), **env})
                self.assertEqual(result.returncode, rc, result.stderr)
                if rc != 2:
                    self.assertIn('step=CLOSE phase=AFTER', result.stderr)
                return result.stderr
            text = run([], 0)
            self.assertNotIn('step=HW_PARAMS', text)
            for calls, stage in enumerate(['open','hw','sw','prepare','write','start','stop']):
                text = run(['--stage', stage], calls)
                self.assertIn('step=DONE phase=AFTER result=0', text)
            for fail in range(1, 7):
                text = run(['--stage','stop'], fail, 1, FAIL_AT=str(fail))
                self.assertIn('phase=ERROR result=-1 errno=5', text)
            text = run(['--stage','stop'], 4, 1, SHORT_WRITE='1')
            self.assertNotIn('step=START', text)
            for args in [['--stage','bad'], ['--card','-1'], ['--device','256'], ['--stage'], ['oops']]:
                run(args, 0, 2)


if __name__ == '__main__':
    unittest.main()
