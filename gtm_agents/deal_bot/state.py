"""Typed state for the Deal bot.

Week 2 fills risk_score, stalled, meddicc_gaps, missing_stakeholders, and
next_best_action. This week those fields stay empty so a stub cannot be mistaken
for a score.
"""

import operator
from typing import Annotated, TypedDict

# Metrics, Economic buyer, Decision criteria, Decision process, Identify pain,
# Champion, Competition.
MEDDICC_ELEMENTS = (
    "metrics",
    "economic_buyer",
    "decision_criteria",
    "decision_process",
    "identify_pain",
    "champion",
    "competition",
)

STAKEHOLDER_ROLES = (
    "economic_buyer",
    "champion",
    "technical_buyer",
    "procurement",
)


class MeddiccGap(TypedDict):
    element: str
    status: str
    note: str


class DealBotState(TypedDict, total=False):
    deal_id: str
    deal: dict | None
    database_url: str
    retrieved_signals: list[dict]
    risk_score: float | None
    risk_drivers: list[str]
    stalled: bool | None
    stall_reason: str | None
    meddicc_gaps: list[MeddiccGap]
    missing_stakeholders: list[str]
    next_best_action: str | None
    status: str
    stub_log: Annotated[list[str], operator.add]
    errors: list[str]
