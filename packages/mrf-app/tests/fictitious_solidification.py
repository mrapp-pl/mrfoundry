"""A FICTITIOUS foundry profile and input file for the tests of ``mrf solidify``.

Every value is made up, chosen for short runs. None of it is material data, and none of it may be
copied into ``data/materials`` or a real profile. The source keys name no real source.
"""

from pathlib import Path

ALLOY, SAND, CHILL = "fictitious_alloy", "fictitious_sand", "fictitious_chill"

_ENTRY = """
description = "FICTITIOUS."
confidence = "{confidence}"
origin = "literature"
source = {{ bibtex_key = "Fake2000", page = "1" }}
"""

_UNITS = {
    "density_solid_kg_per_m3": "kg/m3",
    "latent_heat_j_per_kg": "J/kg",
    "melting_temperature_k": "K",
    "heat_transfer_coefficient_w_per_m2_k": "W/(m2*K)",
    "specific_heat_j_per_kg_k": "J/(kg*K)",
    "thermal_conductivity_w_per_m_k": "W/(m*K)",
}


def _property(name: str, value: float) -> str:
    unit = _UNITS[name]
    extra = "at_temperature_k = 300.0\n" if name.startswith("density") else ""
    # The format caps the confidence of a contact coefficient.
    confidence = "low" if name.startswith("heat_transfer") else "medium"
    return (
        f'\n[[properties]]\nproperty = "{name}"\nvalue = {value}\nunit = "{unit}"\n{extra}'
        f'valid_range = {{ min = 0.0, max = 1.0e9, unit = "{unit}" }}'
        + _ENTRY.format(confidence=confidence)
    )


def _table(name: str, value: float) -> str:
    return (
        f'\n[[tables]]\nproperty = "{name}"\nunit = "{_UNITS[name]}"\n'
        f"temperature_k = [200.0, 2500.0]\nvalues = [{value}, {value}]"
        + _ENTRY.format(confidence="medium")
    )


def _parameter(name: str, value: float) -> str:
    return f"""
[[parameters]]
id = "{name}"
entry_id = "fake_{name}"
value = {value}
unit = "K"
valid_range = {{ min = 200.0, max = 2500.0, unit = "K" }}
description = "FICTITIOUS."
confidence = "medium"
origin = "foundry_practice"
author = "FA"
date = "2026-12-01"
reason = "FICTITIOUS test value."
"""


def write_profile(folder: Path, *, temperatures: bool = False, contact: bool = True) -> Path:
    """Write the draft profile to ``folder``, with the two temperatures if asked for."""
    materials = folder / "materials"
    materials.mkdir(parents=True)
    (folder / "profile.toml").write_text(
        """# FICTITIOUS foundry profile for tests. Every value is made up.
id = "fictitious_solidification"
name = "Fictitious solidification (test)"
schema_version = 1
revision = 1
status = "draft"
date = "2026-12-01"
authors = ["Fixture Author"]

[[changelog]]
revision = 1
date = "2026-12-01"
author = "Fixture Author"
summary = "FICTITIOUS first revision."
""",
        "utf-8",
    )
    (folder / "refs.bib").write_text(
        "@misc{Fake2000,\n  title = {FICTITIOUS source of a test},\n  year = {2000},\n}\n", "utf-8"
    )
    head = '# FICTITIOUS\nid = "{id}"\ndescription = "FICTITIOUS material of a test."\n'
    density, latent = "density_solid_kg_per_m3", "latent_heat_j_per_kg"
    heat, conductivity = "specific_heat_j_per_kg_k", "thermal_conductivity_w_per_m_k"
    (materials / f"{ALLOY}.toml").write_text(
        head.format(id=ALLOY)
        + 'kind = "alloy"\nfamily = "cast_steel"\nthermal_model = "cp_latent"\n'
        + _property(density, 1000.0)
        + _property(latent, 5.0e4)
        + _property("melting_temperature_k", 800.0)
        + _table(heat, 100.0)
        + _table(conductivity, 10.0),
        "utf-8",
    )
    for mold, conductivity_value in ((SAND, 1.0), (CHILL, 50.0)):
        (materials / f"{mold}.toml").write_text(
            head.format(id=mold)
            + 'kind = "mold"\n'
            + _property(density, 1000.0)
            + _table(heat, 1000.0)
            + _table(conductivity, conductivity_value),
            "utf-8",
        )
        if contact:
            name = f"contact_{mold}"
            (materials / f"{name}.toml").write_text(
                head.format(id=name)
                + f'kind = "interface"\nalloy_id = "{ALLOY}"\nmold_id = "{mold}"\n'
                + _property("heat_transfer_coefficient_w_per_m2_k", 1000.0),
                "utf-8",
            )
    if temperatures:
        process = folder / "process"
        process.mkdir()
        (process / "temperatures.toml").write_text(
            "# FICTITIOUS\n"
            + _parameter("pouring_temperature_target_k", 1000.0)
            + _parameter("initial_mold_temperature_k", 300.0),
            "utf-8",
        )
    return folder


INPUTS = f"""# FICTITIOUS values of a test
end_time_s = 1000.0
sand_material = "{SAND}"
pour_temperature_k = {{ value = 1000.0, source_keys = ["FakePour2000"] }}
mold_temperature_k = {{ value = 300.0, source_keys = ["FakeMold2000"] }}
sand_thickness_m = 0.02
spacing_m = 0.005
"""
