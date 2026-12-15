"""log_error releases the tracebacks of the error and of every exception chained to it."""

import gc
import logging
import weakref
from collections.abc import Callable

import pytest

pytestmark = pytest.mark.gui


class _Payload:
    """A local of the failed frame; it must be freed once the error is logged."""


def _fail_inner(refs: list[weakref.ref[_Payload]]) -> None:
    payload = _Payload()
    refs.append(weakref.ref(payload))
    raise OSError("inner failure")


def _job_raising_from(refs: list[weakref.ref[_Payload]]) -> None:
    try:
        _fail_inner(refs)
    except OSError as exc:
        raise ValueError("outer failure") from exc


def _job_raising_while_handling(refs: list[weakref.ref[_Payload]]) -> None:
    try:
        _fail_inner(refs)
    except OSError:
        raise ValueError("outer failure")  # noqa: B904 - the implicit __context__ is the point


def _job_raising_a_group(refs: list[weakref.ref[_Payload]]) -> None:
    try:
        _fail_inner(refs)
    except OSError as exc:
        raise ExceptionGroup("several failures", [exc]) from None


@pytest.mark.parametrize(
    "job", [_job_raising_from, _job_raising_while_handling, _job_raising_a_group]
)
def test_a_local_of_a_chained_failed_frame_is_freed(
    job: Callable[[list[weakref.ref[_Payload]]], None], caplog: pytest.LogCaptureFixture
) -> None:
    from mrfoundry.app.error_texts import log_error

    refs: list[weakref.ref[_Payload]] = []
    try:
        job(refs)
    except Exception as caught:
        error = caught
    gc.collect()
    assert refs[0]() is not None, "the chained traceback should still hold the local"

    with caplog.at_level(logging.ERROR):
        log_error(logging.getLogger("test"), "the job", error)
    gc.collect()

    assert refs[0]() is None
    assert error.__traceback__ is None
    assert "inner failure" in caplog.text, "the chain is logged before it is released"


def test_a_cycle_in_the_chain_ends_the_walk() -> None:
    from mrfoundry.app.error_texts import log_error

    try:
        raise OSError("second")
    except OSError as caught:
        second = caught
    try:
        raise ValueError("first")
    except ValueError as caught:
        first = caught
    assert first.__traceback__ is not None
    assert second.__traceback__ is not None
    first.__context__ = second
    second.__context__ = first
    first.__cause__ = first

    log_error(logging.getLogger("test"), "the job", first)

    assert first.__traceback__ is None
    assert second.__traceback__ is None
