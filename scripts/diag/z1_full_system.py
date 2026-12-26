"""Build Z1 full system.img with USB audio (DAC), A2DP, OTG storage, BT modules,
USB host permissions, and Trime (RIME) Chinese+English IME replacing broken SogouWear.
"""
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile

BASE_SYSTEM_SHA = '4a5d3e1f668b5d061aef14b911a5c46939ba060b851569e5a8292b7efe6cc21e'

AUDIO_POLICY_XML = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<audioPolicyConfiguration version="1.0" xmlns:xi="http://www.w3.org/2001/XInclude">
    <globalConfiguration speaker_drc_enabled="false"/>
    <modules>
        <xi:include href="primary_audio_policy_configuration.xml"/>
        <xi:include href="a2dp_audio_policy_configuration.xml"/>
        <xi:include href="usb_audio_policy_configuration.xml"/>
        <xi:include href="r_submix_audio_policy_configuration.xml"/>
    </modules>
    <xi:include href="audio_policy_volumes.xml"/>
    <xi:include href="default_volume_tables.xml"/>
</audioPolicyConfiguration>
'''

A2DP_AUDIO_POLICY_XML = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<module name="a2dp" halVersion="2.0">
    <mixPorts>
        <mixPort name="a2dp output" role="source">
            <profile name="" format="AUDIO_FORMAT_PCM_16_BIT"
                     samplingRates="44100"
                     channelMasks="AUDIO_CHANNEL_OUT_STEREO"/>
        </mixPort>
    </mixPorts>
    <devicePorts>
        <devicePort tagName="BT A2DP Out" type="AUDIO_DEVICE_OUT_BLUETOOTH_A2DP" role="sink">
            <profile name="" format="AUDIO_FORMAT_PCM_16_BIT"
                     samplingRates="44100"
                     channelMasks="AUDIO_CHANNEL_OUT_STEREO"/>
        </devicePort>
        <devicePort tagName="BT A2DP Headphones" type="AUDIO_DEVICE_OUT_BLUETOOTH_A2DP_HEADPHONES" role="sink">
            <profile name="" format="AUDIO_FORMAT_PCM_16_BIT"
                     samplingRates="44100"
                     channelMasks="AUDIO_CHANNEL_OUT_STEREO"/>
        </devicePort>
        <devicePort tagName="BT A2DP Speaker" type="AUDIO_DEVICE_OUT_BLUETOOTH_A2DP_SPEAKER" role="sink">
            <profile name="" format="AUDIO_FORMAT_PCM_16_BIT"
                     samplingRates="44100"
                     channelMasks="AUDIO_CHANNEL_OUT_STEREO"/>
        </devicePort>
    </devicePorts>
    <routes>
        <route type="mix" sink="BT A2DP Out" sources="a2dp output"/>
        <route type="mix" sink="BT A2DP Headphones" sources="a2dp output"/>
        <route type="mix" sink="BT A2DP Speaker" sources="a2dp output"/>
    </routes>
</module>
'''

USB_AUDIO_POLICY_XML = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<module name="usb" halVersion="2.0">
    <mixPorts>
        <mixPort name="usb_accessory output" role="source">
            <profile name="" format="AUDIO_FORMAT_PCM_16_BIT"
                     samplingRates="44100"
                     channelMasks="AUDIO_CHANNEL_OUT_STEREO"/>
        </mixPort>
        <mixPort name="usb_device output" role="source"/>
        <mixPort name="usb_device input" role="sink"/>
    </mixPorts>
    <devicePorts>
        <devicePort tagName="USB Host Out" type="AUDIO_DEVICE_OUT_USB_ACCESSORY" role="sink">
            <profile name="" format="AUDIO_FORMAT_PCM_16_BIT"
                     samplingRates="44100"
                     channelMasks="AUDIO_CHANNEL_OUT_STEREO"/>
        </devicePort>
        <devicePort tagName="USB Device Out" type="AUDIO_DEVICE_OUT_USB_DEVICE" role="sink"/>
        <devicePort tagName="USB Headset Out" type="AUDIO_DEVICE_OUT_USB_HEADSET" role="sink"/>
        <devicePort tagName="USB Device In" type="AUDIO_DEVICE_IN_USB_DEVICE" role="source"/>
        <devicePort tagName="USB Headset In" type="AUDIO_DEVICE_IN_USB_HEADSET" role="source"/>
    </devicePorts>
    <routes>
        <route type="mix" sink="USB Host Out" sources="usb_accessory output"/>
        <route type="mix" sink="USB Device Out" sources="usb_device output"/>
        <route type="mix" sink="USB Headset Out" sources="usb_device output"/>
        <route type="mix" sink="usb_device input" sources="USB Device In,USB Headset In"/>
    </routes>
</module>
'''

USB_HOST_XML = '''<?xml version="1.0" encoding="utf-8"?>
<permissions>
    <feature name="android.hardware.usb.host" />
</permissions>
'''

USB_ACCESSORY_XML = '''<?xml version="1.0" encoding="utf-8"?>
<permissions>
    <feature name="android.hardware.usb.accessory" />
</permissions>
'''

USB_OTG_LOAD_SH = '''#!/system/bin/sh
log() { printf '<6>[z1otg] %s\\n' "$*" > /dev/kmsg 2>/dev/null || true; }
MODDIR=/system/lib/modules
for m in snd-hwdep.ko snd-rawmidi.ko snd-usbmidi-lib.ko snd-usb-audio.ko usb-storage.ko; do
    p="$MODDIR/$m"
    [ -f "$p" ] || { log "missing $p"; continue; }
    base="${m%.ko}"
    if grep -q "^${base//-/_} " /proc/modules 2>/dev/null; then
        log "already loaded $m"
        continue
    fi
    if insmod "$p" 2>/dev/null; then
        log "loaded $m"
    else
        log "failed $m"
    fi
done
# Optional BT profile modules (best effort)
for m in rfcomm.ko bnep.ko; do
    p="$MODDIR/$m"
    [ -f "$p" ] && insmod "$p" 2>/dev/null && log "loaded $m" || true
done
exit 0
'''

USB_OTG_RC = '''on post-fs-data
    exec_background u:r:init:s0 root root -- /system/bin/sh /system/bin/z1_usb_otg_load.sh
'''

IME_DEFAULT_SH = '''#!/system/bin/sh
# Android 9 ime operates on the foreground user. Provision Trime IME once.
target=com.osfans.trime/com.osfans.trime.ime.core.TrimeInputMethodService
stamp=/data/local/tmp/.z1_ime_trime_v1
[ ! -e "$stamp" ] || exit 0
note() { log -t z1ime "$*"; }
current() { settings --user 0 get secure default_input_method; }
select_ime() {
    [ "$(am get-current-user)" = 0 ] || return 1
    ime list -a -s | grep -Fxq "$target" || return 1
    ime enable "$target" >/dev/null || return 1
    ime list -s | grep -Fxq "$target" || return 1
    ime set "$target" >/dev/null || return 1
    [ "$(current)" = "$target" ]
}

for delay in 1 3 6 10 15; do
    sleep "$delay"
    if select_ime; then
        mkdir -m 700 "$stamp" || exit 1
        note "Trime IME set as default"
        exit 0
    fi
done
note "Trime IME unavailable, retry next boot"
exit 1
'''


def sha256_file(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def check(cond, msg):
    if not cond:
        raise ValueError(msg)


def main():
    root = Path(__file__).resolve().parents[3]
    base_sys = root / 'out/z1_ime_fm_20261226/system.img'
    dest = root / 'out/z1_full_20261226'
    out_sys = dest / 'system.img'
    trime_apk = dest / 'Trime.apk'
    kdir = root / 'fork_linux'
    los_lib = root / 'los14/system/lib'

    check(sha256_file(base_sys) == BASE_SYSTEM_SHA, 'base system.img sha mismatch')
    check(trime_apk.is_file(), 'missing Trime.apk')
    check((los_lib / 'hw/audio.usb.default.so').is_file(), 'missing audio.usb.default.so')
    check((los_lib / 'libalsautils.so').is_file(), 'missing libalsautils.so')

    shutil.copy2(base_sys, out_sys)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)

        def debug(command, write=False):
            res = subprocess.run(
                ['debugfs'] + (['-w'] if write else []) + ['-R', command, str(out_sys)],
                cwd=tmp, capture_output=True, check=True,
            )
            return res.stdout

        # Verify DT_NEEDED libs for audio.usb.default.so & libalsautils.so exist in system.img
        needed_check = ['liblog.so', 'libcutils.so', 'libtinyalsa.so', 'libaudioutils.so',
                        'libc++.so', 'libdl.so', 'libc.so', 'libm.so']
        for libname in needed_check:
            st = debug(f'stat /lib/{libname}').decode(errors='ignore')
            check('Type: regular' in st, f'missing needed lib /lib/{libname}')

        # Remove broken SogouWear to reclaim ~25 MB and avoid scan errors
        for rm_path in [
            '/app/SogouWear/lib/arm/libopus_v1.so',
            '/app/SogouWear/lib/arm/libSogouAgc_v1.so',
            '/app/SogouWear/lib/arm/libsogouime.so',
            '/app/SogouWear/lib/arm/libsogou_speex_nt_v01.so',
            '/app/SogouWear/lib/arm',
            '/app/SogouWear/lib',
            '/app/SogouWear/SogouIME.apk',
            '/app/SogouWear',
        ]:
            st = debug(f'stat {rm_path}').decode(errors='ignore')
            if 'Type: regular' in st:
                debug(f'rm {rm_path}', write=True)
            elif 'Type: directory' in st:
                debug(f'rmdir {rm_path}', write=True)

        # Extract native libs from Trime.apk
        trime_libs = {}
        with zipfile.ZipFile(trime_apk, 'r') as z:
            for name in z.namelist():
                if name.startswith('lib/armeabi-v7a/') and name.endswith('.so'):
                    trime_libs[Path(name).name] = z.read(name)
        check('librime_jni.so' in trime_libs, 'Trime.apk missing librime_jni.so')

        # Collect built kernel modules
        mod_sources = {
            'snd-hwdep.ko': kdir / 'sound/core/snd-hwdep.ko',
            'snd-rawmidi.ko': kdir / 'sound/core/snd-rawmidi.ko',
            'snd-usbmidi-lib.ko': kdir / 'sound/usb/snd-usbmidi-lib.ko',
            'snd-usb-audio.ko': kdir / 'sound/usb/snd-usb-audio.ko',
            'usb-storage.ko': kdir / 'drivers/usb/storage/usb-storage.ko',
            'rfcomm.ko': kdir / 'net/bluetooth/rfcomm/rfcomm.ko',
            'bnep.ko': kdir / 'net/bluetooth/bnep/bnep.ko',
        }
        for name, p in mod_sources.items():
            check(p.is_file(), f'missing kernel module {p}')

        # Prepare directories
        dirs = [
            ('/app/Trime', 'u:object_r:system_file:s0'),
            ('/app/Trime/lib', 'u:object_r:system_file:s0'),
            ('/app/Trime/lib/arm', 'u:object_r:system_file:s0'),
        ]
        for d, label in dirs:
            (tmp / 'label').write_bytes(label.encode('ascii') + b'\0')
            st = debug(f'stat {d}').decode(errors='ignore')
            if 'Type: directory' not in st:
                debug(f'mkdir {d}', write=True)
            debug(f'set_inode_field {d} mode 040755', write=True)
            debug(f'ea_set -f label {d} security.selinux', write=True)
            st = debug(f'stat {d}').decode(errors='ignore')
            check('Type: directory' in st and 'Mode:  0755' in st and label in st,
                  f'bad dir stat {d}: {st}')

        # Files: (path, bytes, mode_octal, uid, gid, selinux_label)
        entries = [
            ('/vendor/etc/audio_policy_configuration.xml', AUDIO_POLICY_XML.encode(), '0100644', 0, 0, 'u:object_r:vendor_configs_file:s0'),
            ('/vendor/etc/a2dp_audio_policy_configuration.xml', A2DP_AUDIO_POLICY_XML.encode(), '0100644', 0, 0, 'u:object_r:vendor_configs_file:s0'),
            ('/vendor/etc/usb_audio_policy_configuration.xml', USB_AUDIO_POLICY_XML.encode(), '0100644', 0, 0, 'u:object_r:vendor_configs_file:s0'),
            ('/vendor/lib/hw/audio.usb.default.so', (los_lib / 'hw/audio.usb.default.so').read_bytes(), '0100644', 0, 0, 'u:object_r:vendor_file:s0'),
            ('/lib/hw/audio.usb.default.so', (los_lib / 'hw/audio.usb.default.so').read_bytes(), '0100644', 0, 0, 'u:object_r:system_file:s0'),
            ('/vendor/lib/libalsautils.so', (los_lib / 'libalsautils.so').read_bytes(), '0100644', 0, 0, 'u:object_r:vendor_file:s0'),
            ('/lib/libalsautils.so', (los_lib / 'libalsautils.so').read_bytes(), '0100644', 0, 0, 'u:object_r:system_file:s0'),
            ('/etc/permissions/android.hardware.usb.host.xml', USB_HOST_XML.encode(), '0100644', 0, 0, 'u:object_r:system_file:s0'),
            ('/etc/permissions/android.hardware.usb.accessory.xml', USB_ACCESSORY_XML.encode(), '0100644', 0, 0, 'u:object_r:system_file:s0'),
            ('/bin/z1_usb_otg_load.sh', USB_OTG_LOAD_SH.encode(), '0100755', 0, 2000, 'u:object_r:system_file:s0'),
            ('/etc/init/z1_usb_otg.rc', USB_OTG_RC.encode(), '0100644', 0, 0, 'u:object_r:system_file:s0'),
            ('/bin/z1_ime_default.sh', IME_DEFAULT_SH.encode(), '0100755', 0, 2000, 'u:object_r:system_file:s0'),
            ('/app/Trime/Trime.apk', trime_apk.read_bytes(), '0100644', 0, 0, 'u:object_r:system_file:s0'),
        ]
        for name, data in trime_libs.items():
            entries.append((f'/app/Trime/lib/arm/{name}', data, '0100644', 0, 0, 'u:object_r:system_file:s0'))
        for name, p in mod_sources.items():
            entries.append((f'/lib/modules/{name}', p.read_bytes(), '0100644', 0, 0, 'u:object_r:system_file:s0'))

        for path, data, mode, uid, gid, label in entries:
            (tmp / 'payload').write_bytes(data)
            (tmp / 'label').write_bytes(label.encode('ascii') + b'\0')
            st_old = debug(f'stat {path}').decode(errors='ignore')
            if 'Type: regular' in st_old:
                debug(f'rm {path}', write=True)
            debug(f'write payload {path}', write=True)
            debug(f'set_inode_field {path} mode {mode}', write=True)
            debug(f'set_inode_field {path} uid {uid}', write=True)
            debug(f'set_inode_field {path} gid {gid}', write=True)
            debug(f'ea_set -f label {path} security.selinux', write=True)
            st = debug(f'stat {path}').decode(errors='ignore')
            expected_mode = mode[3:]
            check('Type: regular' in st and f'Mode:  {expected_mode}' in st and
                  re.search(rf'User:\s+{uid}\s+Group:\s+{gid}', st) and
                  label in st, f'bad file stat {path}: {st}')
            check(debug(f'cat {path}') == data, f'readback mismatch {path}')
            print(f'OK {path} ({len(data)} B)')

    check(out_sys.stat().st_size == base_sys.stat().st_size, 'system.img size changed')
    subprocess.run(['e2fsck', '-fn', str(out_sys)], check=True)
    sys_sha = sha256_file(out_sys)
    apk_sha = sha256_file(trime_apk)
    (dest / 'SHA256SUMS').write_text(f'{sys_sha}  system.img\n{apk_sha}  Trime.apk\n')
    print('SYSTEM_IMG_OK', out_sys, out_sys.stat().st_size, sys_sha)


if __name__ == '__main__':
    main()
