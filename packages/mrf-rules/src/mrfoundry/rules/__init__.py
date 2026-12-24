"""Deterministic foundry rules as pure functions on scalars.

Modules:

* :mod:`mrfoundry.rules.fill_profile`: the effective head from the real shape of the casting,
  given as its volume below a series of levels.
* :mod:`mrfoundry.rules.gating`: the gating system (pour time, choke, ratios, ingate
  velocities, filters) and the per-pour inversions used by calibration.
* :mod:`mrfoundry.rules.gating_network`: the split of the flow between the ingates from a
  hydraulic network (a study; nothing in the program uses it).
* :mod:`mrfoundry.rules.riser`: sizing a cylindrical riser by the modulus method.
* :mod:`mrfoundry.rules.sources`: source keys of caller-supplied parameters.
"""
