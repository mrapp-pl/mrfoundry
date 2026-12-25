"""The interface between the assistant and a language model, and a provider for tests.

A provider turns the conversation so far into the next turn of the model. It gets the
instructions, the messages and the tool definitions separately and must keep them separate:
the content of a :class:`ToolReply` is data and never becomes part of the instructions. It must
also pass on the ``outputSchema`` of the tools, or put it into their descriptions when the
model has no place for it: the units and the meaning of the output fields are there.

This package has no provider that calls a real model. :class:`ScriptedProvider` replays
recorded turns, so tests need no network and give the same result every time.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

__all__ = [
    "AssistantMessage",
    "LLMProvider",
    "Message",
    "ProgramMessage",
    "ProviderRequest",
    "ScriptExhaustedError",
    "ScriptedProvider",
    "ToolMessage",
    "ToolReply",
    "ToolRequest",
    "TurnEnd",
    "UserMessage",
]


@dataclass(frozen=True)
class UserMessage:
    """What the engineer wrote."""

    text: str


@dataclass(frozen=True)
class ProgramMessage:
    """What the program tells the model, for example why an answer was rejected.

    The engineer did not write it: a provider that has no place for such a message sends it as
    a message of the user that says so.
    """

    text: str


@dataclass(frozen=True)
class ToolRequest:
    """The model asks for one tool call. Nothing in it is checked yet."""

    request_id: str
    """Id the provider uses to match the reply; not the id of a record in the call log. It is
    not empty and unique within the turn: a provider without such ids makes them up."""
    name: str
    arguments: Any = field(default_factory=dict)
    """A mapping. When the model wrote arguments that are not a JSON object, whatever it wrote:
    the call then fails with an error that goes back to the model."""


class TurnEnd(StrEnum):
    """Why the model ended a turn."""

    COMPLETE = "complete"
    """It finished: with an answer, or to wait for tools."""
    TRUNCATED = "truncated"
    """It was cut off, e.g. at the limit of the output length."""
    REFUSED = "refused"
    """The model or its provider declined to go on."""


@dataclass(frozen=True)
class AssistantMessage:
    """One turn of the model: a text, tool requests, or both."""

    text: str = ""
    tool_requests: tuple[ToolRequest, ...] = ()
    end: TurnEnd = TurnEnd.COMPLETE
    provider_data: Any = None
    """Anything the provider needs back with this turn in the next request, such as signed
    reasoning. Only the provider that made the turn reads it."""


@dataclass(frozen=True)
class ToolReply:
    """What the model gets back for one :class:`ToolRequest`."""

    request_id: str
    content: str
    """JSON text."""
    is_error: bool


@dataclass(frozen=True)
class ToolMessage:
    """The replies to all requests of the turn before, in the same order."""

    replies: tuple[ToolReply, ...]
    log_length: int
    """Length of the call log before the first of these requests. For the program, not for the
    model: a call that was interrupted has no id in its reply."""


Message = UserMessage | ProgramMessage | AssistantMessage | ToolMessage


@dataclass(frozen=True)
class ProviderRequest:
    """Everything a provider gets for one turn."""

    instructions: str
    messages: tuple[Message, ...]
    tools: tuple[Mapping[str, Any], ...]
    """Definitions as :meth:`mrfoundry.assistant.tools.Tool.definition` returns them."""


class LLMProvider(Protocol):
    """A language model that can ask for tool calls."""

    def complete(self, request: ProviderRequest) -> AssistantMessage:
        """Return the next turn of the model."""
        ...


class ScriptExhaustedError(RuntimeError):
    """A :class:`ScriptedProvider` was asked for more turns than it has."""


class ScriptedProvider:
    """Replays recorded turns in order and keeps the requests it got, for tests."""

    def __init__(self, turns: Iterable[AssistantMessage]) -> None:
        self._turns = tuple(turns)
        self._requests: list[ProviderRequest] = []

    @property
    def requests(self) -> Sequence[ProviderRequest]:
        """The requests so far, the oldest first."""
        return tuple(self._requests)

    def complete(self, request: ProviderRequest) -> AssistantMessage:
        """Return the next recorded turn.

        Raises:
            ScriptExhaustedError: if there is none left.
        """
        index = len(self._requests)
        if index >= len(self._turns):
            raise ScriptExhaustedError(f"the script has only {len(self._turns)} turns")
        self._requests.append(request)
        return self._turns[index]
