"""Speaker policy headroom and isolation checks for the deployable XML set."""
from pathlib import Path
import xml.etree.ElementTree as ET

POLICY = Path(__file__).resolve().parents[1] / 'scripts' / 'r5g_audio'


def test_speaker_system_headroom_does_not_change_other_devices():
    tables = ET.parse(POLICY / 'default_volume_tables.xml').getroot()
    refs = {ref.attrib['name']: [tuple(map(int, p.text.split(',')))
                              for p in ref.findall('point')]
            for ref in tables.findall('reference')}
    assert refs['DEFAULT_SYSTEM_VOLUME_CURVE'] == [
        (1, -2400), (33, -1800), (66, -1200), (100, -600)]
    assert refs['Z1_SYSTEM_SPEAKER_VOLUME_CURVE'] == [
        (1, -1800), (33, -1200), (66, -600), (100, 0)]
    volumes = ET.parse(POLICY / 'audio_policy_volumes.xml').getroot()
    changed = set()
    for vol in volumes.findall('volume'):
        stream, device = vol.attrib['stream'], vol.attrib['deviceCategory']
        ref = vol.attrib.get('ref')
        if ref:
            assert ref in refs
        if ref == 'Z1_SYSTEM_SPEAKER_VOLUME_CURVE':
            assert device == 'DEVICE_CATEGORY_SPEAKER'
            changed.add(stream)
        if device == 'DEVICE_CATEGORY_SPEAKER' and stream in {
                'AUDIO_STREAM_MUSIC', 'AUDIO_STREAM_RING', 'AUDIO_STREAM_ALARM',
                'AUDIO_STREAM_NOTIFICATION', 'AUDIO_STREAM_TTS',
                'AUDIO_STREAM_ACCESSIBILITY', 'AUDIO_STREAM_VOICE_CALL'}:
            points = refs[ref] if ref else [tuple(map(int, p.text.split(',')))
                                          for p in vol.findall('point')]
            assert points[-1] == (100, 0), stream
        if device == 'DEVICE_CATEGORY_HEADSET' and stream in {
                'AUDIO_STREAM_SYSTEM', 'AUDIO_STREAM_ENFORCED_AUDIBLE',
                'AUDIO_STREAM_DTMF'}:
            assert [p.text for p in vol.findall('point')][-1] == '100,-1800'
    assert changed == {'AUDIO_STREAM_SYSTEM', 'AUDIO_STREAM_ENFORCED_AUDIBLE',
                       'AUDIO_STREAM_DTMF'}


def test_loudness_policy_keeps_drc_off_and_includes_paired_tables():
    policy = ET.parse(POLICY / 'audio_policy_configuration.xml').getroot()
    assert policy.find('globalConfiguration').attrib['speaker_drc_enabled'] == 'false'
    includes = {item.attrib['href'] for item in
                policy.findall('{http://www.w3.org/2001/XInclude}include')}
    assert {'audio_policy_volumes.xml', 'default_volume_tables.xml'} <= includes
