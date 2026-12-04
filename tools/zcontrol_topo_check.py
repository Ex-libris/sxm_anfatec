"""
zcontrol_topo_check.py  (python -m sxm_anfatec.tools.zcontrol_topo_check)

Does a change of zControl "dz" show up in the Topo channel?

With the z feedback open (zControl "Feedback Off" ticked), the tool
  1. samples Topo for --baseline seconds,
  2. sets zControl dz to (current dz + --step) through AnfatecSXMWriter,
  3. samples Topo for --hold seconds,
  4. puts dz back to the value it had and samples Topo for --hold seconds again,
then compares the settled Topo level of each phase with the step. dz is always put
back, also after an error or Ctrl+C.

Saved z sweeps show Topo = (frozen feedback value) + spectroscopy dz, one for one.
If zControl dz feeds the same sum, Topo moves by about the step (ratio about +-1 when
both are in nm; another magnitude points to a unit difference). If Topo does not move,
zControl dz is applied where the Topo channel does not see it.

    python -m sxm_anfatec.tools.zcontrol_topo_check --step 0.01            # dry run: reads only
    python -m sxm_anfatec.tools.zcontrol_topo_check --step 0.01 --apply    # moves the tip by the step

THIS MOVES THE TIP with --apply. The step is in the unit the dz field shows. Which sign
approaches the surface is not known here: use a small step and the sign you would turn
the mouse to retract. By default |step| may not exceed one mouse tick (zControl "dz per
Mouse Tick"), a step the operator already makes by hand.

Topo is read over DDE (GetChannel(0)) by default. A DDE advise arriving during the read is
taken as its answer, so with --source dde the tool refuses while SXM is scanning.
--source driver reads the kernel driver instead (fine while scanning, but the driver
allows one handle: close programs that hold it, such as sxm_ncafm_control).

Without --apply it only reads (GUI query messages and Topo reads) and changes nothing.
"""
from __future__ import annotations

import argparse
import csv
import datetime
import math
import statistics
import sys
import time
from pathlib import Path
from typing import Callable

SAMPLE_INTERVAL_S = 0.05


class CheckRefused(RuntimeError):
    """A precondition failed; nothing was sent."""


def _number(value, what: str) -> float:
    try:
        v = float(str(value).replace(',', '.'))
    except (TypeError, ValueError):
        raise CheckRefused(f'zControl {what} is not readable as a number: {value!r}') from None
    if not math.isfinite(v):
        raise CheckRefused(f'zControl {what} is not finite: {value!r}')
    return v


def read_state(writer) -> dict:
    """zControl as SXM shows it now. Raises CheckRefused if it cannot be read unambiguously."""
    try:
        state = {'feedback_off': writer.get('z.feedback_off'), 'dz': writer.get('z.dz'),
                 'dz_per_tick': writer.get('z.dz_per_tick'), 'slew_rate': writer.get('z.slew_rate')}
    except Exception as exc:                   # bridge/writer errors: layout changed, window closed
        raise CheckRefused(f'zControl could not be read: {exc}') from exc
    state['dz'] = _number(state['dz'], 'dz')
    return state


def check_preconditions(state: dict, step: float, allow_large_step: bool, scanning: bool | None) -> None:
    if state['feedback_off'] is not True:
        raise CheckRefused('zControl "Feedback Off" is not ticked: with the feedback closed the regulator '
                           'pulls Topo back, so the test means nothing. Open the feedback (constant height) first.')
    if not math.isfinite(step) or step == 0:
        raise CheckRefused(f'--step must be a non-zero number, not {step!r}')
    if scanning:
        raise CheckRefused('SXM is scanning: DDE channel reads are unreliable during a scan '
                           '(stop the scan, or use --source driver)')
    if not allow_large_step:
        try:
            tick = abs(_number(state['dz_per_tick'], 'dz per Mouse Tick'))
        except CheckRefused as exc:
            raise CheckRefused(f'{exc}; cannot bound the step (pass --allow-large-step to skip this check)') from None
        if abs(step) > tick:
            raise CheckRefused(f'|step| = {abs(step):g} is larger than one mouse tick ({tick:g}); '
                               'pass --allow-large-step if you mean it')


def _clean(v: float) -> float:
    return float(f'{v:.10g}')                 # 0.1 + 0.2 -> 0.3, not 0.30000000000000004


def sample(read_topo: Callable[[], float], seconds: float, phase: str, t0: float, out: list,
           clock=time.monotonic, sleep=time.sleep) -> None:
    end = clock() + seconds
    while True:
        out.append({'t_s': clock() - t0, 'phase': phase, 'topo': float(read_topo())})
        if clock() >= end:
            return
        sleep(SAMPLE_INTERVAL_S)


def settled(rows: list, phase: str) -> list:
    """Topo values of the second half of a phase (after the dz ramp, set by the slew rate, has ended)."""
    values = [r['topo'] for r in rows if r['phase'] == phase]
    return values[len(values) // 2:] or values


def analyse(rows: list, step: float) -> dict:
    a, b, c = (settled(rows, p) for p in ('baseline', 'stepped', 'restored'))
    if not (a and b and c):
        return {'verdict': 'incomplete: a phase has no Topo readings', 'complete': False}
    mean = statistics.fmean
    sd = max((statistics.pstdev(x) for x in (a, b, c)), default=0.0)
    d_step, d_back = mean(b) - mean(a), mean(c) - mean(a)
    threshold = max(5 * sd, 1e-9)
    ratio = d_step / step
    if abs(d_step) <= threshold:
        verdict = (f'NO CHANGE: Topo moved {d_step:+.6g} (within noise, threshold {threshold:.3g}) for a dz step '
                   f'of {step:+g}. zControl dz is not seen by the Topo channel.')
    else:
        verdict = (f'CHANGE: Topo moved {d_step:+.6g} for a dz step of {step:+g} (ratio {ratio:+.4g}). '
                   'Ratio about +-1: Topo includes zControl dz in the same unit; another magnitude: a unit '
                   'difference (e.g. 1e-3 if dz is in pm and Topo in nm).')
    if abs(d_back) > threshold:
        verdict += (f' Note: after restoring dz Topo is {d_back:+.6g} from the baseline (drift, creep, or the '
                    'ramp not finished: try a longer --hold).')
    return {'verdict': verdict, 'complete': True, 'topo_change': d_step, 'topo_after_restore': d_back,
            'ratio': ratio, 'noise_sd': sd, 'threshold': threshold,
            'baseline_mean': mean(a), 'stepped_mean': mean(b), 'restored_mean': mean(c)}


def run(writer, read_topo: Callable[[], float], step: float, *, apply: bool, baseline_s: float = 1.0,
        hold_s: float = 2.0, scanning: bool | None = None, allow_large_step: bool = False,
        clock=time.monotonic, sleep=time.sleep, log=print) -> dict:
    """The test. Returns {'state', 'target', 'rows', 'restored', 'analysis'}; rows are Topo samples."""
    state = read_state(writer)
    check_preconditions(state, step, allow_large_step, scanning)
    dz0 = state['dz']
    target = _clean(dz0 + step)
    log(f'zControl: Feedback Off={state["feedback_off"]}  dz={dz0:g}  dz per Mouse Tick={state["dz_per_tick"]}  '
        f'Slew Rate={state["slew_rate"]}')
    log(f'Topo now: {float(read_topo()):.6g}')
    result = {'state': state, 'target': target, 'rows': [], 'restored': None, 'analysis': None}
    if not apply:
        plan = writer.set('z.dz', target, dry_run=True)
        log(f'DRY RUN: would set dz {dz0:g} -> {target:g} ({"; ".join(plan["sent"])}), hold {hold_s:g} s, '
            f'set it back to {dz0:g}, hold {hold_s:g} s. Nothing sent. Add --apply to run it.')
        return result

    rows, t0, touched = result['rows'], clock(), False
    try:
        log(f'baseline {baseline_s:g} s ...')
        sample(read_topo, baseline_s, 'baseline', t0, rows, clock, sleep)
        log(f'dz {dz0:g} -> {target:g}, hold {hold_s:g} s ...')
        touched = True
        writer.set('z.dz', target)
        sample(read_topo, hold_s, 'stepped', t0, rows, clock, sleep)
    finally:
        if touched:
            try:
                writer.set('z.dz', dz0)
                result['restored'] = True
            except BaseException as exc:
                result['restored'] = False
                log(f'!!! COULD NOT PUT dz BACK: {exc!r}\n!!! Set zControl dz to {dz0:g} by hand NOW.')
                raise
    log(f'dz back to {dz0:g}, hold {hold_s:g} s ...')
    sample(read_topo, hold_s, 'restored', t0, rows, clock, sleep)
    result['analysis'] = analyse(rows, step)
    return result


def save_csv(path: Path, rows: list) -> None:
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=['t_s', 'phase', 'topo'])
        w.writeheader()
        w.writerows(rows)


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(prog='python -m sxm_anfatec.tools.zcontrol_topo_check',
                                 description='Test whether a zControl dz change shows up in Topo.')
    ap.add_argument('--step', type=float, required=True, help='dz change, in the unit the dz field shows')
    ap.add_argument('--apply', action='store_true', help='really change dz (moves the tip); default: dry run')
    ap.add_argument('--baseline', type=float, default=1.0, help='seconds of Topo before the step (default 1)')
    ap.add_argument('--hold', type=float, default=2.0, help='seconds of Topo after each change (default 2)')
    ap.add_argument('--source', choices=('dde', 'driver'), default='dde', help='how Topo is read (default dde)')
    ap.add_argument('--allow-large-step', action='store_true', help='allow |step| larger than one mouse tick')
    ap.add_argument('--out', type=Path, help='CSV of the Topo trace (default: zcontrol_topo_<time>.csv here)')
    args = ap.parse_args(argv)
    for name in ('baseline', 'hold'):
        v = getattr(args, name)
        if not (math.isfinite(v) and 0 < v <= 60):
            ap.error(f'--{name} must be between 0 and 60 s')

    from .. import AnfatecSXMWriter
    writer = AnfatecSXMWriter()
    scanning, driver = None, None
    try:
        if args.source == 'dde':
            from .. import RealDDEClient
            dde = RealDDEClient()                  # raises if SXM is closed
            scanning = dde.get_scan_para('Scan') == 1
            read_topo = dde.read_topography
        else:
            from .. import SXMIOCTL
            driver = SXMIOCTL()                    # raises if another program holds the driver
            read_topo = lambda: driver.read_scaled('Topo')   # noqa: E731
    except Exception as exc:
        print(f'REFUSED (nothing sent): cannot read Topo over {args.source}: {exc!r}')
        return 2

    try:
        result = run(writer, read_topo, args.step, apply=args.apply, baseline_s=args.baseline,
                     hold_s=args.hold, scanning=scanning, allow_large_step=args.allow_large_step)
    except CheckRefused as exc:
        print(f'REFUSED (nothing sent): {exc}')
        return 2
    finally:
        if driver is not None:
            driver.close()

    if result['rows']:
        out = args.out or Path(f'zcontrol_topo_{datetime.datetime.now():%Y%m%d-%H%M%S}.csv')
        save_csv(out, result['rows'])
        print(f'Topo trace: {out.resolve()}')
    if result['analysis']:
        a = result['analysis']
        if a['complete']:
            print(f"Topo settled: baseline {a['baseline_mean']:.6g}, stepped {a['stepped_mean']:.6g}, "
                  f"restored {a['restored_mean']:.6g} (noise sd {a['noise_sd']:.3g})")
        print(a['verdict'])
    return 0


if __name__ == '__main__':
    sys.exit(main())
