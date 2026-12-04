"""examples/zcontrol_plain.py with a stand-in for SXM's zControl window (no Windows calls)."""
import contextlib
import io
import unittest

from sxm_anfatec.examples import zcontrol_plain as zp


class FakeWindow:
    """zControl as the window messages see it. ``ignore``: values SXM does not take (the field keeps its
    old text). ``fail_on``: typing it raises."""

    def __init__(self, dz='-0,08', tick='50', slew='1', off=True, ignore=(), fail_on=None):
        self.text_of = {'dz': dz, 'dz_per_tick': tick, 'slew_rate': slew, 'feedback_off': 'Feedback Off'}
        self.off, self.ignore, self.fail_on = off, ignore, fail_on
        self.typed = []

    def find_zcontrol(self):
        return {k: k for k in ('feedback_off', 'dz', 'dz_per_tick', 'slew_rate')}

    def text(self, h):
        return self.text_of[h]

    def checked(self, h):
        return self.off

    def type_and_enter(self, h, text):
        self.typed.append(text)
        if text.replace(',', '.') == self.fail_on:
            raise RuntimeError('window gone')
        if text.replace(',', '.') not in self.ignore:
            self.text_of[h] = text


def z(window):
    return zp.ZControl(window, sleep=lambda s: None)


def quiet(fn, *a, **kw):
    lines = []
    return fn(*a, log=lines.append, **kw), lines


def no_sleep(_s):
    pass


class Read(unittest.TestCase):
    def test_reads_with_decimal_comma(self):
        s = z(FakeWindow()).read()
        self.assertEqual(s, {'feedback_off': True, 'dz_nm': -0.08, 'dz_per_tick_pm': 50.0, 'slew_rate_nm_s': 1.0})

    def test_not_a_number_refused(self):
        with self.assertRaises(zp.Refused):
            z(FakeWindow(dz='abc')).read()


class Writes(unittest.TestCase):
    def test_step_and_back_answers_in_sxm_separator(self):
        w = FakeWindow()
        _, lines = quiet(zp.step_and_back, z(w), 0.01, hold=0, apply=True, allow_large_step=False, sleep=no_sleep)
        self.assertEqual(w.typed, ['-0,07', '-0,08'])
        self.assertEqual(w.text_of['dz'], '-0,08')
        self.assertIn('dz back to -0.08 nm', lines)

    def test_dry_run_sends_nothing(self):
        w = FakeWindow()
        quiet(zp.step_and_back, z(w), 0.01, hold=0, apply=False, allow_large_step=False)
        quiet(zp.set_absolute, z(w), -0.09, apply=False, allow_large_step=False)
        self.assertEqual(w.typed, [])

    def test_tick_is_in_pm(self):
        # 50 pm per tick, as on the instrument: 0.05 nm passes, 0.06 nm and 1 nm do not
        for step, ok in ((0.05, True), (0.06, False), (1.0, False)):
            with self.subTest(step=step):
                w = FakeWindow(dz='0')
                if ok:
                    quiet(zp.step_and_back, z(w), step, hold=0, apply=True, allow_large_step=False, sleep=no_sleep)
                    self.assertEqual(len(w.typed), 2)
                else:
                    with self.assertRaises(zp.Refused):
                        quiet(zp.step_and_back, z(w), step, hold=0, apply=True, allow_large_step=False)
                    self.assertEqual(w.typed, [])

    def test_refuses_closed_feedback_and_no_change(self):
        for w, target in ((FakeWindow(off=False), -0.09), (FakeWindow(), -0.08)):
            with self.subTest(target=target), self.assertRaises(zp.Refused):
                quiet(zp.set_absolute, z(w), target, apply=True, allow_large_step=False)
            self.assertEqual(w.typed, [])

    def test_value_not_taken_is_an_error_and_dz_goes_back(self):
        w = FakeWindow(dz='0', ignore=('0.01',))
        with self.assertRaisesRegex(RuntimeError, 'SXM shows dz = 0'):
            quiet(zp.step_and_back, z(w), 0.01, hold=0, apply=True, allow_large_step=False)
        self.assertEqual(w.typed, ['0.01', '0'])

    def test_put_back_after_an_error(self):
        w = FakeWindow(dz='0', fail_on='0.01')
        with self.assertRaises(RuntimeError):
            quiet(zp.step_and_back, z(w), 0.01, hold=0, apply=True, allow_large_step=False)
        self.assertEqual(w.typed, ['0.01', '0'])

    def test_set_absolute_leaves_it(self):
        w = FakeWindow()
        now, lines = quiet(zp.set_absolute, z(w), -0.09, apply=True, allow_large_step=False)
        self.assertEqual(now, -0.09)
        self.assertIn('+0.01 nm closer', lines[-1])


class CommandLine(unittest.TestCase):
    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = zp.main(list(argv), ui=FakeWindow())
        return code, out.getvalue()

    def test_read_and_refusal(self):
        code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn('dz=-0.0800 nm', out)
        code, out = self.run_main('--step', '1', '--apply')
        self.assertEqual(code, 2)
        self.assertIn('REFUSED (nothing sent)', out)


if __name__ == '__main__':
    unittest.main()
