"""Sizing a cylindrical riser by the modulus method (M1).

The modulus method sizes a riser so that it solidifies after the zone it feeds, and then
checks that it holds enough liquid metal for the shrinkage of that zone. This module splits
it into four pure rules on scalars (rule 5 in AGENTS.md), all in SI units:

1. :func:`cylinder_modulus_m`: the solidification modulus ``V/A`` of a cylinder, with or
   without its end faces in the cooling surface. Exact geometry, no constants.
2. :func:`required_riser_modulus_m`: the smallest riser modulus for a fed zone (hot spot or
   feeding zone) of modulus ``M_C``, with a caller-supplied safety margin.
3. :func:`size_cylindrical_riser`: the diameter and height of the cylinder with a given
   height-to-diameter ratio whose modulus reaches the required modulus.
4. :func:`riser_feed_volume_check`: whether the riser holds enough liquid metal for the
   shrinkage of the fed zone and of the riser itself.

No literature number is built in. The modulus margin, the height-to-diameter ratio, the
riser feed efficiency, the volumetric shrinkage of the alloy and, for a margin on the
solidification time, the exponent of Chvorinov's rule are required parameters without a
default: the caller passes them with the BibTeX keys of their sources, and every result
carries those keys. A parameter given with no key is used, but the result carries a
``missing_source`` warning and has low confidence (:mod:`mrfoundry.rules.sources`). This is
how the M1 plan treats alloys other than cast steel: "experimental, with an explicit k and
a low confidence label".

Inputs are checked to be finite, normal floats and in range, and so are the computed
values: a subnormal input, or inputs at the edges of the floating-point range (around
``1e-300`` or ``1e300``) that make a result (or a partial product inside one formula)
overflow to infinity, underflow to zero or become subnormal, raise :class:`ValueError`
instead of returning it silently. A "positive finite number" in the Raises sections below
is also a normal float: a subnormal one is rejected.

A number is any real number but a bool, as in mrf-core: an int, a float or a NumPy scalar
such as ``numpy.float32`` (:func:`~mrfoundry.rules.sources.check_finite`). It is turned
into a Python float before it is used, so every result holds Python floats; anything else,
such as the string ``"1.2"``, raises :class:`TypeError`. A nonzero number too small for a
float (a fraction or a ``numpy.longdouble``), which would round to zero, raises
:class:`ValueError`.
"""

import math
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from mrfoundry.core.validity import (
    Result,
    RuleWarning,
    ValidityRange,
    WarningCode,
    is_normal_positive,
)
from mrfoundry.rules.sources import (
    SourceKeys,
    _shown,
    check_finite,
    check_source_keys,
    missing_source_warning,
)

__all__ = [
    "CHVORINOV_EXPONENT_QUANTITY",
    "FEED_EFFICIENCY_QUANTITY",
    "FEED_VOLUME_RATIO_QUANTITY",
    "FEED_VOLUME_RATIO_RANGE",
    "HEIGHT_TO_DIAMETER_QUANTITY",
    "MODULUS_MARGIN_QUANTITY",
    "MODULUS_MARGIN_RANGE",
    "SHRINKAGE_QUANTITY",
    "TIME_MARGIN_QUANTITY",
    "CylindricalRiser",
    "FeedVolumeCheck",
    "MarginBasis",
    "cylinder_modulus_m",
    "required_riser_modulus_m",
    "riser_feed_volume_check",
    "size_cylindrical_riser",
]

MarginBasis = Literal["modulus", "time"]
"""What the modulus margin multiplies: the modulus itself or the solidification time."""

MODULUS_MARGIN_QUANTITY: Final = "riser_modulus_margin"
"""Quantity of the warnings about a margin on the modulus (below 1, or without a source)."""

TIME_MARGIN_QUANTITY: Final = "riser_time_margin"
"""Quantity of the warnings about a margin on the solidification time (below 1, or without
a source), so that a stored warning says which basis the margin was on."""

MODULUS_MARGIN_RANGE: Final = ValidityRange(min=1.0, max=math.inf, unit="1")
"""Margins that make sense, on either basis: below 1 the riser solidifies before the zone
it should feed. This follows from the definition of the margin, not from a literature
value."""

CHVORINOV_EXPONENT_QUANTITY: Final = "chvorinov_exponent"
"""Quantity of the ``missing_source`` warning about the exponent of Chvorinov's rule."""

HEIGHT_TO_DIAMETER_QUANTITY: Final = "riser_height_to_diameter"
"""Quantity of the ``missing_source`` warning about the height-to-diameter ratio."""

FEED_EFFICIENCY_QUANTITY: Final = "riser_feed_efficiency"
"""Quantity of the ``missing_source`` warning about the riser feed efficiency."""

SHRINKAGE_QUANTITY: Final = "shrinkage"
"""Quantity of the ``missing_source`` warning about the volumetric shrinkage."""

FEED_VOLUME_RATIO_QUANTITY: Final = "riser_feed_volume_ratio"
"""Quantity of the warning that the riser holds too little metal: the ratio of the volume
the riser can give to the volume the fed zone and the riser need."""

FEED_VOLUME_RATIO_RANGE: Final = ValidityRange(min=1.0, max=math.inf, unit="1")
"""Ratios of available to needed feed volume for which the riser is large enough. This is
the balance of :func:`riser_feed_volume_check`, not a literature value. One exception: for
``eta <= beta`` no riser is large enough, but the ratio can be exactly 1 after rounding, see
:class:`FeedVolumeCheck`."""


# ---------------------------------------------------------------------------
# Input checks
# ---------------------------------------------------------------------------


def _not_subnormal(number: float, *, name: str) -> float:
    # number is finite and positive here.
    if not is_normal_positive(number):
        raise ValueError(
            f"{name} = {number} must be a normal float, not subnormal (below the smallest "
            "normal float, so it has lost precision)"
        )
    return number


def _positive(value: float, *, name: str) -> float:
    number = check_finite(value, name=name)
    if number <= 0.0:
        raise ValueError(f"{name} = {_shown(value)} must be positive")
    return _not_subnormal(number, name=name)


def _non_negative(value: float, *, name: str) -> float:
    number = check_finite(value, name=name)
    if number < 0.0:
        raise ValueError(f"{name} = {_shown(value)} must not be negative")
    if number == 0.0:
        return number
    return _not_subnormal(number, name=name)


def _computed(value: float, *, name: str, may_be_zero: bool = False) -> float:
    # With positive finite inputs every computed length, volume and modulus is positive
    # and finite in exact arithmetic (zero only where may_be_zero says so). Only inputs at
    # the edges of the float range overflow to inf, underflow to zero, or give a subnormal
    # float (a nonzero value below the smallest normal float, which has lost precision);
    # never return that.
    if is_normal_positive(value) or (may_be_zero and value == 0.0):
        return value
    raise ValueError(
        f"{name} = {value} is outside the normal floating-point range: the inputs are too "
        "large or too small to compute it"
    )


def _cooling_end_faces(*, top_cools: bool, bottom_cools: bool) -> int:
    # The flags pick between D/4, D/5 and D/6, so a truthy string such as "False" must
    # not count as a cooling face.
    for name, flag in (("top_cools", top_cools), ("bottom_cools", bottom_cools)):
        if not isinstance(flag, bool):
            # The full type name: numpy.bool is named plain "bool".
            kind = f"{type(flag).__module__}.{type(flag).__qualname__}"
            raise TypeError(f"{name} must be a bool, got {kind} {flag!r}")
    return int(top_cools) + int(bottom_cools)


def _contact(contact_diameter_m: float | None, *, bottom_cools: bool) -> float:
    # The contact as a diameter; 0 stands for none, which leaves the whole base cooling.
    if contact_diameter_m is None:
        return 0.0
    contact = _positive(contact_diameter_m, name="contact_diameter_m")
    if not bottom_cools:
        raise ValueError(
            "contact_diameter_m needs bottom_cools=True: it says that the bottom cools except at "
            "the contact, while bottom_cools=False says that the whole base is on metal"
        )
    return contact


def _cylinder_modulus(
    diameter_m: float, height_m: float, end_faces: int, contact_m: float = 0.0
) -> float:
    # M = D H / (4 H + (n - (d / D)^2) D), see cylinder_modulus_m.
    faces = end_faces - (contact_m / diameter_m) ** 2
    return diameter_m * height_m / (4.0 * height_m + faces * diameter_m)


def _checked_cylinder_modulus(
    diameter_m: float, height_m: float, end_faces: int, contact_m: float = 0.0
) -> float:
    # The partial product D H can underflow to a subnormal float while D H / (4 H + n D)
    # is normal again, with the lost precision hidden; check it before the modulus. The
    # denominator is at least 4 H, a normal float.
    _computed(diameter_m * height_m, name="D H in modulus_m")
    return _computed(
        _cylinder_modulus(diameter_m, height_m, end_faces, contact_m), name="modulus_m"
    )


def _cylinder_volume(diameter_m: float, height_m: float) -> float:
    # V = pi D^2 H / 4, from left to right. The partial product pi D^2 can underflow to a
    # subnormal float while V is normal again (a tall, thin riser); check it.
    base = _computed(math.pi * diameter_m * diameter_m, name="pi D^2 in volume_m3")
    return _computed(base * height_m / 4.0, name="volume_m3")


_MAX_NUDGES: Final = 64
"""Bound on each pass of last-digit steps in :func:`_reach_modulus`. The closed form misses
the required modulus by a few rounding errors at most, so a handful of steps suffice in
the normal float range; the bound only stops the loop where the modulus underflows."""


def _reach_modulus(
    diameter_m: float,
    height_m: float,
    *,
    ratio: float,
    end_faces: int,
    contact_m: float,
    required_m: float,
) -> tuple[float, float]:
    # The closed form gives D and H whose float modulus can be a last digit below or above
    # the required one. Raise them by one float step at a time, each time the one that
    # keeps H / D closer to the ratio, until the modulus computed from them reaches it.
    # Then lower both by one float step while the modulus still reaches it, so that D and
    # H each one step smaller fall short.
    diameter, height = diameter_m, height_m
    nudges = 0
    while _cylinder_modulus(diameter, height, end_faces, contact_m) < required_m:
        if nudges == _MAX_NUDGES:
            raise ValueError(
                f"modulus_m = {_cylinder_modulus(diameter, height, end_faces, contact_m)} is "
                "outside the normal floating-point range: the inputs are too large or too small to "
                "compute it"
            )
        if height / diameter < ratio:
            height = math.nextafter(height, math.inf)
        else:
            diameter = math.nextafter(diameter, math.inf)
        nudges += 1
    for _ in range(_MAX_NUDGES):
        lower_diameter = math.nextafter(diameter, 0.0)
        lower_height = math.nextafter(height, 0.0)
        # A zero dimension has no modulus (0 / 0 for D = H = 0). Defensive only: D and H
        # start as normal floats, and _MAX_NUDGES steps down cannot reach zero from there.
        if lower_diameter == 0.0 or lower_height == 0.0:
            break
        # A riser narrower than its contact has no ring.
        if lower_diameter < contact_m:
            break
        if _cylinder_modulus(lower_diameter, lower_height, end_faces, contact_m) < required_m:
            break
        diameter, height = lower_diameter, lower_height
    return diameter, height


# ---------------------------------------------------------------------------
# 1. Modulus of a cylinder
# ---------------------------------------------------------------------------


def cylinder_modulus_m(
    diameter_m: float,
    height_m: float,
    *,
    top_cools: bool,
    bottom_cools: bool,
    contact_diameter_m: float | None = None,
) -> Result[float]:
    """Return the solidification modulus ``V/A`` of a cylinder, in meters.

    The lateral face always belongs to the cooling surface. Each end face belongs to it
    only when it gives off heat: the bottom of a top riser sits on the casting (a contact
    section, not a cooling surface), the top of a blind riser cools into the mold, while
    the top of an open riser under an insulating cover is taken as not cooling.

    ``bottom_cools=False`` is exact only when the whole base is on metal. On a riser neck,
    or on a pad narrower than the riser, the ring of the base around the contact cools too:
    pass ``bottom_cools=True`` and the diameter of the contact. Without the contact the
    modulus for ``True`` is too low, on the safe side for a riser, and that for ``False`` too
    high (for ``H = D`` with a cooling top, by 15 % at a contact of half the riser diameter).
    This is ``V/A`` only: the side of the neck is left out.

    Derivation, with ``n`` the number of cooling end faces (0, 1 or 2)::

        V = pi D^2 H / 4
        A = pi D H + n pi D^2 / 4
        M = V / A = (pi D^2 H / 4) / (pi D (4 H + n D) / 4) = D H / (4 H + n D)

    Checks: ``n = 0`` gives ``D / 4 = r / 2``, the modulus of an infinite cylinder; for
    ``H = D`` the modulus is ``D / 5`` with one cooling end face and ``D / 6`` with two.

    A contact of diameter ``d`` takes ``pi d^2 / 4`` from the cooling bottom, so that ``n``
    becomes ``n - (d / D)^2``. Checks: ``d = D`` gives the modulus with ``bottom_cools=False``;
    for ``H = D`` with a cooling top the modulus is ``D / (6 - (d / D)^2)``.

    Args:
        diameter_m: Diameter ``D`` of the cylinder.
        height_m: Height ``H`` of the cylinder.
        top_cools: Whether the top face is part of the cooling surface.
        bottom_cools: Whether the bottom face is part of the cooling surface.
        contact_diameter_m: Diameter ``d`` of the round part of the bottom that is on metal,
            such as the section of a riser neck. Only with ``bottom_cools=True``; without it
            the whole bottom cools.

    Returns:
        The modulus in ``"m"``. Pure geometry: no warnings and no source keys.

    Raises:
        ValueError: if a dimension is not a positive finite number, the contact is wider
            than the cylinder or given with ``bottom_cools=False``, or the dimensions are
            so large or small that the modulus or the partial product ``D H`` overflows or
            underflows.
        TypeError: if a dimension is not a number, or ``top_cools`` or ``bottom_cools`` is
            not a bool.
    """
    diameter = _positive(diameter_m, name="diameter_m")
    height = _positive(height_m, name="height_m")
    end_faces = _cooling_end_faces(top_cools=top_cools, bottom_cools=bottom_cools)
    contact = _contact(contact_diameter_m, bottom_cools=bottom_cools)
    if contact > diameter:
        raise ValueError(
            f"contact_diameter_m = {contact} must not be larger than diameter_m = {diameter}; for "
            "a riser with its whole base on metal use bottom_cools=False"
        )
    modulus = _checked_cylinder_modulus(diameter, height, end_faces, contact)
    return Result[float](value=modulus, unit="m")


# ---------------------------------------------------------------------------
# 2. Required riser modulus
# ---------------------------------------------------------------------------


def required_riser_modulus_m(
    zone_modulus_m: float,
    *,
    margin: float,
    basis: MarginBasis,
    source_keys: SourceKeys,
    chvorinov_exponent: float | None = None,
    chvorinov_exponent_source_keys: SourceKeys = (),
) -> Result[float]:
    """Return the smallest riser modulus ``M_R`` that feeds a zone of modulus ``M_C``.

    The riser has to solidify after the zone it feeds. The literature states the margin in
    two ways (literature review on risers, "DISCREPANCY"), so the caller chooses:

    * ``basis="modulus"``: the margin multiplies the modulus, ``M_R >= margin * M_C``;
    * ``basis="time"``: the margin multiplies the solidification time,
      ``t_R >= margin * t_C``. With Chvorinov's rule ``t = K M^n`` and the same ``K`` for
      the riser and the zone (same alloy and mold), ``K M_R^n >= margin * K M_C^n`` gives
      ``M_R >= margin^(1/n) * M_C``; for ``n = 2`` that is ``sqrt(margin) * M_C``, a
      smaller riser than the same margin on the modulus. The exponent ``n`` is a
      literature number too (sources give values from 1.5 to 2), so the caller passes it.

    The margin is a literature or foundry number, so it has no default: pass it with the
    BibTeX keys of its source. The same holds for the exponent on the ``"time"`` basis.

    Args:
        zone_modulus_m: Modulus ``M_C`` of the fed zone (hot spot or feeding zone). It is
            used as given. The contact with the riser takes cooling surface from the zone,
            so with the riser on it the zone has a higher modulus than the casting alone;
            this function does not correct for that, so the result is then too low.
        margin: Safety margin, dimensionless; 1 means no margin.
        basis: ``"modulus"`` or ``"time"``, see above.
        source_keys: BibTeX keys of the source of ``margin``; ``()`` when it has none.
        chvorinov_exponent: Exponent ``n`` of Chvorinov's rule, dimensionless. Required
            on the ``"time"`` basis; must be left out (``None``) on the ``"modulus"``
            basis, which does not use it. The value is not checked beyond being positive
            and has no validity range, because no source for one is known yet
            (TODO(source)): a mistyped ``n`` gives a wrong ``M_R`` without a warning.
        chvorinov_exponent_source_keys: BibTeX keys of the source of
            ``chvorinov_exponent``; ``()`` when it has none. Only on the ``"time"`` basis.

    Returns:
        ``M_R`` in ``"m"``, with the source keys of the margin (and of the exponent on the
        ``"time"`` basis) and these warnings, on :data:`MODULUS_MARGIN_QUANTITY` for the
        ``"modulus"`` basis and on :data:`TIME_MARGIN_QUANTITY` for the ``"time"`` basis:

        * ``out_of_range`` when ``margin < 1``: such a riser solidifies before the zone and
          cannot feed it; the message names the basis;
        * ``missing_source`` when ``source_keys`` is empty;
        * ``missing_source`` on :data:`CHVORINOV_EXPONENT_QUANTITY` on the ``"time"``
          basis when ``chvorinov_exponent_source_keys`` is empty.

    Raises:
        ValueError: if ``zone_modulus_m``, ``margin`` or ``chvorinov_exponent`` is not a
            positive finite number, ``basis`` is unknown, the exponent is missing on the
            ``"time"`` basis or given on the ``"modulus"`` basis, a source key is invalid,
            or the result overflows or underflows.
        TypeError: if ``zone_modulus_m``, ``margin`` or ``chvorinov_exponent`` is not a
            number, or source keys are a string.
    """
    zone_modulus = _positive(zone_modulus_m, name="zone_modulus_m")
    margin_value = _positive(margin, name="margin")
    keys = check_source_keys(source_keys, parameter="margin")
    exponent_keys = check_source_keys(
        chvorinov_exponent_source_keys, parameter="chvorinov_exponent"
    )
    if basis == "modulus":
        margin_quantity, margin_on = MODULUS_MARGIN_QUANTITY, "the modulus"
    elif basis == "time":
        margin_quantity, margin_on = TIME_MARGIN_QUANTITY, "the solidification time"
    else:
        raise ValueError(f"basis must be 'modulus' or 'time', got {basis!r}")

    warnings: list[RuleWarning] = []
    margin_warning = MODULUS_MARGIN_RANGE.check(margin_value, quantity=margin_quantity)
    if margin_warning is not None:
        warnings.append(
            margin_warning.model_copy(
                update={
                    "message": (
                        f"{margin_warning.message}: with a margin below 1 on {margin_on} "
                        "the riser solidifies before the zone it should feed"
                    )
                }
            )
        )
    if not keys:
        warnings.append(missing_source_warning(quantity=margin_quantity, value=margin_value))

    if basis == "modulus":
        if chvorinov_exponent is not None or exponent_keys:
            raise ValueError(
                "chvorinov_exponent is used only on the 'time' basis; leave it out on the "
                "'modulus' basis"
            )
        modulus_factor = margin_value
    elif basis == "time":
        if chvorinov_exponent is None:
            raise ValueError(
                "basis 'time' needs chvorinov_exponent, the exponent n of Chvorinov's rule"
            )
        exponent = _positive(chvorinov_exponent, name="chvorinov_exponent")
        try:
            modulus_factor = margin_value ** (1.0 / exponent)
        except OverflowError:
            modulus_factor = math.inf
        # A margin below 1 with a large 1 / n can make the factor subnormal, and a large
        # M_C would hide the lost precision in a normal result.
        modulus_factor = _computed(modulus_factor, name="margin^(1/n) in required_modulus_m")
        if not exponent_keys:
            warnings.append(
                missing_source_warning(quantity=CHVORINOV_EXPONENT_QUANTITY, value=exponent)
            )
        keys = tuple(dict.fromkeys((*keys, *exponent_keys)))

    return Result[float](
        value=_computed(modulus_factor * zone_modulus, name="required_modulus_m"),
        unit="m",
        warnings=tuple(warnings),
        source_keys=keys,
    )


# ---------------------------------------------------------------------------
# 3. Riser dimensions
# ---------------------------------------------------------------------------


class CylindricalRiser(BaseModel):
    """Dimensions of a cylindrical riser, in SI units.

    Attributes:
        diameter_m: Diameter ``D``.
        height_m: Height ``H``.
        volume_m3: Volume ``pi D^2 H / 4``.
        modulus_m: Modulus ``V/A`` with the cooling end faces, and the contact if
            there is one, that the riser was sized for.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    diameter_m: float
    height_m: float
    volume_m3: float
    modulus_m: float


def _diameter_on_contact(
    without_contact_m: float, modulus_m: float, ratio: float, end_faces: int, contact_m: float
) -> float:
    # The largest root of r D^3 - M (4 r + n) D^2 + M d^2 = 0, see size_cylindrical_riser. With
    # D_0 = M (4 r + n) / r, the diameter for d = 0, and x = D / D_0 it is x^3 - x^2 + q = 0,
    # q = (d / D_0)^2 / (4 r + n), whose largest root is x = (1 + 2 cos(t / 3)) / 3 with
    # cos(t) = 1 - 27 q / 2 (put 3 x - 1 = 2 c into 4 c^3 - 3 c = cos(t)).
    narrowest = _checked_cylinder_modulus(
        contact_m, _computed(ratio * contact_m, name="height_m"), end_faces, contact_m
    )
    if modulus_m < narrowest:
        raise ValueError(
            f"contact_diameter_m = {contact_m} is wider than the riser: a riser of that diameter "
            f"already has a modulus of {narrowest} m, above required_modulus_m = {modulus_m}. A "
            "narrower riser stands on metal with its whole base; use bottom_cools=False"
        )
    if modulus_m == narrowest:
        # The root below can be a wider riser of the same modulus (4 r + n < 3).
        return contact_m
    q = (contact_m / without_contact_m) ** 2 / (4.0 * ratio + end_faces)
    # cos(t) is at least -1 for M >= M_d; rounding can put it a last digit below.
    angle = math.acos(max(-1.0, 1.0 - 13.5 * q))
    root = without_contact_m * (1.0 + 2.0 * math.cos(angle / 3.0)) / 3.0
    root = max(root, contact_m)
    # A squat riser hardly wider than its contact (4 r + n near 3, M near M_d) has a modulus that
    # hardly depends on D. The root is then known to about half the digits only, too far off for
    # the single float steps of _reach_modulus: widen it by steps that double.
    step = math.ulp(root)
    while _cylinder_modulus(root, ratio * root, end_faces, contact_m) < modulus_m:
        root += step
        step *= 2.0
    return root


def size_cylindrical_riser(
    required_modulus_m: float,
    *,
    height_to_diameter: float,
    height_to_diameter_source_keys: SourceKeys,
    top_cools: bool,
    bottom_cools: bool,
    contact_diameter_m: float | None = None,
) -> Result[CylindricalRiser]:
    """Return the cylinder of a given ``H/D`` whose modulus reaches ``required_modulus_m``.

    With ``H = r D`` (``r`` the height-to-diameter ratio) the modulus of
    :func:`cylinder_modulus_m` becomes linear in ``D``::

        M = D (r D) / (4 r D + n D) = r D / (4 r + n)

    so the riser of modulus ``M`` has ``D = M (4 r + n) / r`` and ``H = r D = M (4 r + n)``.
    ``M`` grows strictly with ``D`` for a fixed ratio, so this is the smallest cylinder of
    that ratio whose modulus reaches ``M``. Rounding can leave the float modulus of these
    ``D`` and ``H`` a last digit below or above ``M``, so they are moved by single float
    steps, keeping ``H / D`` as close to ``r`` as the floats allow, to the smallest pair
    whose modulus computed from them (as :func:`cylinder_modulus_m` computes it) is at
    least ``M``: the returned ``modulus_m >= required_modulus_m`` holds exactly, and ``D``
    and ``H`` each one float step smaller fall short of ``M``. Pass the result of
    :func:`required_riser_modulus_m` as ``required_modulus_m`` and merge its warnings and
    source keys; this function adds only those of the ratio.

    With a contact of diameter ``d`` (:func:`cylinder_modulus_m`) the modulus is
    ``M = r D / (4 r + n - (d / D)^2)``, so ``D`` solves::

        r D^3 - M (4 r + n) D^2 + M d^2 = 0

    A riser as wide as its contact has the modulus ``M_d = r d / (4 r + n - 1)``. For
    ``M > M_d`` the left side is positive at ``D = 0`` and negative at ``D = d``: one root is
    negative, one is narrower than the contact, and the largest is the riser. For
    ``M < M_d`` a riser narrower than the contact is enough; it stands on metal with its
    whole base, and the contact is refused. For ``M = M_d`` the riser is as wide as its contact.

    For ``4 r + n < 3`` (a squat riser) the modulus first falls when the riser grows wider than
    its contact, because the ring it gains cools more than the volume it gains. So ``D`` jumps
    at ``M_d``: with ``r = 0.25`` and one cooling end face, from ``d`` to ``1.62 d``. The modulus
    reaches ``M`` with a contact too, but ``D`` is the smallest one, and ``H / D`` equal to
    ``r``, only up to rounding.

    The ratio depends on the riser type and the foundry practice, so it has no default:
    pass it with the BibTeX keys of its source.

    Args:
        required_modulus_m: Modulus the riser must have.
        height_to_diameter: Ratio ``r = H / D``, dimensionless.
        height_to_diameter_source_keys: BibTeX keys of the source of the ratio; ``()``
            when it has none.
        top_cools: Whether the top face of the riser is part of its cooling surface.
        bottom_cools: Whether the bottom face is part of it (not for a riser standing on
            the casting with its whole base).
        contact_diameter_m: Diameter ``d`` of the round part of the bottom that is on metal,
            such as the section of a riser neck. Only with ``bottom_cools=True``.
            See :func:`cylinder_modulus_m`.

    Returns:
        A :class:`CylindricalRiser`; the result unit ``"m"`` is that of its lengths (the
        volume is in ``m3``, as its name says). It carries the ratio's source keys and a
        ``missing_source`` warning on :data:`HEIGHT_TO_DIAMETER_QUANTITY` when there are
        none.

    Raises:
        ValueError: if ``required_modulus_m`` or ``height_to_diameter`` is not a positive
            finite number, a source key is invalid, the contact is not a positive finite
            number, is given with ``bottom_cools=False`` or is wider than the riser would
            be, or a dimension, the volume or a partial product (``D H``, ``pi D^2``)
            overflows or underflows.
        TypeError: if ``required_modulus_m``, ``height_to_diameter`` or
            ``contact_diameter_m`` is not a number, the source keys are a string, or
            ``top_cools`` or ``bottom_cools`` is not a bool.
    """
    modulus = _positive(required_modulus_m, name="required_modulus_m")
    ratio = _positive(height_to_diameter, name="height_to_diameter")
    keys = check_source_keys(height_to_diameter_source_keys, parameter="height_to_diameter")
    end_faces = _cooling_end_faces(top_cools=top_cools, bottom_cools=bottom_cools)

    contact = _contact(contact_diameter_m, bottom_cools=bottom_cools)

    height = _computed(modulus * (4.0 * ratio + end_faces), name="height_m")
    diameter = _computed(height / ratio, name="diameter_m")
    if contact > 0.0:
        diameter = _diameter_on_contact(diameter, modulus, ratio, end_faces, contact)
        height = _computed(ratio * diameter, name="height_m")
    # The float steps below compare moduli computed from D H; check it first.
    _computed(diameter * height, name="D H in modulus_m")
    diameter, height = _reach_modulus(
        diameter,
        height,
        ratio=ratio,
        end_faces=end_faces,
        contact_m=contact,
        required_m=modulus,
    )
    # A step past the largest float gives inf; the modulus and volume checks below catch it.
    riser = CylindricalRiser(
        diameter_m=_computed(diameter, name="diameter_m"),
        height_m=_computed(height, name="height_m"),
        volume_m3=_cylinder_volume(diameter, height),
        modulus_m=_checked_cylinder_modulus(diameter, height, end_faces, contact),
    )
    warnings: tuple[RuleWarning, ...] = ()
    if not keys:
        warnings = (missing_source_warning(quantity=HEIGHT_TO_DIAMETER_QUANTITY, value=ratio),)
    return Result[CylindricalRiser](value=riser, unit="m", warnings=warnings, source_keys=keys)


# ---------------------------------------------------------------------------
# 4. Feed volume
# ---------------------------------------------------------------------------


class FeedVolumeCheck(BaseModel):
    """The feed volume balance of a riser and the zone it feeds, in SI units.

    Attributes:
        available_m3: Volume the riser can give, ``eta V_R``.
        required_m3: Volume the fed zone and the riser need, ``beta (V_C + V_R)``.
        sufficient: Whether the riser satisfies the balance
            ``eta V_R >= beta (V_C + V_R)``. For ``eta > beta`` it is true when
            ``V_R >= minimum_riser_volume_m3`` (the balance solved exactly) or
            ``available_m3 >= required_m3``, so a riser of exactly the minimum volume
            passes even when rounding leaves ``available_m3`` a last digit below
            ``required_m3``; when it is false, ``available_m3 < required_m3``. Always
            false for ``eta <= beta``; then ``available_m3 <= required_m3``, and the two
            can be equal after rounding when ``V_C`` is too small next to ``V_R`` to
            change the floating-point result.
        minimum_riser_volume_m3: Smallest riser volume that satisfies the balance,
            ``beta V_C / (eta - beta)``; ``None`` when ``eta <= beta`` (then no riser of
            this efficiency is large enough).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    available_m3: float
    required_m3: float
    sufficient: bool
    minimum_riser_volume_m3: float | None


def riser_feed_volume_check(
    riser_volume_m3: float,
    fed_volume_m3: float,
    *,
    feed_efficiency: float,
    feed_efficiency_source_keys: SourceKeys,
    shrinkage: float,
    shrinkage_source_keys: SourceKeys,
) -> Result[FeedVolumeCheck]:
    """Check that the riser holds enough liquid metal for the shrinkage it has to feed.

    The balance, with ``V_R`` the riser volume, ``V_C`` the volume of the fed zone,
    ``beta`` the volumetric shrinkage of the alloy on solidification and ``eta`` the feed
    efficiency of the riser:

    * The riser and the zone shrink together. When the riser solidifies last (that is what
      the modulus criterion ensures), all the shrinkage of the system of riser and zone,
      ``beta (V_C + V_R)``, is drawn from the riser and ends up as the shrinkage cavity
      (pipe) in the riser.
    * ``eta`` is the largest fraction of the riser volume the pipe may take up before it
      reaches the casting (or its safety margin), so the riser can give ``eta V_R``.
    * The riser is large enough when ``eta V_R >= beta (V_C + V_R)``. Solved for ``V_R``,
      for ``eta > beta``: ``V_R >= beta V_C / (eta - beta)``. For ``eta <= beta`` the
      riser's own shrinkage already takes up all it can give, so no riser volume is enough.

    ``eta`` here includes the riser's own shrinkage in what the pipe may take up. A source
    that defines the efficiency net of the riser's own shrinkage (``V_R >= beta V_C / eta``)
    uses a different convention; convert its value before passing it. ``beta`` is a
    fraction of the solidifying volume, taken as the same for the riser and the zone.

    Both numbers depend on the alloy, the riser type and the sleeve, so they have no
    default: pass them with the BibTeX keys of their sources.

    Args:
        riser_volume_m3: Volume ``V_R`` of the riser.
        fed_volume_m3: Volume ``V_C`` of the zone the riser feeds.
        feed_efficiency: ``eta``, dimensionless, in ``(0, 1]``.
        feed_efficiency_source_keys: BibTeX keys of the source of ``eta``; ``()`` when it
            has none.
        shrinkage: ``beta``, dimensionless, in ``[0, 1)``; 0 means nothing to feed.
        shrinkage_source_keys: BibTeX keys of the source of ``beta``; ``()`` when it has
            none.

    Returns:
        A :class:`FeedVolumeCheck` in ``"m3"`` with the source keys of both parameters and
        these warnings:

        * ``out_of_range`` on :data:`FEED_VOLUME_RATIO_QUANTITY` when the riser is too
          small; its value is the ratio of available to required volume. The ratio is
          below 1, or exactly 1 (inside the ``valid_range`` of the warning) when the two
          volumes of a riser rejected for ``eta <= beta`` are equal after rounding, see
          :class:`FeedVolumeCheck`;
        * ``missing_source`` on :data:`FEED_EFFICIENCY_QUANTITY` or
          :data:`SHRINKAGE_QUANTITY` for a parameter without source keys.

    Raises:
        ValueError: if a volume is not positive and finite, ``feed_efficiency`` is not in
            ``(0, 1]``, ``shrinkage`` is not in ``[0, 1)``, a source key is invalid, or a
            computed volume overflows or underflows. A negative ``shrinkage`` (net
            expansion) is outside this balance.
        TypeError: if a volume, ``feed_efficiency`` or ``shrinkage`` is not a number, or
            source keys are a string.
    """
    riser_volume = _positive(riser_volume_m3, name="riser_volume_m3")
    fed_volume = _positive(fed_volume_m3, name="fed_volume_m3")
    efficiency = _positive(feed_efficiency, name="feed_efficiency")
    if efficiency > 1.0:
        raise ValueError(
            f"feed_efficiency = {feed_efficiency} is above 1: a riser cannot give more "
            "than its own volume"
        )
    beta = _non_negative(shrinkage, name="shrinkage")
    if beta >= 1.0:
        raise ValueError(f"shrinkage = {shrinkage} must be below 1 (a fraction of the volume)")
    efficiency_keys = check_source_keys(feed_efficiency_source_keys, parameter="feed_efficiency")
    shrinkage_keys = check_source_keys(shrinkage_source_keys, parameter="shrinkage")

    no_shrinkage = beta == 0.0
    available = _computed(efficiency * riser_volume, name="available_m3")
    required = _computed(
        beta * (fed_volume + riser_volume), name="required_m3", may_be_zero=no_shrinkage
    )
    minimum: float | None = None
    sufficient = False
    if efficiency > beta:
        # beta V_C can underflow to a subnormal float that a small eta - beta brings back
        # into the normal range; check it first.
        shrinking = _computed(
            beta * fed_volume,
            name="beta V_C in minimum_riser_volume_m3",
            may_be_zero=no_shrinkage,
        )
        minimum = _computed(
            shrinking / (efficiency - beta),
            name="minimum_riser_volume_m3",
            may_be_zero=no_shrinkage,
        )
        # Two float evaluations of the same inequality; either is enough, so that the
        # minimum this function returns passes when it is fed back in.
        sufficient = riser_volume >= minimum or available >= required
    check = FeedVolumeCheck(
        available_m3=available,
        required_m3=required,
        sufficient=sufficient,
        minimum_riser_volume_m3=minimum,
    )

    warnings: list[RuleWarning] = []
    if not sufficient:
        # required > 0 here (eta <= beta gives required >= beta V_R > 0), so the ratio is
        # finite.
        if minimum is None:
            remedy = (
                f"no riser volume is enough with feed_efficiency = {feed_efficiency} "
                f"not above shrinkage = {shrinkage}"
            )
        else:
            remedy = f"the riser needs at least {minimum} m3"
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=FEED_VOLUME_RATIO_QUANTITY,
                value=available / required,
                valid_range=FEED_VOLUME_RATIO_RANGE,
                message=(
                    f"the riser can give {available} m3 but the fed zone and the riser need "
                    f"{required} m3; {remedy}"
                ),
            )
        )
    if not efficiency_keys:
        warnings.append(missing_source_warning(quantity=FEED_EFFICIENCY_QUANTITY, value=efficiency))
    if not shrinkage_keys:
        warnings.append(missing_source_warning(quantity=SHRINKAGE_QUANTITY, value=beta))

    return Result[FeedVolumeCheck](
        value=check,
        unit="m3",
        warnings=tuple(warnings),
        source_keys=tuple(dict.fromkeys((*efficiency_keys, *shrinkage_keys))),
    )
