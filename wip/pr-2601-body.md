## What changes

Fixes #2601. Related: #2598, #2673, #2693, #2695.

Where two bodies of a model share a **curved** surface, or lie in one another, the cooling area was wrong: the old way compared flat faces and random triangles near each other. The area is now taken from the exact surface of the bodies together (`material_surface`), so faces inside the metal are left out.

- `surface_attribution.py`: the class `_Bodies` takes the surface from `material_surface`. A body that is near no other one keeps its own triangles, unchanged.
- A model whose surface is open, or whose triangles are not consistently oriented, and that has bodies near each other, cannot be cut. It falls back to the old way **with a warning**, never silently.
- The app text and the troubleshooting page now also say "close the surface".
- `MODULUS_METHOD_VERSION` is 10. The guide explains what changed.

**Results** (whole analysis plus feeding zones, main against this branch; the machine was running tests as well, so the times are rough)

| Model | Time | Modulus | Right |
|---|---|---|---|
| 2 balls in one place, 71,000 triangles in total, 2.5 mm | 45 s -> 135 s | 20.55 -> 9.96 mm | 10 mm |
| 6 balls in one place, 24,000 in total, 2.5 mm | 102 s -> 271 s | 18.26 -> 9.95 mm | 10 mm |
| 50 sunk risers, 9,600 in total, 5 mm | 9.0 s -> 9.8 s | 16.63 -> 16.70 mm | |

Peak memory rises by at most 40 MB. Models of one body give bit-identical results (18 of 18 compared).

**The cost is known and has a follow-up.** An analysis cuts the surface three times. A follow-up PR, stacked on this one and already written, cuts it once: 41 s, 103 s and 7.2 s for the three models. An analysis cannot be cancelled in the app (#2693). The splitting itself is slow (#2695).

**Known limits**

- A neck that fills a hole still gives 9 to 21 % too much (#2673).
- A body that crosses itself, with another body inside its loop that touches nothing: the area of the whole is not the sum of its regions (517 against 531 cm² in one example). Such a model already carries the import warning `self_crossing` since #2587; checked on a model of this kind. #2519 is about these bodies.

**For partner B:** the changed sentence in `field_panel.py` and its Polish translation ("albo zamknij powierzchnię i napraw orientację trójkątów").

## How it was tested

New tests in `test_modulus_shared_curved_surface.py`: balls and cylinders drawn twice, three bodies, a neck, a separate body beside, open and unoriented surfaces, regions against the whole, at several spacings. Two independent reviews; their findings are fixed and the final state was checked again.

```
(run again after merging main)
```

```
$ pytest -m "not slow", per package
(run again after merging main; results on e3469632 are in handover.md)
```

The `check_*.py` tools that need an argument (a bundle or a profile) were not run.

## Source of formulas and constants

None. No new formula or constant.

## Checklist

- [x] Numeric path touched (`mrf-rules`, `mrf-analysis`, `data/`, `tests/golden/`): needs a human partner's approval before merge
- [x] Results carry units and a validity range; out of range gives a warning
- [ ] Tool contract changed: both partners agreed (not changed)
- [ ] Architectural decision: new ADR in `mrfoundry-internal` (none)

## Written by

Claude, for partner A.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01PeJJa2os5ARu1N6A3DoxPS
