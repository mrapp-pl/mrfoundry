"""The foundry profile section of the report (ADR 0017).

The profiles under ``tests/fixtures/profiles/`` are fictitious: not a real foundry, every
value is made up.
"""

import shutil
from pathlib import Path

import pytest

from mrfoundry.core.constants import Confidence, Constant
from mrfoundry.core.profile import (
    Profile,
    ProfileQuery,
    ProfileResolver,
    ProjectOverride,
    Resolved,
    load_profile,
    profile_source_key,
)
from mrfoundry.core.validity import ValidityRange
from mrfoundry.report.profile_section import render_profile_section

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "profiles"
PROFILE_A = FIXTURES / "fictitious_foundry_a"
PROFILE_B = FIXTURES / "fictitious_foundry_b"
PUBLIC_MATERIALS = REPO_ROOT / "data" / "materials"

CALIBRATED = "a_loss_coefficient_steel_green_sand_filtered"
STEEL_A = "fictitious_steel_a"
STEEL_B = "fictitious_steel_b"
PRESET_A = "steel_unpressurized_filtered"
WARNING_TITLE = "Profile not released"


def load(directory: Path) -> Profile:
    return load_profile(directory, public_materials_dir=PUBLIC_MATERIALS)


@pytest.fixture(scope="module")
def profile_a() -> Profile:
    return load(PROFILE_A)


@pytest.fixture(scope="module")
def profile_b() -> Profile:
    return load(PROFILE_B)


def calibrated_a(profile_a: Profile) -> Resolved[float]:
    query = ProfileQuery(
        alloy_id=STEEL_A, system="unpressurized", filter="required", mold_type="a_green_sand"
    )
    resolved = ProfileResolver(profile_a).parameter("loss_coefficient", query, unit="1")
    assert resolved is not None
    assert resolved.entry.entry_key == CALIBRATED  # type: ignore[union-attr]
    return resolved


def test_released_profile_shows_header_and_no_warning(profile_a: Profile) -> None:
    out = render_profile_section(profile_a, [calibrated_a(profile_a)])
    assert profile_a.manifest.name in out
    assert "<code>fictitious_foundry_a</code>" in out
    assert "<th>Revision</th><td>2</td>" in out
    assert "<th>Status</th><td>released</td>" in out
    assert f"<code>{profile_a.content_hash}</code>" in out
    assert WARNING_TITLE not in out
    assert 'class="warnings"' not in out


def test_draft_profile_shows_warning(profile_b: Profile) -> None:
    resolved = ProfileResolver(profile_b).parameter(
        "loss_coefficient", ProfileQuery(alloy_id=STEEL_B), unit="1"
    )
    assert resolved is not None
    out = render_profile_section(profile_b, [resolved])
    assert "<th>Status</th><td>draft</td>" in out
    assert 'class="warnings"' in out
    assert WARNING_TITLE in out
    assert "has status draft" in out
    assert f"<code>{profile_b.content_hash}</code>" in out
    assert "<code>b_loss_coefficient_steel</code>" in out


def test_resolved_value_row(profile_a: Profile) -> None:
    resolved = calibrated_a(profile_a)
    out = render_profile_section(profile_a, [resolved])
    key = profile_source_key("fictitious_foundry_a", 2, CALIBRATED)
    assert key == f"profile:fictitious_foundry_a@r2#{CALIBRATED}"
    row = (
        "<tr><td><code>loss_coefficient</code></td>"
        f"<td><code>{CALIBRATED}</code></td>"
        "<td>0.122</td><td>1</td><td>profile</td>"
        f"<td>{resolved.entry.origin.value}</td>"  # type: ignore[union-attr]
        f"<td>{resolved.confidence.value}</td>"
        f"<td><code>{key}</code></td><td><ul>"
    )
    assert row in out
    for warning in resolved.result.warnings:
        assert f"<li><code>{warning.code.value}</code>: " in out


def test_other_layers_show_no_invented_fields(profile_a: Profile) -> None:
    # An override of mu states its mass basis and pour time definition (#719).
    override = ProjectOverride(
        parameter_id="loss_coefficient",
        value=0.15,
        unit="1",
        reason="test",
        author="test",
        date="2026-12-08",
        confidence=Confidence.MEDIUM,
        mass_basis="gross_poured",
        pour_time_definition="a_sqrt_mass_stopper_to_riser",
    )
    constant = Constant(
        id="fictitious_constant",
        value=2.5,
        unit="m",
        description="FICTITIOUS public constant.",
        confidence=Confidence.LOW,
        source="TODO(source)",
        valid_range=ValidityRange(min=1.0, max=3.0, unit="m"),
    )
    resolver = ProfileResolver(profile_a, constants={constant.id: constant}, overrides=[override])
    query = ProfileQuery(alloy_id=STEEL_A)
    by_override = resolver.parameter("loss_coefficient", query, unit="1")
    public = resolver.parameter("fictitious_constant", query, unit="m")
    assert by_override is not None
    assert public is not None
    out = render_profile_section(profile_a, [by_override, public])
    dash = "\N{EM DASH}"
    assert (
        f"<tr><td><code>loss_coefficient</code></td><td>{dash}</td><td>0.15</td><td>1</td>"
        f"<td>project_override</td><td>{dash}</td><td>medium</td><td>{dash}</td><td><ul>"
    ) in out
    assert (
        f"<tr><td><code>fictitious_constant</code></td><td>{dash}</td><td>2.5</td><td>m</td>"
        f"<td>public</td><td>{dash}</td><td>low</td><td>{dash}</td><td><ul>"
    ) in out
    assert "profile:" not in out
    assert out.count("<li><code>missing_source</code>: ") == 2


def test_preset_and_table_without_value(profile_a: Profile) -> None:
    resolver = ProfileResolver(profile_a)
    query = ProfileQuery(alloy_id=STEEL_A)
    preset = resolver.preset(PRESET_A, query)
    table = resolver.table_value("mass_time_chart", query, unit="s")
    assert preset is not None
    assert table is not None
    assert table.result.value is None
    out = render_profile_section(profile_a, [preset, table])
    preset_key = profile_source_key("fictitious_foundry_a", 2, PRESET_A)
    assert "<td>1.0, 1.11, 1.22</td><td>1</td><td>profile</td>" in out
    assert f"<code>{preset_key}</code>" in out
    assert "<td>no value</td><td>s</td><td>profile</td>" in out
    # The reason there is no value is shown with it, never silently dropped (rule 11).
    assert "<li><code>out_of_range</code>: mass_time_chart is a table over mass_kg" in out


def test_value_without_warnings(profile_a: Profile) -> None:
    value = calibrated_a(profile_a)
    clean = Resolved(
        id=value.id,
        result=value.result.model_copy(update={"warnings": ()}),
        layer=value.layer,
        confidence=value.confidence,
        entry=value.entry,
    )
    out = render_profile_section(profile_a, [clean])
    assert "<td>none</td></tr>" in out


def test_value_from_another_profile_is_refused(profile_a: Profile, profile_b: Profile) -> None:
    with pytest.raises(ValueError, match="not resolved against profile fictitious_foundry_b"):
        render_profile_section(profile_b, [calibrated_a(profile_a)])


def test_no_values(profile_a: Profile) -> None:
    assert "No resolved values." in render_profile_section(profile_a, [])


def test_profile_text_is_escaped(tmp_path: Path) -> None:
    directory = tmp_path / "profile"
    shutil.copytree(PROFILE_B, directory)
    manifest = directory / "profile.toml"
    text = manifest.read_text(encoding="utf-8")
    old = 'name = "Fictitious Foundry B (test fixture)"'
    assert old in text
    manifest.write_text(
        text.replace(old, 'name = "<script>alert(1)</script> & co"'), encoding="utf-8"
    )
    out = render_profile_section(load(directory), [])
    assert "<script>" not in out
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; co" in out


RLO = "\u202e"  # RIGHT-TO-LEFT OVERRIDE
RLI = "\u2067"  # RIGHT-TO-LEFT ISOLATE
PDF = "\u202c"  # POP DIRECTIONAL FORMATTING
PDI = "\u2069"  # POP DIRECTIONAL ISOLATE


def test_profile_text_closes_open_bidi_scopes(tmp_path: Path) -> None:
    # An open override or isolate in stored profile text would reorder the report text after
    # the field; the section closes it right after the field, as the rest of the report does.
    directory = tmp_path / "profile"
    shutil.copytree(PROFILE_B, directory)  # a draft: its name is not under a released hash
    manifest = directory / "profile.toml"
    text = manifest.read_text(encoding="utf-8")
    old = 'name = "Fictitious Foundry B (test fixture)"'
    assert old in text
    manifest.write_text(text.replace(old, f'name = "Foundry {RLO}B"'), encoding="utf-8")
    profile = load(directory)
    # Profile B has no pour time method record, which an override of mu would have to name
    # (#719); any override without a source gives the warning this test needs.
    override = ProjectOverride(
        parameter_id="riser_modulus_margin",
        value=1.15,
        unit="1",
        reason="test",
        author="test",
        date="2026-12-08",
        confidence=Confidence.MEDIUM,
    )
    resolver = ProfileResolver(profile, overrides=[override])
    value = resolver.parameter("riser_modulus_margin", ProfileQuery(alloy_id=STEEL_B), unit="1")
    assert value is not None
    assert value.result.warnings
    first = value.result.warnings[0]
    warned = Resolved(
        id=value.id,
        result=value.result.model_copy(
            update={"warnings": (first.model_copy(update={"message": f"note {RLI}x"}),)}
        ),
        layer=value.layer,
        confidence=value.confidence,
        entry=value.entry,
    )
    out = render_profile_section(profile, [warned])
    assert f"<th>Label</th><td>Foundry {RLO}B{PDF}</td>" in out
    assert f"<code>{first.code.value}</code>: note {RLI}x{PDI}</li>" in out


def test_text_without_bidi_controls_is_unchanged(profile_a: Profile) -> None:
    out = render_profile_section(profile_a, [calibrated_a(profile_a)])
    assert PDF not in out
    assert PDI not in out
    assert f"<th>Label</th><td>{profile_a.manifest.name}</td>" in out
