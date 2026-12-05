"""Shared records for deals, extractions, and loss reasons.

Every company and person name that flows through the synthetic generator is fictional.
"""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


def parse_day(value: object) -> date | None:
    """Calendar day from an ISO date or datetime. Unparseable values are skipped."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    day = raw.split("T", 1)[0].split(" ", 1)[0]
    try:
        return date.fromisoformat(day)
    except ValueError:
        return None


LOSS_REASONS = (
    "price",
    "product_gap",
    "no_decision",
    "timing",
    "champion_left",
    "security_compliance",
    "implementation_effort",
    "poor_fit",
    "incumbent_renewal",
    "procurement_block",
)

LossReason = Literal[
    "price",
    "product_gap",
    "no_decision",
    "timing",
    "champion_left",
    "security_compliance",
    "implementation_effort",
    "poor_fit",
    "incumbent_renewal",
    "procurement_block",
]

DealOutcome = Literal["won", "lost", "open"]
ActivityKind = Literal["note", "email", "transcript"]
DealSource = Literal["synthetic", "hubspot", "memory"]

# Fictional vendors used in the sample corpus. The baseline extractor only
# recognizes these names. The LLM path can return any name it finds in the text.
KNOWN_COMPETITORS = ("Aperture", "Knotwork", "Brassline", "Cindervault")


class Activity(BaseModel):
    id: str
    kind: ActivityKind
    occurred_at: str
    author: str
    subject: str | None = None
    body: str


class Deal(BaseModel):
    """One CRM deal plus the notes, emails, and transcripts attached to it."""

    id: str
    name: str
    account: str
    segment: Literal["smb", "mid_market", "enterprise"]
    industry: str
    stage: str
    stage_lost: str | None = None
    outcome: DealOutcome
    amount: int
    currency: str = "USD"
    close_date: str
    owner: str
    competitor: str | None = None
    activities: list[Activity] = Field(default_factory=list)
    source: DealSource = "memory"
    # Labels belong to the eval set. Extractors must not read them.
    label_primary_reason: LossReason | None = None
    label_competitor: str | None = None

    def prompt_payload(self) -> dict:
        """Deal fields the model is allowed to see. Labels are omitted."""
        data = self.model_dump(mode="json")
        data.pop("label_primary_reason", None)
        data.pop("label_competitor", None)
        for activity in data["activities"]:
            body = activity.get("body") or ""
            if len(body) > 2000:
                activity["body"] = body[:2000]
        return data


class LossExtraction(BaseModel):
    """Structured win-loss read of a single deal."""

    outcome: DealOutcome
    primary_reason: LossReason | None = None
    secondary_reasons: list[LossReason] = Field(default_factory=list)
    competitor: str | None = None
    segment: str | None = None
    stage: str | None = None
    confidence: float = Field(ge=0, le=1)
    summary: str
    evidence: list[str] = Field(default_factory=list)
    risk_signals: list[str] = Field(default_factory=list)


# Short tags the Deal bot can match later. These describe the pattern, not a score.
SIGNAL_TAGS: dict[str, tuple[str, ...]] = {
    "price": ("discount pressure", "price objection"),
    "product_gap": ("missing capability", "competitor feature"),
    "no_decision": ("no decision", "status quo"),
    "timing": ("budget timing", "slipped close"),
    "champion_left": ("champion left", "single-threaded"),
    "security_compliance": ("security review", "compliance gap"),
    "implementation_effort": ("deployment effort", "services heavy"),
    "poor_fit": ("poor fit", "use case mismatch"),
    "incumbent_renewal": ("incumbent renewal", "displacement risk"),
    "procurement_block": ("procurement block", "legal redlines"),
}
