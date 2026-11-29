#!/usr/bin/env python3
"""Make an offline radio-init candidate pinned to one complete module set.

Reads an extracted script and four .ko files; never edits a filesystem image.
The original DT/NVRAM/firmware/WLAN gates remain intact.
"""
import argparse
import difflib
import hashlib
import json
from pathlib import Path
import subprocess

BASE_SHA = 'b9c5d010aeb7c27ea0f5c9723b3fb852321eff229579ec308cd8f6e68caa429e'
OLD_WMT = '209a0022a1687fa5c36e913bfab0dc56ba0efbbd4323b86c4d70718278464cc0'
MODULES = ('mtk_btif_drv','mtk_stp_wmt_soc','mtk_stp_bt_soc','mtk_wmt_wifi_soc')
VERMAGIC = '7.0.0-rc7-z1+ SMP mod_unload ARMv7 p2v8'


def build(source, modules, output):
    data=source.read_bytes()
    if hashlib.sha256(data).hexdigest()!=BASE_SHA:
        raise ValueError('unexpected original radio-init SHA256')
    hashes={}
    for name in MODULES:
        p=modules/(name+'.ko')
        magic=subprocess.check_output(['modinfo','-F','vermagic',str(p)],text=True).strip()
        if magic!=VERMAGIC:
            raise ValueError(f'{name}: unexpected vermagic {magic!r}')
        hashes[name]=hashlib.sha256(p.read_bytes()).hexdigest()
    text=data.decode()
    if text.count(OLD_WMT)!=1:
        raise ValueError('unexpected original WMT gate count')
    result=text.replace(OLD_WMT,hashes['mtk_stp_wmt_soc'])
    # Check every member before inserting any BT module; avoid mixed transport
    # and WMT objects even if their exported names happen to match.
    gates='\n# One reproducibly built CONNSYS module set, validated before insertion.\n'
    for name in MODULES[:3]:
        gates+=f'module_sha256_matches {name} \\\n       {hashes[name]} || skip "{name}.ko complete-set identity mismatch"\n'
    marker='for module in $BT_MODULES; do\n'
    if result.count(marker)!=2:
        raise ValueError('unexpected BT insertion loop layout')
    result=result.replace(marker,gates+'\n'+marker,1)
    wifi_gate = (f'if ! module_sha256_matches mtk_wmt_wifi_soc \\\n'
        f'       {hashes["mtk_wmt_wifi_soc"]}; then\n'
        '    wifi_ready=0\n'
        '    say "mtk_wmt_wifi_soc.ko complete-set identity mismatch"\n'
        'fi\n')
    wifi_marker='for module in $WIFI_MODULES; do\n'
    result=result.replace(wifi_marker,wifi_gate+wifi_marker,1)
    with output.open('x') as dest:dest.write(result)
    output.with_suffix('.sh.patch').write_text(''.join(difflib.unified_diff(
        text.splitlines(True),result.splitlines(True),fromfile='a/bin/z1_linux7_radio_init.sh',
        tofile='b/bin/z1_linux7_radio_init.sh')))
    manifest=dict(base_script_sha256=BASE_SHA,candidate_script_sha256=hashlib.sha256(result.encode()).hexdigest(),
        modules_sha256=hashes,vermagic=VERMAGIC,status='OFFLINE_CANDIDATE_NOT_INSTALLED')
    output.with_suffix('.sh.json').write_text(json.dumps(manifest,indent=2)+'\n')
    subprocess.run(['sh','-n',str(output)],check=True)
    return manifest


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('source',type=Path);ap.add_argument('modules',type=Path);ap.add_argument('output',type=Path)
    args=ap.parse_args();print(json.dumps(build(args.source,args.modules,args.output),indent=2))
