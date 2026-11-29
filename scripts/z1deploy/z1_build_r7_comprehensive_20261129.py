#!/usr/bin/env python3
"""Assemble and verify the unified Z1 R7 boot.img and system.img (2026-11-29).

Integrates:
  - Kernel + DTB (fork_linux commit 4d00f1dc8: battery/OAM/RTC-FG/charger/AUXADC,
    MMC mtk-sd.c DMA fix, mt6323 speaker PGA Stock 0x5514 / Boost 0x7714,
    CPU high-OPP 1.25V, plus board-verified PWM1 backlight / eMMC 25MHz /
    rdinit=/sbin/z1_charge_ui / mtk_sd.z1_disable_emmc_hsq=1 DT properties).
  - Audio stack: 11 stripped rebuilt audio .ko (boot ramdisk + /lib/modules),
    updated audio.primary.{mt6572,default}.so / libaudio.primary.default.so,
    z1_audio_route.sh (Headphone Volume 2), default_volume_tables.xml, and
    audio_policy_volumes.xml.
  - BT / WMT / Radio stack: 4 reproducibly built CONNSYS .ko modules, updated
    /bin/z1_linux7_radio_init.sh SHA gate, NDK r26d libbt-vendor.so (both boot
    staging + system), full feature-page tolerance libbluetooth.so, and
    close-guard android.hardware.bluetooth@1.0-impl.so.
  - UI & Frontend: signed/zipaligned Settings.apk (BT/Print/Sound/WifiDisplay
    null guards + Z1SpeakerVolumePreference summary sync) and SystemUI.apk
    (ShadowKeyDrawable ARGB_8888 fallback/null guard).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
REPO = SCRIPTS.parent
WORKSPACE = REPO.parent
sys.path.insert(0, str(SCRIPTS))

from z1_prepare_recovery_boot import (  # noqa: E402
    cpio,
    contents,
    dt_read,
    edit_rootfs,
    make_image,
    require,
    sha,
    split_boot,
)

BASE_BOOT_SHA = "55805c2445c1d1df397f705dd7e83ec3162983b10504262f7b318e48f65f4f80"
BASE_SYSTEM_SHA = "770ac115fde76a29f3a6fc420fde6949bd1e7b439d178314a71fb87b804b3e39"
ROLLBACK_BOOT_SHA = "e4f017cdfae3367471f2e628cb436b251b98c9415a68b900bfa201a872f5d536"
SCATTER_SHA = "379de109b1a207b8b37b827d947e411851926bd951203f572aef842215894976"
EXPECTED_VERMAGIC = "7.0.0-rc7-z1+ SMP mod_unload ARMv7 p2v8"
EXPECTED_CERT_SHA256 = "c8a2e9bccf597c2fb6dc66bee293fc13f2fc47ec77bc6b2b0d52c11f51192ab8"

DEFAULT_BASE_BOOT = (
    WORKSPACE
    / "bridge_backups/products/products_r7_charger_hwc_bt_cold_20261125_161743.OvsOMl3U/boot.img"
)
DEFAULT_ROLLBACK_BOOT = (
    WORKSPACE
    / "bridge_backups/products/products_r7_charger_hwc_bt_cold_20261125_161743.OvsOMl3U/rollback.boot.img"
)
DEFAULT_SCATTER = (
    WORKSPACE
    / "bridge_backups/products/products_r7_charger_hwc_bt_cold_20261125_161743.OvsOMl3U/MT6572_Z1_CHARGE_BOOT_ONLY_scatter.txt"
)
DEFAULT_BASE_SYSTEM = Path(
    "/media/lxj/1e749c56-0693-6644-a595-1b45353bc925/z1-archive/"
    "r7-cold-wmt-offline-20261125_165459-gW6GEUuj/system.img"
)
ARCHIVE_TOOLS_DIR = Path(
    "/media/lxj/1e749c56-0693-6644-a595-1b45353bc925/z1-archive"
)
JAVA_BIN = (
    ARCHIVE_TOOLS_DIR
    / "settings-fix-jre/usr/lib/jvm/java-17-openjdk-amd64/bin/java"
)
APKSIGNER_JAR = (
    ARCHIVE_TOOLS_DIR / "settings-fix-apksigner/usr/share/java/apksigner.jar"
)
ZIPALIGN_BIN = (
    ARCHIVE_TOOLS_DIR
    / "r7-speaker-ui.s0sI7K/tools/usr/lib/android-sdk/build-tools/debian/zipalign"
)
ZIPALIGN_LD = ":".join([
    str(ARCHIVE_TOOLS_DIR / "r7-speaker-ui.s0sI7K/tools/usr/lib"),
    str(ARCHIVE_TOOLS_DIR / "r7-speaker-ui.s0sI7K/tools/usr/lib/x86_64-linux-gnu/android"),
    str(ARCHIVE_TOOLS_DIR / "r7-speaker-ui.s0sI7K/tools/usr/lib/android-sdk/build-tools/debian"),
])


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def run_cmd(cmd, **kwargs) -> str:
    res = subprocess.run(cmd, text=True, capture_output=True, check=False, **kwargs)
    if res.returncode != 0:
        raise RuntimeError(
            f"Command failed ({res.returncode}): {cmd}\nstdout:\n{res.stdout}\nstderr:\n{res.stderr}"
        )
    return res.stdout


def debugfs_exec(image: Path, instruction: str, cwd: Path, write: bool = False) -> str:
    cmd = ["debugfs", *(["-w"] if write else []), "-R", instruction, str(image)]
    return run_cmd(cmd, cwd=cwd)


def verify_apk(apk_path: Path) -> None:
    env = dict(os.environ, LD_LIBRARY_PATH=ZIPALIGN_LD)
    run_cmd([str(ZIPALIGN_BIN), "-c", "4", str(apk_path)], env=env)
    out = run_cmd([
        str(JAVA_BIN),
        "-jar",
        str(APKSIGNER_JAR),
        "verify",
        "--print-certs",
        str(apk_path),
    ])
    require(
        EXPECTED_CERT_SHA256 in out,
        f"{apk_path} signer certificate mismatch:\n{out}",
    )


def verify_ko(ko_path: Path, expected_depends: str | None = None) -> None:
    vermagic = run_cmd(["modinfo", "-F", "vermagic", str(ko_path)]).strip()
    require(
        vermagic == EXPECTED_VERMAGIC,
        f"{ko_path.name} vermagic mismatch: {vermagic!r}",
    )
    if expected_depends is not None:
        deps = run_cmd(["modinfo", "-F", "depends", str(ko_path)]).strip()
        require(
            deps == expected_depends,
            f"{ko_path.name} depends mismatch: expected={expected_depends!r} actual={deps!r}",
        )


def build_boot(
    base_boot: Path,
    zimage_path: Path,
    tree_dtb_path: Path,
    audio_ko_dir: Path,
    audio_hal: Path,
    bt_vendor: Path,
    work: Path,
) -> tuple[bytes, dict]:
    raw = base_boot.read_bytes()
    require(sha(raw) == BASE_BOOT_SHA, "base boot.img SHA mismatch")
    header, kh, _, base_dtb, base_rootfs = split_boot(raw)

    base_dtb_file = work / "base.dtb"
    base_dtb_file.write_bytes(base_dtb)
    base_bootargs = dt_read(base_dtb_file, "/chosen", "bootargs", "s")
    require("rdinit=/sbin/z1_charge_ui" in base_bootargs, "missing charger rdinit")
    require("mtk_sd.z1_disable_emmc_hsq=1" in base_bootargs, "missing hsq disable")

    zimage = zimage_path.read_bytes()
    require(
        sha((audio_ko_dir / "snd-soc-mt6323.ko").read_bytes()) != "",
        "missing snd-soc-mt6323.ko",
    )
    replacements = {
        "z1_snd-soc-mt6323.ko": (audio_ko_dir / "snd-soc-mt6323.ko").read_bytes(),
        "z1_mt6572-afe-pcm.ko": (audio_ko_dir / "mt6572-afe-pcm.ko").read_bytes(),
        "z1_audio.primary.mt6572.so": audio_hal.read_bytes(),
        "z1_libbt-vendor.so": bt_vendor.read_bytes(),
    }
    updated_rootfs = edit_rootfs(base_rootfs, replacements)

    dtb_path = work / "unified.dtb"
    dtb_path.write_bytes(tree_dtb_path.read_bytes())

    # Apply the board-verified runtime DTB overrides on top of the new fork_linux DTB
    # so we keep battery OAM/RTC-FG/boot-ocv/batsns/OPP=1.25V AND keep backlight/eMMC25/bootargs.
    run_cmd(["fdtput", "-t", "s", str(dtb_path), "/chosen", "bootargs", base_bootargs])
    run_cmd([
        "fdtput", "-t", "s", str(dtb_path), "/soc/pwm@11008000",
        "compatible", "z1,mt6572-lk-pwm1-backlight",
    ])
    run_cmd(["fdtput", "-t", "s", str(dtb_path), "/soc/pwm@11008000", "status", "okay"])
    run_cmd([
        "fdtput", "-t", "s", str(dtb_path), "/soc/pwrap@1000f000/mt6323/leds",
        "status", "disabled",
    ])
    run_cmd([
        "fdtput", "-t", "x", str(dtb_path), "/soc/mmc@11120000",
        "max-frequency", "17d7840",
    ])

    start = int(dt_read(dtb_path, "/chosen", "linux,initrd-start"), 16)
    require(start == 0x84100000, f"unexpected initrd start: {start:#x}")
    new_end = start + len(updated_rootfs) - 512
    run_cmd([
        "fdtput", "-t", "x", str(dtb_path), "/chosen",
        "linux,initrd-end", f"{new_end:x}",
    ])
    require(
        int(dt_read(dtb_path, "/chosen", "linux,initrd-end"), 16) == new_end,
        "initrd-end readback mismatch",
    )
    require(
        dt_read(dtb_path, "/battery", "compatible", "s").split() == ["jbo,z1-adc-battery", "adc-battery"],
        "missing jbo,z1-adc-battery in DTB",
    )
    require(
        int(dt_read(dtb_path, "/battery_data", "charge-full-design-microamp-hours"), 16) == 800000,
        "unexpected battery Qmax in DTB",
    )
    require(
        dt_read(dtb_path, "/soc/pwm@11008000", "status", "s") == "okay",
        "backlight PWM1 not okay",
    )
    require(
        int(dt_read(dtb_path, "/soc/mmc@11120000", "max-frequency"), 16) == 25000000,
        "eMMC max-frequency != 25MHz",
    )

    updated_dtb = dtb_path.read_bytes()
    image = make_image(header, kh, zimage, updated_dtb, updated_rootfs)
    _, _, k2, d2, rd2 = split_boot(image)
    require(k2 == zimage and d2 == updated_dtb and rd2 == updated_rootfs, "boot readback mismatch")

    orig_entries = contents(*cpio(base_rootfs))
    new_entries = contents(*cpio(rd2))
    require(
        new_entries == (orig_entries | replacements),
        "unexpected ramdisk entry difference",
    )
    info = {
        "boot_bytes": len(image),
        "boot_max_bytes": 6 * 1024 * 1024,
        "headroom_bytes": 6 * 1024 * 1024 - len(image),
        "boot_sha256": sha(image),
        "zimage_bytes": len(zimage),
        "zimage_sha256": sha(zimage),
        "dtb_bytes": len(updated_dtb),
        "dtb_sha256": sha(updated_dtb),
        "rootfs_bytes": len(updated_rootfs),
        "initrd_end": f"0x{new_end:08x}",
        "ramdisk_replacements": {k: sha(v) for k, v in replacements.items()},
    }
    return image, info


def install_to_system(
    image: Path,
    src_path: Path,
    target: str,
    mode: str,
    selinux: str,
    work: Path,
) -> dict:
    # Verify source exists & check existing file metadata before replacing
    st_before = debugfs_exec(image, f"stat {target}", work)
    require("Type: regular" in st_before, f"{target} is not a regular file in base system")
    debugfs_exec(image, f"rm {target}", work, write=True)

    staging = work / "sys_payload"
    shutil.copyfile(src_path, staging)
    label_file = work / "selinux_label"
    label_file.write_bytes(selinux.encode())

    for cmd in (
        f"write {staging.name} {target}",
        f"sif {target} mode 0100{mode[1:]}",
        f"sif {target} uid 0",
        f"sif {target} gid 0",
        f"ea_set -f {label_file.name} {target} security.selinux",
    ):
        debugfs_exec(image, cmd, work, write=True)

    st_after = debugfs_exec(image, f"stat {target}", work)
    require(
        re.search(r"Type:\s+regular\s+Mode:\s+" + re.escape(mode), st_after)
        and re.search(r"User:\s+0\s+Group:\s+0(?:\s|$)", st_after)
        and f'"{selinux}' in st_after,
        f"metadata mismatch on {target}:\n{st_after}",
    )
    rb = work / "readback_file"
    if rb.exists():
        rb.unlink()
    debugfs_exec(image, f"dump {target} {rb.name}", work)
    expected_bytes = src_path.read_bytes()
    actual_bytes = rb.read_bytes()
    require(actual_bytes == expected_bytes, f"content readback mismatch on {target}")
    rb.unlink()
    staging.unlink()
    return {
        "path": target,
        "bytes": len(actual_bytes),
        "sha256": sha(actual_bytes),
        "mode": mode,
        "selinux": selinux,
    }


def write_and_verify_sha256sums(target_dir: Path) -> None:
    all_files = sorted(
        p for p in target_dir.rglob("*") if p.is_file() and p.name != "SHA256SUMS"
    )
    (target_dir / "SHA256SUMS").write_text(
        "".join(f"{file_sha256(p)}  {p.relative_to(target_dir)}\n" for p in all_files)
    )
    run_cmd(["sha256sum", "-c", "SHA256SUMS"], cwd=target_dir)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=WORKSPACE / "out/r7_comprehensive_20261129",
    )
    parser.add_argument(
        "--archive",
        type=Path,
        default=WORKSPACE / "bridge_backups/products/products_r7_comprehensive_20261129",
    )
    parser.add_argument(
        "--system-dir",
        type=Path,
        default=ARCHIVE_TOOLS_DIR / "r7-comprehensive-20261129",
    )
    args = parser.parse_args()

    out_dir = args.output.resolve()
    arch_dir = args.archive.resolve()
    sys_dir = args.system_dir.resolve()
    require(not out_dir.exists(), f"refusing to overwrite existing output: {out_dir}")
    require(not arch_dir.exists(), f"refusing to overwrite existing archive: {arch_dir}")
    require(not sys_dir.exists(), f"refusing to overwrite existing system package dir: {sys_dir}")
    require(sys_dir.parent.is_dir(), f"missing system archive parent dir: {sys_dir.parent}")

    # Pinned input paths
    zimage_path = WORKSPACE / "fork_linux/arch/arm/boot/zImage"
    dtb_path = WORKSPACE / "fork_linux/arch/arm/boot/dts/mediatek/mt6572-z1.dtb"
    audio_ko_dir = Path("/tmp/z1_audio_ko")
    audio_hal = REPO / "scripts/r5g_audio/libaudio.primary.z1.so"
    audio_route = REPO / "scripts/r8_audio/z1_audio_route.sh"
    vol_tables = REPO / "scripts/r5g_audio/default_volume_tables.xml"
    vol_policy = REPO / "scripts/r5g_audio/audio_policy_volumes.xml"
    bt_fix_dir = WORKSPACE / "bridge_backups/products/products_bt_wmt_mmc_fix_20261129"
    bt_vendor = bt_fix_dir / "vendor/libbt-vendor.so"
    bt_libbluetooth = bt_fix_dir / "binary_audit/libbluetooth.features.so"
    bt_impl = bt_fix_dir / "binary_audit/bluetooth-impl.close.so"
    radio_init = bt_fix_dir / "z1_linux7_radio_init.sh"
    wireless_dir = Path("/tmp/z1_wireless_recheck")
    settings_apk = Path("/tmp/z1_apk_build/Settings.apk")
    systemui_apk = Path("/tmp/z1_apk_build/SystemUI.apk")

    require(file_sha256(DEFAULT_BASE_BOOT) == BASE_BOOT_SHA, "base boot SHA mismatch")
    require(file_sha256(DEFAULT_ROLLBACK_BOOT) == ROLLBACK_BOOT_SHA, "rollback boot SHA mismatch")
    require(file_sha256(DEFAULT_SCATTER) == SCATTER_SHA, "scatter SHA mismatch")
    require(file_sha256(DEFAULT_BASE_SYSTEM) == BASE_SYSTEM_SHA, "base system SHA mismatch")

    audio_mods = [
        ("soundcore.ko", ""),
        ("snd.ko", "soundcore"),
        ("snd-timer.ko", "snd"),
        ("snd-pcm.ko", "snd,snd-timer"),
        ("snd-soc-core.ko", "snd-pcm,snd"),
        ("snd-soc-mtk-common.ko", "snd-soc-core,snd-pcm"),
        ("snd-soc-mt6323.ko", "snd-soc-core,snd"),
        ("snd-soc-simple-amplifier.ko", "snd-soc-core"),
        ("mt6323-accdet.ko", "snd-soc-core,snd"),
        ("mt6572-afe-pcm.ko", "snd-pcm,snd-soc-core"),
        ("mt6572-mt6323.ko", "snd-soc-core,mt6323-accdet,snd-soc-mtk-common"),
    ]
    for name, deps in audio_mods:
        verify_ko(audio_ko_dir / name, deps)

    wireless_mods = [
        ("mtk_btif_drv.ko", ""),
        ("mtk_stp_wmt_soc.ko", "mtk_btif_drv"),
        ("mtk_stp_bt_soc.ko", "mtk_stp_wmt_soc"),
        ("mtk_wmt_wifi_soc.ko", "mtk_stp_wmt_soc"),
    ]
    for name, deps in wireless_mods:
        verify_ko(wireless_dir / name, deps)

    verify_apk(settings_apk)
    verify_apk(systemui_apk)

    with tempfile.TemporaryDirectory(prefix="z1-r7-unified-", dir=str(sys_dir.parent)) as td:
        work = Path(td)
        boot_bytes, boot_info = build_boot(
            DEFAULT_BASE_BOOT, zimage_path, dtb_path,
            audio_ko_dir, audio_hal, bt_vendor, work,
        )

        # Save unified DTB copy too
        unified_dtb_bytes = split_boot(boot_bytes)[3]

        sys_img = work / "system.img"
        run_cmd(["cp", "--sparse=always", str(DEFAULT_BASE_SYSTEM), str(sys_img)])

        replacements = [
            (settings_apk, "/priv-app/Settings/Settings.apk", "0644", "u:object_r:system_file:s0"),
            (systemui_apk, "/priv-app/SystemUI/SystemUI.apk", "0644", "u:object_r:system_file:s0"),
            (audio_hal, "/vendor/lib/hw/audio.primary.mt6572.so", "0644", "u:object_r:vendor_file:s0"),
            (audio_hal, "/vendor/lib/hw/audio.primary.default.so", "0644", "u:object_r:vendor_file:s0"),
            (audio_hal, "/vendor/lib/libaudio.primary.default.so", "0644", "u:object_r:vendor_file:s0"),
            (audio_route, "/vendor/bin/z1_audio_route.sh", "0755", "u:object_r:vendor_file:s0"),
            (vol_tables, "/vendor/etc/default_volume_tables.xml", "0644", "u:object_r:vendor_configs_file:s0"),
            (vol_policy, "/vendor/etc/audio_policy_volumes.xml", "0644", "u:object_r:vendor_configs_file:s0"),
            (bt_vendor, "/vendor/lib/libbt-vendor.so", "0644", "u:object_r:vendor_file:s0"),
            (bt_libbluetooth, "/lib/libbluetooth.so", "0644", "u:object_r:system_file:s0"),
            (bt_impl, "/vendor/lib/hw/android.hardware.bluetooth@1.0-impl.so", "0644", "u:object_r:vendor_file:s0"),
            (radio_init, "/bin/z1_linux7_radio_init.sh", "0755", "u:object_r:system_file:s0"),
        ]
        for mod_name, _ in audio_mods:
            replacements.append(
                (audio_ko_dir / mod_name, f"/lib/modules/{mod_name}", "0644", "u:object_r:system_file:s0")
            )
        for mod_name, _ in wireless_mods:
            replacements.append(
                (wireless_dir / mod_name, f"/lib/modules/z1-radio/{mod_name}", "0644", "u:object_r:system_file:s0")
            )

        sys_records = []
        for src, dst, mode, label in replacements:
            sys_records.append(install_to_system(sys_img, src, dst, mode, label, work))

        # Re-read APKs from final system.img and re-verify zipalign + signature!
        for apk_target in ("/priv-app/Settings/Settings.apk", "/priv-app/SystemUI/SystemUI.apk"):
            dump_apk = work / Path(apk_target).name
            debugfs_exec(sys_img, f"dump {apk_target} {dump_apk.name}", work)
            verify_apk(dump_apk)
            dump_apk.unlink()

        e2fsck_out = run_cmd(["e2fsck", "-fn", str(sys_img)])

        sys_bytes = sys_img.stat().st_size
        sys_sha = file_sha256(sys_img)

        out_dir.mkdir(parents=True)
        (out_dir / "boot.img").write_bytes(boot_bytes)
        shutil.copyfile(DEFAULT_ROLLBACK_BOOT, out_dir / "rollback.boot.img")
        shutil.copyfile(DEFAULT_SCATTER, out_dir / "MT6572_Z1_CHARGE_BOOT_ONLY_scatter.txt")
        shutil.copy2(zimage_path, out_dir / "zImage")
        (out_dir / "mt6572-z1-unified.dtb").write_bytes(unified_dtb_bytes)

        sub_ko = out_dir / "modules"
        sub_ko.mkdir()
        for mod_name, _ in audio_mods:
            shutil.copy2(audio_ko_dir / mod_name, sub_ko / mod_name)
        for mod_name, _ in wireless_mods:
            shutil.copy2(wireless_dir / mod_name, sub_ko / mod_name)

        sub_us = out_dir / "userspace"
        sub_us.mkdir()
        for src in (
            settings_apk, systemui_apk, audio_hal, audio_route, vol_tables,
            vol_policy, bt_vendor, bt_libbluetooth, bt_impl, radio_init,
        ):
            shutil.copy2(src, sub_us / src.name)

        (out_dir / "e2fsck.log").write_text(e2fsck_out)
        summary = {
            "base_boot_sha256": BASE_BOOT_SHA,
            "base_system_sha256": BASE_SYSTEM_SHA,
            "fork_linux_head": run_cmd(["git", "-C", str(WORKSPACE / "fork_linux"), "rev-parse", "HEAD"]).strip(),
            "z1a9_gpt_head": run_cmd(["git", "-C", str(REPO), "rev-parse", "HEAD"]).strip(),
            "output_dir": str(out_dir),
            "archive_dir": str(arch_dir),
            "system_package_dir": str(sys_dir),
            "boot": boot_info,
            "system": {
                "path": str(sys_dir / "system.img"),
                "bytes": sys_bytes,
                "sha256": sys_sha,
                "e2fsck": "clean (rc=0)",
                "replacements": sys_records,
            },
        }
        (out_dir / "manifest.json").write_text(json.dumps(summary, indent=2) + "\n")

        # Write root SHA256SUMS cleanly and verify readback in out/ + bridge_backups/products/
        write_and_verify_sha256sums(out_dir)
        shutil.copytree(out_dir, arch_dir)
        run_cmd(["sha256sum", "-c", "SHA256SUMS"], cwd=arch_dir)

        # Full self-contained package (including 900MiB system.img) lives on /dev/sda1 z1-archive
        shutil.copytree(out_dir, sys_dir)
        shutil.move(str(sys_img), str(sys_dir / "system.img"))
        write_and_verify_sha256sums(sys_dir)

    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
