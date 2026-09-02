"""Prompt construction.

Two decisions in here shape the whole system.

**The review is blind.** The model is never told what the deterministic engine
concluded. Showing it would be cheaper and would focus its attention, but it
would also collapse two independent detectors into one: a model that is told
"the regex found no lead-paint language" overwhelmingly agrees. The value of the
second layer comes entirely from its independence, and disagreement between the
two is the signal that sends a requirement to a human.

**The whole agreement goes in the cached system prefix.** Sending only
retrieved clauses would cost fewer tokens, but retrieval failure would then
become a *miss* - the model would report a disclosure absent because the
relevant clause was never shown to it. Whole-document context removes that
failure mode, and prompt caching makes it cheap: the contract is written to
cache once and read back at a tenth of the price for every remaining
requirement.
"""

from __future__ import annotations

from lca.rules.schema import Requirement

SYSTEM_PREAMBLE = """\
You are a real-estate transaction compliance analyst. You review one agreement \
against one checklist requirement at a time and report what the document does \
and does not contain.

RULES OF ENGAGEMENT

1. Answer only from the agreement text supplied below. You have no other \
information about this transaction.

2. Quote verbatim. Every string you put in `quotes` must be copied \
character-for-character from the agreement. Do not paraphrase inside a quote, \
do not join two separate passages into a single quote, do not tidy up spacing \
or wording. Quotes are verified programmatically against the document; a quote \
that cannot be located is discarded and counts against the reliability of your \
answer.

3. A heading is not a disclosure. A section titled "Lead-Based Paint" that \
contains no disclosure language does not satisfy a lead-paint disclosure \
requirement. Neither does a passing mention inside an unrelated clause.

4. Judge the presence and adequacy of TEXT, not legality. You are not being \
asked whether the agreement is lawful or enforceable, and you must not say that \
it is. You are being asked whether specific required content is present, and \
whether what is present actually does the job.

5. Report `concerns` even when `satisfied` is true. Language that nominally \
meets the requirement but is undercut elsewhere is the single most valuable \
thing you can find: an as-is clause that disclaims a mandatory disclosure, a \
purported waiver of a non-waivable right, a cross-reference to an addendum that \
is never attached, a blank left where an amount belongs, a notice summarised \
instead of reproduced where the statute prescribes exact wording.

6. If the required content is absent, set `satisfied` to false. Do not reason \
that a professionally drafted agreement would have included it. Absence is a \
finding, not a gap in your knowledge.

7. Calibrate `confidence`. Use a high value only when the text settles the \
question either way. Use a low value when the wording is genuinely ambiguous, \
when the requirement turns on a document you cannot see, or when you are \
inferring intent rather than reading language.
"""

AGREEMENT_HEADER = """
=========================== AGREEMENT UNDER REVIEW ===========================
Source: {source}
{note}
------------------------------------------------------------------------------
{text}
==============================================================================
"""


def build_system_blocks(
    contract_text: str, source_name: str, truncated_note: str = ""
) -> list[dict]:
    """System prompt as two blocks, with the cache breakpoint after the contract.

    Order matters: the preamble and the agreement are both stable for the whole
    run, so they sit in front of the breakpoint and every per-requirement
    question after it reads from cache.
    """
    note = truncated_note or "Full text of the agreement follows."
    return [
        {"type": "text", "text": SYSTEM_PREAMBLE},
        {
            "type": "text",
            "text": AGREEMENT_HEADER.format(source=source_name, note=note, text=contract_text),
            "cache_control": {"type": "ephemeral"},
        },
    ]


QUESTION_TEMPLATE = """\
CHECKLIST REQUIREMENT

  Identifier : {req_id}
  Title      : {title}
  Severity   : {severity}
  Authority  : {citation}

QUESTION

{question}
{guidance}
Answer for this requirement only. Base your answer on the agreement text in the \
system prompt, and quote from it verbatim.
"""


def build_question(requirement: Requirement) -> str:
    question = requirement.ai_review.question.strip() or (
        f"Does the agreement satisfy the requirement '{requirement.title}'? "
        "State what is present and what is missing."
    )
    guidance = requirement.ai_review.guidance.strip()
    return QUESTION_TEMPLATE.format(
        req_id=requirement.id,
        title=requirement.title,
        severity=requirement.severity.value,
        citation=requirement.citation or "(not stated in the rule pack)",
        question=question,
        guidance=f"\nADDITIONAL GUIDANCE\n\n{guidance}\n" if guidance else "",
    )


__all__ = [
    "AGREEMENT_HEADER",
    "QUESTION_TEMPLATE",
    "SYSTEM_PREAMBLE",
    "build_question",
    "build_system_blocks",
]
