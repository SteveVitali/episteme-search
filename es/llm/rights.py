"""``prompt_rights``: the attribution every Claude call carries (spec Part 06 §6.1; Part 02 §2.5; REQ-A2-04, REQ-A3-10).

A caller names each document whose text the request holds with its ``ai_input`` as read with that text, or declares
``NO_DOCUMENT_CONTENT``. ``attributed`` is the check ``call_claude`` makes first: a missing, empty or denying
attribution, or one that does not name exactly the documents in the request, is a bug and not a user error, so it
refuses with 500 ``contract-violation`` before any reservation and any network call."""

from __future__ import annotations

from collections.abc import Sequence
from enum import Enum
from typing import Any, Final, Literal, NamedTuple
from uuid import UUID

from es.api.problems import ProblemError

__all__ = ["NO_DOCUMENT_CONTENT", "DocumentRight", "NoDocumentContent", "PromptRights", "attributed"]


class NoDocumentContent(Enum):
    TOKEN = "no_document_content"  # noqa: S105 -- a sentinel, not a credential


NO_DOCUMENT_CONTENT: Final = NoDocumentContent.TOKEN  # §6.1: for calls without article text; neither route uses it


class DocumentRight(NamedTuple):
    """One document and the ``ai_input`` read in the same statement as its text."""

    document_id: UUID
    ai_input: str


type PromptRights = Sequence[DocumentRight] | Literal[NoDocumentContent.TOKEN]


def _refused(why: str) -> ProblemError:
    return ProblemError("contract-violation", f"The model call was withheld: {why}.")


def attributed(prompt_rights: PromptRights | None, carried: Sequence[UUID]) -> tuple[DocumentRight, ...]:
    """``prompt_rights`` as the rows ``spend_calls`` records, or the refusal. ``carried`` are the documents whose text
    the request holds, as its builder recorded them."""
    rights: Any = prompt_rights  # checked at run time as well as by type: the argument guards article text
    if rights is NO_DOCUMENT_CONTENT:
        if carried:
            raise _refused("it declares no document content but holds some")
        return ()
    if not isinstance(rights, Sequence) or isinstance(rights, str | bytes) or not rights:
        raise _refused("its documents are not attributed")
    try:
        rows = tuple(DocumentRight(*entry) for entry in rights)
    except TypeError:
        raise _refused("its documents are not attributed") from None
    if any(row.ai_input != "allow" for row in rows):
        raise _refused("a document denies AI input")
    if [row.document_id for row in rows] != list(carried):
        raise _refused("its attribution does not match its documents")
    return rows
