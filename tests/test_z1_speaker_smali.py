"""Prevent local registers from aliasing the speaker preference's parameters.

Smali assembles v1 as p0 in a two-argument constructor with .registers 3;
assembly alone therefore does not catch the resulting invalid receiver type.
"""
from pathlib import Path
import re
import unittest

SOURCE = Path(__file__).resolve().parents[1] / 'scripts/z1deploy/speaker_settings/Z1SpeakerVolumePreference.smali'


class SpeakerRegisterTests(unittest.TestCase):
    def test_explicit_local_operands_do_not_alias_parameters(self):
        for method in re.finditer(r'^\.method (.*?)\n(.*?)^\.end method',
                                  SOURCE.read_text(), re.M | re.S):
            signature, body = method.groups()
            parameters = signature.split('(', 1)[1].split(')', 1)[0]
            # These preference methods have only single-word arguments.
            count = len(re.findall(r'L[^;]+;|[ZBCSIF]', parameters)) + 1
            registers = re.search(r'\.registers (\d+)', body)
            self.assertIsNotNone(registers, signature)
            local_count = int(registers[1]) - count
            for line in body.splitlines():
                code = line.split('"', 1)[0].split('#', 1)[0]
                for register in re.findall(r'(?<![\w/])v(\d+)\b', code):
                    self.assertLess(int(register), local_count,
                                    f'{signature}: {line.strip()} aliases a parameter')


if __name__ == '__main__':
    unittest.main()
