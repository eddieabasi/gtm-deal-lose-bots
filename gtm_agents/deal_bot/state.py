"""Typed state for the Deal bot.

risk_score is a similarity index against stored losses. stalled, meddicc_gaps,
missing_stakeholders, and next_best_action come from the rules in review.py.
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
    as_of: str
    stall_days: int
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
