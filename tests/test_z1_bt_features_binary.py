"""Exercise actual ARM instructions emitted for the pinned Pie stack backport."""
import hashlib
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('feature_patch', ROOT/'scripts/btgps/bt/patch_bluetooth_features.py')
patch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patch)


def test_reject_wrong_binary(tmp_path):
    source = tmp_path/'invalid.so'
    source.write_bytes(b'wrong base')
    with pytest.raises(ValueError, match='base SHA256'):
        patch.build(source, tmp_path/'candidate.so', tmp_path/'no-ndk-needed')
    assert not (tmp_path/'candidate.so').exists()


def test_injected_arm_code_and_reproducibility(tmp_path):
    source = Path(os.environ.get('Z1_BT_FEATURES_BASE', ROOT.parent/
        'bridge_backups/products/products_bt_wmt_mmc_fix_20261129/binary_audit/libbluetooth.so'))
    ndk = ROOT.parent/'android-ndk-r26d'
    if not source.is_file() or not (ndk/'toolchains/llvm/prebuilt/linux-x86_64/bin/clang').is_file():
        pytest.skip('requires audited d49256ef ELF and local NDK r26d; see stack_compat/README.md')
    assert hashlib.sha256(source.read_bytes()).hexdigest()==patch.BASE_SHA256
    for tool in ['arm-linux-gnueabihf-gcc', 'qemu-arm']:
        assert shutil.which(tool), f'required validation tool missing: {tool}'
    a,b=tmp_path/'a.so',tmp_path/'b.so'
    patch.build(source,a,ndk)
    patch.build(source,b,ndk)
    assert a.read_bytes()==b.read_bytes()
    assert hashlib.sha256(a.read_bytes()).hexdigest()==patch.TARGET_SHA256
    before=source.read_bytes();after=a.read_bytes()
    # Only the reviewed function/hook/EHABI spans may differ. ELF metadata,
    # optional BLE probe skip and encryption-key-size policy stay byte-identical.
    spans=[(0x90f36-0x7000,0x90f58-0x7000),(0x91068-0x7000,0x9106c-0x7000),
           (0x1125c8-0x7000,0x1126b8-0x7000),(0x27aa80,0x27aa84)]
    assert all(any(lo<=i<hi for lo,hi in spans) for i,(x,y) in enumerate(zip(before,after)) if x!=y)
    exe=tmp_path/'test_arm'
    subprocess.run(['arm-linux-gnueabihf-gcc','-mthumb','-O0','-Wall','-Wextra',
        '-Werror','-Wno-unused-parameter','-static',str(ROOT/'bluetooth/stack_compat/test_injected.c'),
        '-o',str(exe)],check=True)
    result=subprocess.run(['qemu-arm',str(exe),str(a)],capture_output=True,text=True,check=True)
    assert '0x10000000: 16961 parser cases' in result.stdout
    assert '0x50000000: 16961 parser cases' in result.stdout
    assert result.stdout.count('6 controller paths OK')==2
    print(result.stdout)


def test_hidl_close_actual_arm(tmp_path):
    source=ROOT.parent/'bridge_backups/products/products_bt_wmt_mmc_fix_20261129/binary_audit/bluetooth-impl.so'
    if not source.is_file():
        pytest.skip('requires debugfs-extracted fc701a72 HIDL implementation')
    spec=importlib.util.spec_from_file_location('close_patch',ROOT/'scripts/btgps/bt/patch_bluetooth_hidl_close.py')
    close_patch=importlib.util.module_from_spec(spec);spec.loader.exec_module(close_patch)
    candidate=tmp_path/'hidl.so'
    meta=close_patch.build(source,candidate)
    assert meta['result_sha256']=='b423399cb4c658d49f84535533fb3f502ae7820323227dc3a8e3813790cde4fe'
    before,after=source.read_bytes(),candidate.read_bytes()
    assert [i for i,(x,y) in enumerate(zip(before,after)) if x!=y]==[0x4a32,0x5e58]
    exe=tmp_path/'test_hidl'
    subprocess.run(['arm-linux-gnueabihf-gcc','-mthumb','-O0','-Wall','-Wextra','-Werror',
        '-static',str(ROOT/'bluetooth/stack_compat/test_hidl_close.c'),'-o',str(exe)],check=True)
    result=subprocess.run(['qemu-arm',str(exe),str(candidate)],check=True,capture_output=True,text=True)
    assert result.stdout.count('before-init, failed-init, normal and repeated close OK')==2
    print(result.stdout)
