# zControl dz and the Topo channel

What a change of **dz** in SXM's zControl window does to the **Topo** channel, how
that was measured, and how to keep track of the tip height in constant-height work.

## Summary

| | |
|---|---|
| Units (zControl window labels) | dz in **nm**, dz per Mouse Tick in **pm**, Slew Rate in **nm/s** |
| Direction (operator, 2026-12-04) | dz **< 0 moves the tip toward the surface**, dz > 0 moves it away |
| With "Feedback Off" ticked | live Topo = held value **−** zControl dz, one for one in nm |
| So | live Topo **rises** as the tip approaches; the held value (Topo + dz) stays constant |
| Spectroscopy dz | positive = away (seen in the data); the saved Topo column **rises** with it: opposite sign to live Topo, see [Open point](#open-point-spectroscopy-dz-and-the-saved-topo-column) |

"Live Topo" here means channel 0 read over DDE (`GetChannel(0)`,
`RealDDEClient().read_topography()`). Topo is the commanded z output, not a measured
tip–sample distance: drift and piezo creep do not appear in it.

## The measurement (2026-12-04, instrument)

Tool: `python -m sxm_anfatec.tools.zcontrol_topo_check` (see
[Repeat the test](#repeat-the-test)). Feedback Off ticked, scan stopped, dz per Mouse
Tick 50 pm, Slew Rate 1 nm/s.

| step | Topo baseline (nm) | after step | after putting dz back |
|---|---|---|---|
| dz −0.08 → −0.07 (+0.01 nm) | 98.1427 | 98.1327 (−0.01) | 98.1427 |
| dz −0.08 → −0.05 (+0.03 nm) | 98.1427 | 98.1127 (−0.03) | 98.1427 |

Ratio Topo change / dz step = −1 both times; Topo returned exactly when dz was put
back. The DDE readings were constant within each phase (noise sd 0 at the printed
resolution).

The dry runs before that, at three dz values set between runs, give the same relation:

| zControl dz (nm) | live Topo (nm) | Topo + dz |
|---|---|---|
| 0 | 98.0627 | 98.0627 |
| −0.03 | 98.0927 | 98.0627 |
| −0.08 | 98.1427 | 98.0627 |

A 0.03 nm step at 1 nm/s ramps in about 30 ms, well inside the 2 s hold.

## What it means for constant-height images

With the feedback open, Topo is not stuck at the value it had when the feedback was
opened: it follows every zControl dz change, including a mouse approach (a mouse tick
changes dz by "dz per Mouse Tick"). A constant-height image taken after an approach
records the **new** height in Topo. The image is flat; only its level moves. The
contrast is in df, current and the other channels.

Between two constant-height images, with the feedback kept open:

- approach = change of zControl dz (negative = closer), e.g. −0.08 − 0 = 0.08 nm closer;
- live Topo changed by minus that: +0.08 nm.

This holds only while the feedback stays open. Closing it lets the regulator choose a
new Topo; the held value (Topo + dz) after re-opening is a new reference.

## How to track it

**By hand.** Write down zControl dz for each constant-height image (the window shows it
in nm). The approach between images is the dz difference; it needs no Topo reading.

**Live, from Python** (scan stopped: over DDE, a scan-line advise arriving during a
read is taken as its answer):

```python
from sxm_anfatec import AnfatecSXMBridge, RealDDEClient

sxm, dde = AnfatecSXMBridge(), RealDDEClient()
z = sxm.zcontrol                       # one GUI read: feedback_off, dz, dz_per_mouse_tick, slew_rate
topo = dde.read_topography()           # nm
print(f'Feedback Off={z.feedback_off}  dz={z.dz} nm  Topo={topo:.4f} nm  held=Topo+dz={topo + z.dz:.4f} nm')
```

While the feedback stays open, `held` should stay constant (here 98.0627 nm); a change
means drift of the held value or a change made elsewhere (spectroscopy, SetChannel).
The driver (`SXMIOCTL().read_scaled('Topo')`) also reads Topo during a scan, but its
sign and scale have not been compared with the DDE value: check before mixing the two.

**Live view.** `python -m sxm_anfatec.monitor` shows the zControl section with every
other value the bridge reads.

**Spectra.** With automatic recording on (AUTOMATIC_RECORDING.md), every enriched
spectrum copy carries the zControl window as read at save time:
`;Meta.GUI.zControl.dz`, `;Meta.GUI.zControl.Feedback_Off`, ... Note that
`Height.TopoMinusDz*` in the same block uses the **spectroscopy** dz column of the file,
not zControl dz.

## Open point: spectroscopy dz and the saved Topo column

The saved z sweeps (`au111_angii_0004.dat`, `au111_angii_0007_z_sweep.dat`,
`au111_angii_0010_z_sweep.dat`) have Topo = constant + spectroscopy dz, matching to
within 0.1 pm. Their current and df show which way the tip went:

| file | dz | current | df (Hz) |
|---|---|---|---|
| 0004 | 0 → 0.81 nm | 4.3e-13 A → noise level | −7.72 → −2.63 |
| 0007 | 0 → 0.72 nm | 5.1e-13 A → noise level | −3.78 → −1.56 |
| 0010 | 0 → 0.35 nm | 4.9e-12 A → noise level | −5.76 → −2.99 |

Current falls and df becomes less negative: the tip retracts. So positive spectroscopy
dz = away, the same convention as zControl dz. But the saved Topo **rises** when
retracting, while live Topo **falls** when zControl retracts. Either the Topo column in
spectroscopy files has the opposite sign to live DDE Topo, or the two dz paths reach
the z output differently. Not settled.

Test that settles it: with the feedback open, read live Topo (the dry run of
`zcontrol_topo_check` prints "Topo now"), then take one z spectrum without moving
anything and compare with the file's first row (dz = 0). Same number: same sign, and
the difference is in how spectroscopy dz is applied. Opposite number: the file's Topo
column is sign-inverted relative to live Topo.

Also not tested: zControl dz and spectroscopy dz applied together.

## Repeat the test

From the folder that contains `sxm_anfatec`, with Feedback Off ticked and the scan
stopped:

```
python -m sxm_anfatec.tools.zcontrol_topo_check --step 0.01            # dry run: reads only
python -m sxm_anfatec.tools.zcontrol_topo_check --step 0.01 --apply    # steps dz, then puts it back
```

Use a positive step (away from the surface). By default the step may not exceed one
mouse tick. The tool prints the settled Topo levels and the ratio (expected −1) and
saves the Topo trace as `zcontrol_topo_<time>.csv`.
