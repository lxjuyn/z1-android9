import os
import unittest
import test_z1_desktop as desk


@unittest.skipUnless(os.getenv('Z1_DESKTOP'), 'set Z1_DESKTOP to dynamic boot directory')
class Dynamic(unittest.TestCase):
    image = 'boot.img'
    run_loop = desk.Desktop.run_loop

    def simulate(self, change='', temp=245, last='charging', voltage=3950000, blank=0):
        seq = [('desktop','charging',3950000)]*9 + [('desktop',last,voltage)]
        samples = [(f'pmic_mc=38000 cpu_mc=44000 charge_ms={i*2000} esr_grade=good two_wire=0 cs_code=14 cpu_budget_khz=1300000',245)
                   for i in range(1,11)]
        line = samples[-1][0]
        if change:
            old,new = change.split(':')
            line = line.replace(old,new)
        samples[-1] = (line,temp)
        values = self.run_loop(seq, gates=[0]*9+[blank], samples=samples)
        self.assertEqual([x[0] for x in values[:9]],
                         [806000]*2 + [1001000]*3 + [1209000]*2 + [1300000]*2)
        return values[-1]

    def test_healthy(self):
        self.assertEqual(self.simulate(), (1300000,15))

    def test_derate(self):
        for field in ['good:critical','good:aged','good:unknown','44000:55000','38000:48000',
                      'two_wire=0:two_wire=1','charge_ms=20000:charge_ms=18000']:
            with self.subTest(field=field):
                self.assertEqual(self.simulate(field), (1001000,15))
        for temp in (120,350,'na'):
            self.assertEqual(self.simulate(temp=temp), (1001000,15))
        self.assertEqual(self.simulate(blank=1), (1001000,15))
        self.assertEqual(self.simulate(voltage=3700000), (806000,15))
        self.assertEqual(self.simulate(last='battery'), (806000,15))
        self.assertEqual(self.simulate(last='overcurrent'), (598000,50))
