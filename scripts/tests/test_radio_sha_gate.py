"""Gate candidate must pin all four modules while keeping WLAN optional."""
import hashlib
import importlib.util
from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('radio_gate',ROOT/'scripts/btgps/bt/make_radio_sha_gate.py')
gate=importlib.util.module_from_spec(spec);spec.loader.exec_module(gate)
ARCHIVE=ROOT.parent/'bridge_backups/products/products_bt_wmt_mmc_fix_20261129'


def test_wrong_script_rejected(tmp_path):
    p=tmp_path/'wrong.sh';p.write_text('exit 0\n')
    with pytest.raises(ValueError,match='original radio-init SHA'):
        gate.build(p,tmp_path,tmp_path/'out.sh')
    assert not (tmp_path/'out.sh').exists()


def test_complete_gate_from_actual_artifacts(tmp_path):
    source=ARCHIVE/'binary_audit/z1_linux7_radio_init.sh'
    if not source.is_file() or not (ARCHIVE/'wireless/mtk_stp_wmt_soc.ko').is_file():
        pytest.skip('requires audited original script and the combined module build')
    output=tmp_path/'candidate.sh'
    manifest=gate.build(source,ARCHIVE/'wireless',output)
    text=output.read_text()
    first_insert=text.index('for module in $BT_MODULES; do')
    for name in gate.MODULES[:3]:
        assert text.index('module_sha256_matches '+name+' \\\n')<first_insert
    # The optional WIFI gate masks only WIFI, rather than using skip()/exit.
    start=text.index('if ! module_sha256_matches mtk_wmt_wifi_soc')
    block=text[start:text.index('\nfi\n',start)+4]
    assert 'wifi_ready=0' in block and 'skip ' not in block and 'exit ' not in block
    assert gate.OLD_WMT not in text
    assert '143c5611267eb4c5e20135fffdd39db491753147ef295278c3a69330c1fbf80f' in text
    for name in gate.MODULES:
        assert manifest['modules_sha256'][name]==hashlib.sha256((ARCHIVE/'wireless'/(name+'.ko')).read_bytes()).hexdigest()
    with pytest.raises(FileExistsError):gate.build(source,ARCHIVE/'wireless',output)


def test_bad_vermagic_rejected(tmp_path,monkeypatch):
    source=ARCHIVE/'binary_audit/z1_linux7_radio_init.sh'
    if not source.is_file():pytest.skip('requires original extracted script')
    monkeypatch.setattr(gate.subprocess,'check_output',lambda *a,**k:'7.0.0-wrong\n')
    with pytest.raises(ValueError,match='unexpected vermagic'):
        gate.build(source,tmp_path,tmp_path/'out.sh')
    assert not (tmp_path/'out.sh').exists()
