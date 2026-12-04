"""zControl of SXM from plain Python: one file, ctypes only (Topo optionally through Anfatec's sxm_remote.py).

It shows how SXM's GUI can be used without the rest of this package, and it is a working tool:

    python zcontrol_plain.py                          # read zControl once (changes nothing)
    python zcontrol_plain.py --watch --topo           # every 0.5 s: Feedback Off, dz, Topo, Topo + dz (Ctrl+C)
    python zcontrol_plain.py --step 0.01              # dry run: what a step would do
    python zcontrol_plain.py --step 0.01 --apply      # dz + 0.01 nm, hold 2 s, dz back (always put back)
    python zcontrol_plain.py --dz -0.09 --apply       # set dz and leave it there (an approach)

(or ``python -m sxm_anfatec.examples.zcontrol_plain ...`` from the folder that holds sxm_anfatec.)

How it works
------------
SXM (Femto_28_4.exe) is a Delphi program. Each of its windows is a Win32 window and every control on it
is a child window with a Delphi class name (TEdit, TCheckBox, TGroupBox...). The zControl window has the
class 'TzControlForm'. The script

  1. finds the top-level window of Femto_28_4.exe whose class is TzControlForm;
  2. takes its "Feedback Off" tick box (by caption) and its three number fields (TEdit, no caption),
     which are, top to bottom: dz (nm), dz per Mouse Tick (pm), Slew Rate (nm/s). Anything else on the
     window and it refuses: the wrong field could move the tip;
  3. reads with WM_GETTEXT (a field's text) and BM_GETCHECK (a tick box);
  4. writes dz with WM_SETTEXT, then an Enter key posted to that field (SXM applies a typed value only on
     Enter), then reads it back.

Only window messages to that one control: no mouse, no focus change. Topo comes over DDE ("SXM" /
"Remote", Pascal ``a:=GetChannel(0); writeln(a);``), done by Anfatec's sxm_remote.py from the folder
above this one. Over DDE a scan line arriving during a read is taken as its answer: --topo refuses while
SXM scans.

What was measured (2026-12-04, ZCONTROL_DZ.md): negative dz moves the tip TOWARD the surface; with
"Feedback Off" ticked live Topo = held - dz, one for one in nm, so Topo + dz stays constant.

Safety: writing needs --apply and "Feedback Off" ticked; one change may not exceed one mouse tick
(dz per Mouse Tick is shown in pm, dz in nm) unless --allow-large-step. A --step is always undone, also
after an error or Ctrl+C.
"""
from __future__ import annotations

import argparse
import ctypes
import os
import sys
import time

TARGET_EXE = 'femto_28_4.exe'
FORM_CLASS = 'TzControlForm'
WM_SETTEXT, WM_GETTEXT, WM_GETTEXTLENGTH = 0x000C, 0x000D, 0x000E
WM_KEYDOWN, WM_KEYUP, VK_RETURN = 0x0100, 0x0101, 0x0D
BM_GETCHECK = 0x00F0
SMTO_ABORTIFHUNG = 0x0002
TIMEOUT_MS = 2000
SETTLE_S = 0.3              # SXM takes the Enter from its message queue: wait before reading back


class Refused(RuntimeError):
    """Not done, nothing sent."""


# ----------------------------------------------------------------------------- Win32 (the only OS part)

class Win32:
    """The window messages the script needs. Tests replace this class with a stand-in."""

    def __init__(self):
        import ctypes.wintypes as wt
        self.wt = wt
        self.user32 = ctypes.WinDLL('user32', use_last_error=True)
        self.kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        self.ENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        u = self.user32
        u.SendMessageTimeoutW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT,
                                          ctypes.POINTER(ctypes.c_size_t)]
        u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u.EnumWindows.argtypes = [self.ENUMPROC, wt.LPARAM]
        u.EnumChildWindows.argtypes = [wt.HWND, self.ENUMPROC, wt.LPARAM]
        u.GetParent.argtypes = [wt.HWND]
        u.GetParent.restype = wt.HWND

    def send(self, hwnd, msg, wparam=0, lparam=0) -> int:
        result = ctypes.c_size_t()
        if not self.user32.SendMessageTimeoutW(hwnd, msg, wparam, lparam, SMTO_ABORTIFHUNG, TIMEOUT_MS,
                                               ctypes.byref(result)):
            raise RuntimeError('SXM did not answer a window message (busy or closed?)')
        return result.value

    def text(self, hwnd) -> str:
        n = self.send(hwnd, WM_GETTEXTLENGTH) + 1
        buf = ctypes.create_unicode_buffer(n)
        self.send(hwnd, WM_GETTEXT, n, ctypes.addressof(buf))
        return buf.value.strip()

    def checked(self, hwnd) -> bool:
        return self.send(hwnd, BM_GETCHECK) == 1

    def type_and_enter(self, hwnd, text: str):
        buf = ctypes.create_unicode_buffer(text)
        self.send(hwnd, WM_SETTEXT, 0, ctypes.addressof(buf))
        self.user32.PostMessageW(hwnd, WM_KEYDOWN, VK_RETURN, 0x001C0001)
        self.user32.PostMessageW(hwnd, WM_KEYUP, VK_RETURN, 0xC01C0001)

    def class_name(self, hwnd) -> str:
        buf = ctypes.create_unicode_buffer(256)
        self.user32.GetClassNameW(hwnd, buf, 256)
        return buf.value

    def process_name(self, hwnd) -> str:
        pid = self.wt.DWORD()
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        handle = self.kernel32.OpenProcess(0x1000, False, pid.value)    # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ''
        buf, size = ctypes.create_unicode_buffer(1024), self.wt.DWORD(1024)
        self.kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
        self.kernel32.CloseHandle(handle)
        return os.path.basename(buf.value).lower()

    def windows(self, parent=None) -> list:
        found = []
        callback = self.ENUMPROC(lambda hwnd, _: found.append(hwnd) or True)
        if parent is None:
            self.user32.EnumWindows(callback, 0)
        else:
            self.user32.EnumChildWindows(parent, callback, 0)
        return found

    def top(self, hwnd) -> int:
        r = self.wt.RECT()
        self.user32.GetWindowRect(hwnd, ctypes.byref(r))
        return r.top

    def find_zcontrol(self) -> dict:
        """The zControl controls: {'feedback_off', 'dz', 'dz_per_tick', 'slew_rate'} -> window handle."""
        forms = [h for h in self.windows()
                 if self.class_name(h) == FORM_CLASS and self.process_name(h) == TARGET_EXE]
        if len(forms) != 1:
            raise Refused(f'expected one zControl window of SXM, found {len(forms)} (is SXM running and the '
                          'zControl window open?)')
        form = forms[0]
        children = self.windows(form)
        edits = sorted((h for h in children if self.class_name(h) == 'TEdit' and self.user32.GetParent(h) == form),
                       key=self.top)
        off = [h for h in children if self.class_name(h) == 'TCheckBox' and self.text(h).lower() == 'feedback off']
        if len(edits) != 3 or len(off) != 1:
            raise Refused(f'zControl window is not the known layout ({len(edits)} number fields, {len(off)} '
                          '"Feedback Off" tick boxes): nothing is guessed')
        return {'feedback_off': off[0], 'dz': edits[0], 'dz_per_tick': edits[1], 'slew_rate': edits[2]}


# ----------------------------------------------------------------------------- zControl (no OS calls)

def number(text: str) -> float:
    try:
        return float(str(text).strip().replace(',', '.'))
    except ValueError:
        raise Refused(f'not a number in the zControl window: {text!r}') from None


class ZControl:
    def __init__(self, ui=None, sleep=time.sleep):
        self.ui = ui or Win32()
        self.h = self.ui.find_zcontrol()
        self.sleep = sleep

    def read(self) -> dict:
        return {'feedback_off': self.ui.checked(self.h['feedback_off']),
                'dz_nm': number(self.ui.text(self.h['dz'])),
                'dz_per_tick_pm': number(self.ui.text(self.h['dz_per_tick'])),
                'slew_rate_nm_s': number(self.ui.text(self.h['slew_rate']))}

    def check_change(self, state: dict, new_dz: float, allow_large_step: bool):
        """Refuse a write that would not do what is meant, or move the tip further than one mouse tick."""
        if state['feedback_off'] is not True:
            raise Refused('"Feedback Off" is not ticked: with the feedback closed a dz change does not move '
                          'the tip as planned. Tick it in the zControl window first.')
        change = abs(new_dz - state['dz_nm'])
        tick_nm = abs(state['dz_per_tick_pm']) / 1000.0           # the window shows the tick in pm
        if change == 0:
            raise Refused('dz is already at that value')
        if change > tick_nm + 1e-12 and not allow_large_step:
            raise Refused(f'a change of {change:g} nm is larger than one mouse tick ({tick_nm:g} nm); '
                          'add --allow-large-step if you mean it')

    def set_dz(self, dz_nm: float) -> float:
        """Type dz, Enter, read back. Returns what SXM shows; raises if it is not what was asked."""
        text = f'{round(dz_nm, 10):g}'
        shown = self.ui.text(self.h['dz'])
        if ',' in shown and '.' not in shown:                     # answer in SXM's decimal separator
            text = text.replace('.', ',')
        self.ui.type_and_enter(self.h['dz'], text)
        self.sleep(SETTLE_S)
        now = number(self.ui.text(self.h['dz']))
        if abs(now - dz_nm) > 1e-9:
            raise RuntimeError(f'SXM shows dz = {now:g}, not {dz_nm:g}')
        return now


# ----------------------------------------------------------------------------- Topo over DDE (optional)

def dde_topo():
    """A function that returns live Topo (nm) through Anfatec's sxm_remote.py (pywin32 needed).
    Refuses while SXM scans. Importing sxm_remote opens the DDE conversation: SXM must be running."""
    here = os.path.dirname(os.path.abspath(__file__))
    for folder in (here, os.path.dirname(here)):
        if os.path.exists(os.path.join(folder, 'sxm_remote.py')) and folder not in sys.path:
            sys.path.insert(0, folder)
    try:
        import sxm_remote
    except ImportError as exc:
        raise Refused(f'--topo needs Anfatec\'s sxm_remote.py next to this script or one folder up ({exc})')
    sxm = sxm_remote.MySXM
    if sxm.GetScanPara('Scan') == 1:
        raise Refused('SXM is scanning: Topo over DDE is unreliable during a scan (stop the scan, or leave '
                      'out --topo)')
    return lambda: float(sxm.GetChannel(0))


# ----------------------------------------------------------------------------- what the command does

def line(state: dict, topo=None) -> str:
    s = (f'Feedback Off={"yes" if state["feedback_off"] else "no "}  dz={state["dz_nm"]:+.4f} nm  '
         f'(tick {state["dz_per_tick_pm"]:g} pm, slew {state["slew_rate_nm_s"]:g} nm/s)')
    if topo is not None:
        t = topo()
        s += f'  Topo={t:.4f} nm  Topo+dz={t + state["dz_nm"]:.4f} nm'
    return s


def step_and_back(z: ZControl, step: float, hold: float, apply: bool, allow_large_step: bool,
                  topo=None, log=print, sleep=time.sleep):
    state = z.read()
    dz0 = state['dz_nm']
    target = round(dz0 + step, 10)
    z.check_change(state, target, allow_large_step)
    log(line(state, topo))
    if not apply:
        log(f'DRY RUN: would set dz {dz0:g} -> {target:g} nm ({"closer" if step < 0 else "away"}), '
            f'hold {hold:g} s, set it back to {dz0:g}. Nothing sent. Add --apply.')
        return None
    touched = False
    try:
        touched = True
        log(f'dz {dz0:g} -> {target:g} nm')
        z.set_dz(target)
        end = time.monotonic() + hold
        while True:
            log('  ' + line(z.read(), topo))
            if time.monotonic() >= end:
                break
            sleep(min(0.5, max(0.0, end - time.monotonic())))
    finally:
        if touched:
            try:
                z.set_dz(dz0)
                log(f'dz back to {dz0:g} nm')
            except BaseException as exc:
                log(f'!!! COULD NOT PUT dz BACK ({exc}). Set zControl dz to {dz0:g} by hand NOW.')
                raise
    log('  ' + line(z.read(), topo))
    return dz0


def set_absolute(z: ZControl, dz: float, apply: bool, allow_large_step: bool, log=print):
    state = z.read()
    z.check_change(state, dz, allow_large_step)
    log(line(state))
    direction = 'closer' if dz < state['dz_nm'] else 'away'
    if not apply:
        log(f'DRY RUN: would set dz {state["dz_nm"]:g} -> {dz:g} nm ({direction}) and leave it. Add --apply.')
        return None
    now = z.set_dz(dz)
    log(f'dz is now {now:g} nm ({state["dz_nm"] - now:+.4g} nm closer than before)')
    return now


def main(argv=None, ui=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0],
                                 epilog='See the top of this file for how it works.')
    what = ap.add_mutually_exclusive_group()
    what.add_argument('--watch', action='store_true', help='print zControl every 0.5 s until Ctrl+C')
    what.add_argument('--step', type=float, help='nm: change dz by this, hold, change it back')
    what.add_argument('--dz', type=float, help='nm: set dz to this value and leave it')
    ap.add_argument('--apply', action='store_true', help='really write (default: dry run)')
    ap.add_argument('--hold', type=float, default=2.0, help='seconds at the stepped dz (default 2)')
    ap.add_argument('--topo', action='store_true', help='also read Topo over DDE (needs sxm_remote.py, no scan)')
    ap.add_argument('--allow-large-step', action='store_true', help='allow a change larger than one mouse tick')
    args = ap.parse_args(argv)
    try:
        z = ZControl(ui)
        topo = dde_topo() if args.topo else None
        if args.step is not None:
            step_and_back(z, args.step, args.hold, args.apply, args.allow_large_step, topo)
        elif args.dz is not None:
            set_absolute(z, args.dz, args.apply, args.allow_large_step)
        elif args.watch:
            while True:
                print(line(z.read(), topo))
                time.sleep(0.5)
        else:
            print(line(z.read(), topo))
    except Refused as exc:
        print(f'REFUSED (nothing sent): {exc}')
        return 2
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == '__main__':
    sys.exit(main())
