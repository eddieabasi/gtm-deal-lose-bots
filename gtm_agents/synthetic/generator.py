"""Seeded generator for a fictional CRM week.

Account names, owner names, and competitors are made up. The loss-reason phrases
are the vocabulary the deterministic extractor is locked to. See `lose_bot.extract`.
"""

import json
import random
from datetime import date, timedelta
from pathlib import Path

from gtm_agents.domain import LOSS_REASONS, Activity, Deal

DEFAULT_SEED = 7
DEFAULT_COUNT = 28
DEFAULT_AS_OF = date(2026, 12, 5)

# (account, industry, segment). All fictional.
ACCOUNTS: tuple[tuple[str, str, str], ...] = (
    ("Halcyon Metering", "manufacturing", "mid_market"),
    ("Pebblehorn Logistics", "logistics", "enterprise"),
    ("Morrow Clinics", "healthcare_it", "enterprise"),
    ("Cinderwheel Robotics", "manufacturing", "mid_market"),
    ("Kettle and Kite Goods", "cpg", "smb"),
    ("Redcedar Payments", "fintech", "enterprise"),
    ("Fernwhistle Learning", "education", "smb"),
    ("Glassharbor Hotels", "hospitality", "mid_market"),
    ("Dunewell Energy", "climate_tech", "enterprise"),
    ("Oakmint Software", "b2b_software", "mid_market"),
    ("Brightparcel", "logistics", "smb"),
    ("Lowtide Mutual", "fintech", "mid_market"),
    ("Kindling People Ops", "b2b_software", "smb"),
    ("Reedloom Textiles", "manufacturing", "smb"),
    ("Yellowspine Analytics", "b2b_software", "enterprise"),
    ("Cobalt Pantry", "cpg", "smb"),
    ("Quillstack Media", "b2b_software", "mid_market"),
    ("Sableford Mutual", "fintech", "enterprise"),
)

OWNERS = (
    "Amina Okonkwo",
    "Luis Herrera",
    "Priya Raman",
    "Jonah Ellis",
    "Greta Holm",
    "Samir Qureshi",
)

LOST_STAGES = ("discovery", "qualification", "evaluation", "proposal", "negotiation")

# Reasons whose sample notes name a competitor.
COMPETITOR_REASONS = frozenset({"price", "product_gap", "incumbent_renewal"})

AMOUNT_RANGES = {
    "smb": (12_000, 40_000),
    "mid_market": (40_000, 120_000),
    "enterprise": (120_000, 480_000),
}

# Two notes per reason. Each includes that reason's canonical phrase and none of
# the phrases that the baseline checks earlier. See PHRASE_RULES in extract.py.
TEMPLATES: dict[str, tuple[str, str]] = {
    "champion_left": (
        "Our champion left {account} last month. The sponsor left with no named "
        "replacement, and the evaluation stopped.",
        "The sponsor left during planning at {account}. Once the champion left, "
        "nobody would restart the review.",
    ),
    "security_compliance": (
        "{account} stopped the deal after the security review failed. Their "
        "compliance blocked a rollout without a current report.",
        "The security team at {account} said the security review failed on logging "
        "and key management. That compliance blocked any further meetings.",
    ),
    "product_gap": (
        "{account} called the missing audit export a product gap. We do not support "
        "the workflow {competitor} showed them.",
        "The team at {account} listed a product gap in approvals. We do not support "
        "their required routing, and {competitor} does.",
    ),
    "implementation_effort": (
        "{account} said the implementation effort was the blocker. It was too long "
        "to deploy before their peak season, so they walked away.",
        "Services scoped the rollout for {account} and the implementation effort "
        "lost the deal. They said it was too long to deploy this year.",
    ),
    "procurement_block": (
        "Purchasing at {account} said procurement blocked the agreement. The legal "
        "redlines sat unanswered for three weeks.",
        "{account} was ready to buy until procurement blocked the vendor record. "
        "Counsel sent legal redlines we could not close this month.",
    ),
    "incumbent_renewal": (
        "{account} renewed the incumbent {competitor} before our proposal reached "
        "counsel. The switch never started.",
        "A late call confirmed {account} renewed the incumbent. {competitor} holds "
        "the contract through next year.",
    ),
    "price": (
        "Finance at {account} said we were too expensive next to {competitor}. They "
        "were over budget and took the lower quote.",
        "{account} said the package was too expensive. The team was over budget, "
        "and {competitor} won the comparison.",
    ),
    "timing": (
        "{account} asked to revisit next quarter. This was a timing loss: the "
        "project is funded in the spring, not now.",
        "The close slipped because {account} called it a timing loss. They will "
        "revisit next quarter after the planning cycle.",
    ),
    "poor_fit": (
        "Discovery showed {account} was not a fit. They described a poor fit "
        "between our workflow and how their reps sell.",
        "{account} ended the evaluation early. Both sides called it a poor fit, "
        "and the use case was not a fit for the motion they run.",
    ),
    "no_decision": (
        "{account} went quiet after the second meeting. There was no decision, and "
        "the team kept the status quo.",
        "Nobody at {account} would book a working session. The outcome was no "
        "decision, with the status quo left in place.",
    ),
}

WON_TEMPLATES = (
    "{account} signed the order form. The buying group confirmed the number, "
    "counsel approved the paperwork, and kickoff is on the calendar.",
    "{account} completed the commercial review and signed. The operator who "
    "sponsored the project will host kickoff next week.",
)

OPEN_SPECS = (
    {
        "id": "deal_open_price",
        "account": "Redcedar Payments",
        "industry": "fintech",
        "segment": "enterprise",
        "reason": "price",
        "competitor": "Aperture",
        "stage": "negotiation",
    },
    {
        "id": "deal_open_champion",
        "account": "Fernwhistle Learning",
        "industry": "education",
        "segment": "smb",
        "reason": "champion_left",
        "competitor": None,
        "stage": "evaluation",
    },
    {
        "id": "deal_open_gap",
        "account": "Pebblehorn Logistics",
        "industry": "logistics",
        "segment": "enterprise",
        "reason": "product_gap",
        "competitor": "Knotwork",
        "stage": "evaluation",
    },
    {
        "id": "deal_open_dark",
        "account": "Brightparcel",
        "industry": "logistics",
        "segment": "smb",
        "reason": "no_decision",
        "competitor": None,
        "stage": "discovery",
    },
)


def evidence_text(reason: str, variant: int, *, account: str, competitor: str | None) -> str:
    template = TEMPLATES[reason][variant % 2]
    return template.format(account=account, competitor=competitor or "the other vendor")


def _activities(
    deal_id: str,
    *,
    owner: str,
    account: str,
    evidence: str,
    occurred_at: str,
    subject: str,
) -> list[Activity]:
    return [
        Activity(
            id=f"{deal_id}-note",
            kind="note",
            occurred_at=occurred_at,
            author=owner,
            subject=None,
            body=f"AE note ({owner}). Call with {account}. {evidence}",
        ),
        Activity(
            id=f"{deal_id}-email",
            kind="email",
            occurred_at=occurred_at,
            author=owner,
            subject=f"Recap for {account}",
            body=(
                f"Hi team, recap from {account}. {evidence} "
                "I will update the forecast after this note."
            ),
        ),
        Activity(
            id=f"{deal_id}-transcript",
            kind="transcript",
            occurred_at=occurred_at,
            author=owner,
            subject=subject,
            body=(f"{owner}: How did the buying group land?\nBuyer at {account}: {evidence}"),
        ),
    ]


def _open_deals(as_of: date) -> list[Deal]:
    close_date = (as_of + timedelta(days=30)).isoformat()
    deals: list[Deal] = []
    for spec in OPEN_SPECS:
        evidence = evidence_text(
            spec["reason"],
            0,
            account=spec["account"],
            competitor=spec["competitor"],
        )
        deal_id = spec["id"]
        # Brightparcel has gone quiet. The other open deals were touched on as_of.
        occurred_at = as_of.isoformat()
        if spec["id"] == "deal_open_dark":
            occurred_at = (as_of - timedelta(days=21)).isoformat()
        deals.append(
            Deal(
                id=deal_id,
                name=f"{spec['account']} - expansion",
                account=spec["account"],
                segment=spec["segment"],  # type: ignore[arg-type]
                industry=spec["industry"],
                stage=spec["stage"],
                stage_lost=None,
                outcome="open",
                amount=90_000 if spec["segment"] == "enterprise" else 24_000,
                close_date=close_date,
                owner=OWNERS[0],
                competitor=spec["competitor"],
                activities=_activities(
                    deal_id,
                    owner=OWNERS[0],
                    account=spec["account"],
                    evidence=evidence,
                    occurred_at=occurred_at,
                    subject="Live deal check-in",
                ),
                source="synthetic",
            )
        )
    return deals


def generate_deals(
    *,
    seed: int = DEFAULT_SEED,
    count: int = DEFAULT_COUNT,
    as_of: date = DEFAULT_AS_OF,
    window_days: int = 7,
) -> list[Deal]:
    """Build `count` closed deals inside the window, plus four open pipeline deals.

    Lost deals carry `label_primary_reason` for the eval harness. Extractors are
    not given that field.
    """
    if count < len(LOSS_REASONS):
        raise ValueError(f"count must be at least {len(LOSS_REASONS)} so every reason appears.")
    if window_days < 1:
        raise ValueError("window_days must be positive.")

    rng = random.Random(seed)
    n_wins = round(count * 0.4)
    n_losses = count - n_wins
    reasons = [LOSS_REASONS[index % len(LOSS_REASONS)] for index in range(n_losses)]
    rng.shuffle(reasons)
    plan: list[tuple[str, str | None]] = [("lost", reason) for reason in reasons]
    plan.extend(("won", None) for _ in range(n_wins))
    rng.shuffle(plan)

    account_order = list(range(len(ACCOUNTS)))
    rng.shuffle(account_order)
    start = as_of - timedelta(days=window_days - 1)
    competitors = ("Aperture", "Knotwork", "Brassline", "Cindervault")

    deals: list[Deal] = []
    for index, (outcome, reason) in enumerate(plan):
        account, industry, segment = ACCOUNTS[account_order[index % len(account_order)]]
        owner = OWNERS[index % len(OWNERS)]
        low, high = AMOUNT_RANGES[segment]
        amount = rng.randrange(low, high + 1, 1000)
        close_date = (start + timedelta(days=rng.randrange(window_days))).isoformat()
        deal_id = f"deal_{index + 1:04d}"
        competitor = None
        if outcome == "lost" and reason in COMPETITOR_REASONS:
            competitor = competitors[index % len(competitors)]
        if outcome == "won":
            evidence = WON_TEMPLATES[index % len(WON_TEMPLATES)].format(account=account)
            stage = "closed_won"
            stage_lost = None
            label = None
        else:
            assert reason is not None
            evidence = evidence_text(reason, index, account=account, competitor=competitor)
            stage = "closed_lost"
            stage_lost = rng.choice(LOST_STAGES)
            label = reason
        deals.append(
            Deal(
                id=deal_id,
                name=f"{account} - {'renewal' if outcome == 'won' else 'new logo'}",
                account=account,
                segment=segment,  # type: ignore[arg-type]
                industry=industry,
                stage=stage,
                stage_lost=stage_lost,
                outcome=outcome,  # type: ignore[arg-type]
                amount=amount,
                close_date=close_date,
                owner=owner,
                competitor=competitor,
                activities=_activities(
                    deal_id,
                    owner=owner,
                    account=account,
                    evidence=evidence,
                    occurred_at=close_date,
                    subject="Close call",
                ),
                source="synthetic",
                label_primary_reason=label,  # type: ignore[arg-type]
                label_competitor=competitor,
            )
        )
    deals.extend(_open_deals(as_of))
    return deals


def dump_deals(deals: list[Deal]) -> str:
    payload = [deal.model_dump(mode="json") for deal in deals]
    return json.dumps(payload, indent=2) + "\n"


def write_deals(path: Path, deals: list[Deal]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_deals(deals), encoding="utf-8")


def load_deals(path: Path) -> list[Deal]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [Deal.model_validate(item) for item in raw]
