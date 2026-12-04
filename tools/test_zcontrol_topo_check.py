import unittest

from sxm_anfatec.tools.zcontrol_topo_check import CheckRefused, run


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FakeWriter:
    """zControl with dz; records every write. fail_on: dz value whose write raises."""

    def __init__(self, dz=0.0, feedback_off=True, tick=20.0, fail_on=None):     # tick in pm, as SXM shows it
        self.values = {'z.feedback_off': feedback_off, 'z.dz': dz, 'z.dz_per_tick': tick, 'z.slew_rate': 0.155}
        self.writes, self.fail_on = [], fail_on

    def get(self, name):
        return self.values[name]

    def set(self, name, value, dry_run=False):
        if dry_run:
            return {'sent': [f'WM_SETTEXT {value!r}', 'Enter key (posted)']}
        self.writes.append(value)
        if value == self.fail_on:
            raise RuntimeError('SXM shows something else')
        self.values[name] = value
        return {}


def topo(writer, gain, base=-233.0866):
    return lambda: base + gain * writer.values['z.dz']


class ZcontrolTopoCheckTests(unittest.TestCase):
    def go(self, writer, gain=1.0, step=0.01, apply=True, **kw):
        clock = FakeClock()
        return run(writer, topo(writer, gain), step, apply=apply, clock=clock, sleep=clock.sleep,
                   log=lambda *_: None, **kw)

    def test_topo_following_dz_reads_as_change_with_ratio_one(self):
        w = FakeWriter(dz=0.2)
        r = self.go(w)
        self.assertEqual(w.writes, [0.21, 0.2])           # stepped, then put back exactly
        self.assertTrue(r['restored'])
        self.assertTrue(r['analysis']['verdict'].startswith('CHANGE'))
        self.assertAlmostEqual(r['analysis']['ratio'], 1.0, places=6)

    def test_topo_ignoring_dz_reads_as_no_change(self):
        r = self.go(FakeWriter(), gain=0.0)
        self.assertTrue(r['analysis']['verdict'].startswith('NO CHANGE'))

    def test_dry_run_sends_nothing(self):
        w = FakeWriter()
        r = self.go(w, apply=False)
        self.assertEqual(w.writes, [])
        self.assertEqual(r['rows'], [])

    def test_refuses_with_feedback_closed_step_too_large_or_scanning(self):
        for writer, kw in [(FakeWriter(feedback_off=False), {}), (FakeWriter(tick=5.0), {}),
                           (FakeWriter(), {'scanning': True}), (FakeWriter(), {'step': 0.0})]:
            with self.subTest(kw=kw), self.assertRaises(CheckRefused):
                self.go(writer, **kw)
            self.assertEqual(writer.writes, [])

    def test_large_step_allowed_when_asked(self):
        w = FakeWriter(tick=5.0)
        self.go(w, allow_large_step=True)
        self.assertEqual(w.writes, [0.01, 0.0])

    def test_mouse_tick_is_in_pm(self):
        # 50 pm per tick (as on the instrument): 0.03 nm passes, 0.06 nm and 1 nm do not. Before this fix the
        # step (nm) was compared with the tick (pm) directly, which let anything below 50 nm through.
        for step, ok in ((0.03, True), (0.06, False), (1.0, False)):
            with self.subTest(step=step):
                w = FakeWriter(tick=50.0)
                if ok:
                    self.go(w, step=step)
                    self.assertEqual(len(w.writes), 2)
                else:
                    with self.assertRaises(CheckRefused):
                        self.go(w, step=step)
                    self.assertEqual(w.writes, [])

    def test_dz_put_back_when_step_write_fails(self):
        w = FakeWriter(fail_on=0.01)
        with self.assertRaises(RuntimeError):
            self.go(w)
        self.assertEqual(w.writes, [0.01, 0.0])
        self.assertEqual(w.values['z.dz'], 0.0)


if __name__ == '__main__':
    unittest.main()
