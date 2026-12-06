"""Deterministic Deal bot review.

The risk index is the average similarity of the top stored losses, clamped to
0–1. It is not a win probability. MEDDICC and stakeholder checks look for
phrases in the notes. A deal is stalled when it is still open and the newest
dated activity is older than the stall window.
"""

from datetime import date

from gtm_agents.deal_bot.state import MEDDICC_ELEMENTS, STAKEHOLDER_ROLES
from gtm_agents.domain import parse_day

# Phrases the synthetic notes and a careful CRM note actually use.
MEDDICC_PHRASES: dict[str, tuple[str, ...]] = {
    "metrics": ("over budget", "the number", "roi", "metric"),
    "economic_buyer": ("economic buyer", "finance at"),
    "decision_criteria": ("decision criteria", "product gap", "required routing"),
    "decision_process": ("decision process", "procurement", "legal redline", "security review"),
    "identify_pain": ("too expensive", "blocker", "poor fit", "pain"),
    "champion": ("champion", "sponsor"),
    "competition": (
        "competitor",
        "incumbent",
        "aperture",
        "knotwork",
        "brassline",
        "cindervault",
    ),
}

STAKEHOLDER_PHRASES: dict[str, tuple[str, ...]] = {
    "economic_buyer": ("economic buyer", "finance at"),
    "champion": ("champion", "sponsor"),
    "technical_buyer": ("technical buyer", "security team"),
    "procurement": ("procurement", "purchasing", "counsel"),
}

_ACTIONS = {
    "price": "Send a commercial comparison before the next pricing conversation.",
    "product_gap": "Confirm whether the missing capability is a commit or a walk-away.",
    "champion_left": "Find the person who replaced the champion before booking another meeting.",
    "security_compliance": "Ask the security reviewer which control is still open.",
    "procurement_block": "Put the open redline in front of procurement with an owner and a date.",
    "incumbent_renewal": "Ask when the incumbent term ends and what would reopen the switch.",
    "timing": "Put a dated follow-up on the calendar for the quarter they named.",
    "poor_fit": "Stop the cycle unless the use case in the notes is still in scope.",
    "no_decision": "Ask for a yes, a no, or a dated next step.",
    "implementation_effort": "Offer a smaller first rollout if the timeline is the blocker.",
}


def _corpus(deal: dict) -> str:
    parts = [deal.get("name") or "", deal.get("competitor") or ""]
    for activity in deal.get("activities") or []:
        parts.append(activity.get("subject") or "")
        parts.append(activity.get("body") or "")
    return "\n".join(parts).lower()


def _mentioned(corpus: str, phrases: tuple[str, ...]) -> bool:
    return any(phrase in corpus for phrase in phrases)


def score_risk(signals: list[dict]) -> tuple[float, list[str]]:
    """Average the top three similarities. Empty retrieval scores 0."""
    if not signals:
        return 0.0, []
    clamped = []
    for signal in signals[:3]:
        try:
            similarity = float(signal.get("similarity") or 0)
        except (TypeError, ValueError):
            similarity = 0.0
        clamped.append(min(1.0, max(0.0, similarity)))
    score = round(sum(clamped) / len(clamped), 3)
    drivers: list[str] = []
    for signal in signals:
        try:
            similarity = float(signal.get("similarity") or 0)
        except (TypeError, ValueError):
            similarity = 0.0
        if similarity < 0.2:
            continue
        reason = signal.get("primary_reason") or "unlabeled"
        account = signal.get("account") or signal.get("deal_id") or "a stored loss"
        shown = min(1.0, similarity)
        drivers.append(f"{reason} on {account} ({shown:.2f})")
        if len(drivers) == 3:
            break
    return score, drivers


def latest_activity(deal: dict) -> date | None:
    latest: date | None = None
    for activity in deal.get("activities") or []:
        day = parse_day(activity.get("occurred_at"))
        if day is not None and (latest is None or day > latest):
            latest = day
    return latest


def detect_stall(deal: dict, *, as_of: str, stall_days: int) -> tuple[bool | None, str | None]:
    """Open deals with no recent dated activity are stalled. Closed deals are not."""
    if deal.get("outcome") != "open":
        return False, "Closed deals are not checked for stall."
    today = parse_day(as_of)
    if today is None:
        return None, "as_of is not a date, so stall was not checked."
    window = stall_days if stall_days >= 0 else 14
    newest = latest_activity(deal)
    if newest is None:
        return True, "No dated activity on this open deal."
    age = (today - newest).days
    if age > window:
        return True, f"Last activity was {age} days before {today.isoformat()}."
    return False, f"Last activity was {age} days before {today.isoformat()}."


def meddicc_gaps(deal: dict) -> list[dict]:
    corpus = _corpus(deal)
    gaps = []
    for element in MEDDICC_ELEMENTS:
        if _mentioned(corpus, MEDDICC_PHRASES[element]):
            continue
        gaps.append(
            {
                "element": element,
                "status": "missing",
                "note": "No note mentions this element.",
            }
        )
    return gaps


def missing_stakeholders(deal: dict) -> list[str]:
    corpus = _corpus(deal)
    return [role for role in STAKEHOLDER_ROLES if not _mentioned(corpus, STAKEHOLDER_PHRASES[role])]


def next_action(
    deal: dict,
    *,
    risk_score: float | None,
    risk_drivers: list[str],
    stalled: bool | None,
    stall_reason: str | None,
    gaps: list[dict],
    missing_roles: list[str],
) -> str:
    account = deal.get("account") or "this account"
    if stalled is True:
        detail = stall_reason or "The last activity is outside the stall window."
        return f"Re-engage {account}. {detail}"
    if risk_score is not None and risk_score >= 0.2 and risk_drivers:
        reason = risk_drivers[0].split(" on ", 1)[0]
        mapped = _ACTIONS.get(reason)
        if mapped:
            return mapped
    if "champion" in missing_roles:
        return f"Name a champion at {account} before the next meeting."
    if gaps:
        element = str(gaps[0]["element"]).replace("_", " ")
        return f"Fill the MEDDICC gap on {element} before forecasting {account}."
    return f"No action from the current notes on {account}."
