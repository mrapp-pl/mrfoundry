# Notes for whoever continues

State on 2026-12-25. `README.md` is the page for partner A; `examples.py` repeats its numbers of today;
`compare_unequal_voxels.py` is the comparison with the old version behind #2255.

## Open on this branch

- The paragraphs #2257, #2321 and #2256 were rewritten after the review. Nobody has read them again.
- #2257: false reports depend on the place of the round riser. On a plate of 800 x 100 x 30 mm with a riser of 40 mm diameter and 64 facets, limit 1e-6 of the
  diagonal: center at 320 mm 22 of 40 positions, at 50 and at 400 mm none. The review found the cause: the depth is measured to the plane of a small facet,
  extended over a long edge.
- #2256: that option A would report about 40 mm for a 6 mm rib is reasoning, not a run.

## Measured by helper session A11, not repeated here

- #2256: ellipsoid 40 x 80 x 140 mm, automatic grid, no run gives a warning. Given position 30.0 +- 11.2 mm. Of 8 random shifts of the grid, 6 do not cover
  40 mm (28.0 +- 11.2 mm five times, 26.11 +- 8.96 mm once).
- #2321: the definition also matters for #2702. A remedy tried there counts material near the corner of a 45 degree wedge as a wall of 18 mm, without a warning,
  at one orientation. It does not cure the sharp corners.

## Small changes that were requested and not started

The main session takes these three as defaults under partner A's delegation. No code exists. The issues had no comments when they were read.
Start each from the current `main`; one branch and one PR each, reviewed by a second agent.

1. **#2212:** the rounding tolerance of the ingate levels also for the gate level and the metal level. `_LEVEL_FRACTION` is in `mrf-workflow`, `workflow/gating.py`; the
   warning "cannot fill" comes from `mrf-rules`, `rules/fill_profile.py` and `rules/gating.py`. Test both sides of the limit, also far from the origin.
2. **#2213:** a warning that names each separate body without an ingate and its share of the volume. Use the existing search for separate bodies. The choke stays.
3. **#2214:** average the time with the temperature in `CoolingCurve.cooling_rate`. Results with even steps do not change; say so in the docstring.

#2210 belongs with the warning of #2673: it should name both moduli, 9.0 and 11.25 mm in the example with a gap of 0.01 mm. The session that builds it has not been told yet.
