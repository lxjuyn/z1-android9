"""Exercise installer shell semantics with the archived Android mksh, under QEMU.

External utilities are shell stubs; APK reconstruction remains covered by the
separate real-file tests. No device, mount, or system-image writes are performed.
"""
import hashlib
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
INSTALLER = HERE / "install_sound_fix.sh"
MKSH_SHA256 = "77fe8e17219ddd2b8387df84fdede19b30ecf705491a47b66224cb57782d6fe8"
OLD = "a9f8d0c286bf0ca40928ff4c42adeed238099da71aaa3b3cc6898b5035f3bda4"


class AndroidMkshInstallerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qemu = shutil.which(os.environ.get("QEMU_ARM", "qemu-arm"))
        cls.android_root = Path(os.environ.get(
            "Z1_ANDROID_MKSH_ROOT",
            str(ROOT / "out/z1_recovery_20261112_233945/android_shell_check/root"),
        ))
        cls.shell = cls.android_root / "system/bin/sh"
        if not cls.qemu or not cls.shell.is_file():
            raise unittest.SkipTest("archived Android mksh root and qemu-arm required")
        if hashlib.sha256(cls.shell.read_bytes()).hexdigest() != MKSH_SHA256:
            raise AssertionError("Android mksh fixture differs from the R7 system shell")
        cls.helpers = INSTALLER.read_text().split("\nold=", 1)[0]

    def run_shell(self, code):
        with tempfile.TemporaryDirectory(prefix="z1-mksh-") as tmp:
            env = dict(os.environ, TMPDIR=tmp)
            return subprocess.run(
                [self.qemu, "-L", str(self.android_root), str(self.shell), "-c", code],
                env=env, text=True, capture_output=True, timeout=15,
            )

    def test_hash_alias_does_not_shadow_file_sha256(self):
        code = self.helpers + f"""
alias hash
sha256sum() {{ printf '%s  fixture\\n' '{OLD}'; }}
digest=parent
actual=$(file_sha256 fixture)
printf 'actual=%s parent=%s\\n' "$actual" "$digest"
"""
        result = self.run_shell(code)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("alias -t", result.stdout)
        self.assertIn(f"actual={OLD} parent=parent", result.stdout)

    def status(self, sha_body):
        with tempfile.TemporaryDirectory(prefix="z1-status-") as tmp:
            apk = Path(tmp) / "Settings.apk"
            apk.write_bytes(b"shell-semantics fixture")
            code = f"""
sha256sum() {{ {sha_body}; }}
id() {{ printf '0\\n'; }}
stat() {{ printf '0:0:644\\n'; }}
ls() {{ printf 'u:object_r:system_file:s0 fixture\\n'; }}
set -- status unused {shlex.quote(str(apk))}
. {shlex.quote(str(INSTALLER))}
"""
            return self.run_shell(code)

    def test_status_reports_hash_and_label_under_mksh(self):
        result = self.status(f"printf '%s  fixture\\n' '{OLD}'")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"sha={OLD} metadata=0:0:644 label=u:object_r:system_file:s0", result.stdout)

    def test_status_rejects_hash_failure_and_malformed_output(self):
        for body in ("return 9", "printf 'bad-hash  fixture\\n'"):
            with self.subTest(body=body):
                result = self.status(body)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("cannot hash live APK", result.stderr)
                self.assertNotIn("Z1_SOUND_FIX_STATUS", result.stdout)

    def test_space_heredoc_boundary_and_caller_variables(self):
        for available, succeeds in ((52628, False), (52629, True)):
            with self.subTest(available=available):
                code = self.helpers + f"""
df() {{ printf 'Filesystem 1024-blocks Used Available Capacity Mounted on\\nfixture 999999 0 {available} 0%% /\\n'; }}
required_kib=52629
source=unchanged
space fixture "$required_kib"
printf 'required_kib=%s source=%s available=%s\\n' "$required_kib" "$source" "$available"
"""
                result = self.run_shell(code)
                if succeeds:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("required_kib=52629 source=unchanged available=52629", result.stdout)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("insufficient free KiB", result.stderr)


if __name__ == "__main__":
    unittest.main()
