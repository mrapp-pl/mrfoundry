"""Every number that a tool returns has a sentence that the number check accepts, or is listed."""

import re
import tomllib
from pathlib import Path

import pytest

from mrfoundry.assistant.call_log import CallLog
from mrfoundry.assistant.evaluation import build_context, load_scenarios
from mrfoundry.assistant.lexicon_types import AnswerLanguage
from mrfoundry.assistant.log_sources import LogSource, log_sources
from mrfoundry.assistant.number_validator import Verdict, check_answer
from mrfoundry.assistant.read_tools import read_only_registry
from mrfoundry.assistant.tools import execute

HERE = Path(__file__).parent
SENTENCES = tomllib.loads((HERE / "data" / "field_sentences.toml").read_text(encoding="utf-8"))
CASES = [(tool, path) for tool, fields in SENTENCES.items() for path in fields]

NOT_NAMEABLE = re.compile(
    # Lengths of lists that are no parts of the casting: coordinates, source keys, warnings.
    r"(?!/(?:necks|zones|ingates|hot_spots)#count).*#count"
    r"|warnings/.*"  # the limits of a warning; tested in test_number_validator.py
    r"|/entered/.*"  # what the engineer entered; the results repeat what matters
    r"|.*(?:point_m|position_m|bounds_max_m|bounds_min_m|mold_top)/\*"  # a coordinate has no words
    r"|.*_above_gate_m"  # "12 mm above the gate" reads as a comparison
    # Numbers on the grid and the mesh.
    r"|/(?:triangle_count|regional_maxima|min_voxels_across_wall|voxels_across_thinnest_wall)"
    r"|/peak_to_mean_flow_ratio"
)
"""Fields that no answer can state. The model must leave them out."""

type Fields = dict[tuple[str, str], tuple[CallLog, LogSource]]


@pytest.fixture(scope="module")
def fields(tmp_path_factory: pytest.TempPathFactory) -> Fields:
    registry = read_only_registry()
    found: Fields = {}
    for name, file in load_scenarios(HERE / "scenarios").files.items():
        context = build_context(file.setup, tmp_path_factory.mktemp(name))
        calls = [call for scenario in file.scenario for call in scenario.calls]
        for tool, arguments in {
            (tool, repr(call.arguments)): (tool, call.arguments)
            for call in calls
            for tool in call.any_of
        }.values():
            log = CallLog()
            execute(registry, log, context, tool, arguments)
            for source in log_sources(log):
                if not source.is_input:
                    path = re.sub(r"/\d+(?=/|#|$)", "/*", source.path)
                    found.setdefault((tool, path), (log, source))
    return found


def test_every_field_is_known(fields: Fields) -> None:
    unnamed = {key for key in fields if not NOT_NAMEABLE.fullmatch(key[1])}
    assert unnamed == set(CASES)


@pytest.mark.parametrize(("tool", "path"), CASES)
@pytest.mark.parametrize("language", ["en", "pl"])
def test_a_plain_sentence_states_the_field(
    tool: str, path: str, language: AnswerLanguage, fields: Fields
) -> None:
    log, source = fields[tool, path]
    text = SENTENCES[tool][path][language == "pl"]
    if not text:
        pytest.xfail("the word is in the log only, so another language cannot name the field")
    part = [n for name, n in source.labels if name in ("zone", "ingate", "neck")]
    unit = "" if source.unit == "1" else f" {source.unit}"
    value = f"{source.value}{unit}"
    if language == "pl":
        value = value.replace(".", ",")
    result = check_answer(
        text.format(value=value, n=part[0] if part else 0), log=log, language=language
    )
    assert [n.verdict for n in result.numbers if n.verdict is not Verdict.NOT_A_RESULT] in (
        [Verdict.SOURCED],
        [Verdict.ENTERED],
    ), result.explanation()
