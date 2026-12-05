"""Loss-reason extraction.

The heuristic is the offline baseline CI runs. With `GTM_EXTRACTOR=llm` (or `auto`
and an `XAI_API_KEY`), the same schema is filled by ChatXAI structured output.
Phrase order is the tie-break: the first matching rule wins.
"""

import json
import re

from langchain_core.messages import HumanMessage, SystemMessage

from gtm_agents.domain import KNOWN_COMPETITORS, LOSS_REASONS, SIGNAL_TAGS, Deal, LossExtraction
from gtm_agents.errors import ExtractionError

# Earlier rules win when a note contains more than one cue.
PHRASE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("champion_left", ("champion left", "sponsor left")),
    ("security_compliance", ("security review failed", "compliance blocked")),
    ("product_gap", ("product gap", "do not support")),
    ("implementation_effort", ("implementation effort", "too long to deploy")),
    ("procurement_block", ("procurement blocked", "legal redlines")),
    ("incumbent_renewal", ("renewed the incumbent",)),
    ("price", ("too expensive", "over budget")),
    ("timing", ("revisit next quarter", "timing loss")),
    ("poor_fit", ("not a fit", "poor fit")),
    ("no_decision", ("no decision", "status quo")),
)

SYSTEM_PROMPT = """You are a win-loss analyst for a revenue team.

Read the CRM deal and its notes, emails, and call transcripts. Return only what the text supports.

Rules:
- Do not invent quotes, competitors, stakeholders, or reasons.
- The CRM outcome is given. Do not contradict it. A won or open deal has primary_reason null.
- For a lost deal, set primary_reason to one of: {reasons}.
  Use null when the text does not support a reason.
- competitor is the other vendor named in the text, or null.
- evidence quotes must be copied from the activities, at most three short excerpts.
- risk_signals are short phrases a live-deal copilot could watch for. Do not invent a numeric score.
""".format(reasons=", ".join(LOSS_REASONS))


def combined_text(deal: Deal) -> str:
    return "\n".join(activity.body for activity in deal.activities)


def match_reason(text: str) -> tuple[str, str] | None:
    """Return (reason, phrase) for the first canonical phrase in `text`."""
    lowered = text.lower()
    for reason, phrases in PHRASE_RULES:
        for phrase in phrases:
            if phrase in lowered:
                return reason, phrase
    return None


def find_competitor(text: str) -> str | None:
    for name in KNOWN_COMPETITORS:
        if re.search(rf"\b{re.escape(name)}\b", text, flags=re.IGNORECASE):
            return name
    return None


def _snippet(text: str, phrase: str) -> str:
    lowered = text.lower()
    index = lowered.find(phrase.lower())
    if index < 0:
        snippet = text.strip()
    else:
        start = max(0, index - 50)
        end = min(len(text), index + len(phrase) + 70)
        if start > 0:
            space = text.find(" ", start)
            if space != -1 and space < index:
                start = space + 1
        if end < len(text):
            space = text.rfind(" ", index + len(phrase), end)
            if space != -1:
                end = space
        snippet = text[start:end].strip()
        if start > 0:
            snippet = "..." + snippet
        if end < len(text):
            snippet = snippet + "..."
    return snippet[:180]


def _evidence(deal: Deal, phrase: str) -> list[str]:
    quotes: list[str] = []
    for activity in deal.activities:
        if phrase.lower() in activity.body.lower():
            quotes.append(_snippet(activity.body, phrase))
        if len(quotes) == 3:
            break
    return quotes


class HeuristicExtractor:
    """Deterministic extractor. This is what CI and the default dry run use."""

    name = "heuristic"

    def extract(self, deal: Deal) -> LossExtraction:
        if deal.outcome == "won":
            return LossExtraction(
                outcome="won",
                primary_reason=None,
                segment=deal.segment,
                stage=deal.stage,
                confidence=0.95,
                summary=f"{deal.account} closed won.",
            )
        if deal.outcome == "open":
            return LossExtraction(
                outcome="open",
                primary_reason=None,
                segment=deal.segment,
                stage=deal.stage,
                confidence=0.4,
                summary=f"{deal.account} is still open.",
            )
        text = combined_text(deal)
        matched = match_reason(text)
        competitor = find_competitor(text)
        stage = deal.stage_lost or deal.stage
        if matched is None:
            return LossExtraction(
                outcome="lost",
                primary_reason=None,
                competitor=competitor,
                segment=deal.segment,
                stage=stage,
                confidence=0.25,
                summary=f"{deal.account} closed lost without a clear reason in the notes.",
            )
        reason, phrase = matched
        signals = list(SIGNAL_TAGS[reason])
        if competitor:
            signals.append("competitor mentioned")
        return LossExtraction(
            outcome="lost",
            primary_reason=reason,  # type: ignore[arg-type]
            competitor=competitor,
            segment=deal.segment,
            stage=stage,
            confidence=0.86,
            summary=f"{deal.account} lost at {stage} primarily due to {reason.replace('_', ' ')}.",
            evidence=_evidence(deal, phrase),
            risk_signals=signals,
        )


class LlmExtractor:
    """ChatXAI structured-output extractor. The chat model is injectable for tests."""

    name = "llm"

    def __init__(self, chat, *, reasoning_effort: str | None = None) -> None:
        self._chat = chat
        self._reasoning_effort = reasoning_effort

    def extract(self, deal: Deal) -> LossExtraction:
        structured = self._chat.with_structured_output(LossExtraction)
        payload = deal.prompt_payload()
        messages = [
            SystemMessage(content=SYSTEM_PROMPT),
            HumanMessage(content=json.dumps(payload, indent=2)),
        ]
        kwargs = {}
        if self._reasoning_effort:
            kwargs["reasoning_effort"] = self._reasoning_effort
        try:
            result = structured.invoke(messages, **kwargs)
        except Exception as exc:
            raise ExtractionError(f"ChatXAI extraction failed for {deal.id}.") from exc
        if isinstance(result, LossExtraction):
            extraction = result
        elif isinstance(result, dict):
            extraction = LossExtraction.model_validate(result)
        else:
            raise ExtractionError(f"Unexpected extraction type for {deal.id}: {type(result)!r}.")
        # CRM outcome and structure win over a contradictory model guess.
        extraction.outcome = deal.outcome
        extraction.segment = deal.segment
        if deal.outcome == "lost":
            extraction.stage = deal.stage_lost or deal.stage
        else:
            extraction.primary_reason = None
            extraction.stage = deal.stage
        return extraction


def build_extractor(settings, chat=None):
    """Pick the extractor. `auto` uses the LLM only when XAI_API_KEY is set."""
    from gtm_agents.llm import build_chat_model

    mode = settings.gtm_extractor
    if mode == "heuristic" or (mode == "auto" and not settings.xai_api_key):
        return HeuristicExtractor()
    if mode in {"llm", "auto"}:
        model = chat if chat is not None else build_chat_model(settings)
        return LlmExtractor(model, reasoning_effort=settings.xai_reasoning_effort)
    raise ExtractionError(f"Unknown extractor mode {mode!r}.")


def attach_deal(deal: Deal, extraction: LossExtraction) -> dict:
    """Merge the extraction with CRM fields the clusters and the store need."""
    payload = extraction.model_dump(mode="json")
    payload["deal_id"] = deal.id
    payload["account"] = deal.account
    payload["amount"] = deal.amount
    payload["industry"] = deal.industry
    payload["close_date"] = deal.close_date
    payload["segment"] = deal.segment
    if deal.outcome == "lost":
        payload["stage"] = deal.stage_lost or deal.stage
    else:
        payload["stage"] = deal.stage
        payload["primary_reason"] = None
    return payload
