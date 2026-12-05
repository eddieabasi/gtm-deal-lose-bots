import json

import pytest

from gtm_agents.crm.memory import MemoryCRM
from gtm_agents.errors import CRMWriteDisabled
from gtm_agents.evals.harness import default_golden_path, run_eval
from gtm_agents.lose_bot.extract import HeuristicExtractor
from gtm_agents.synthetic.generator import generate_deals, load_deals

BANNED = (
    "salesforce",
    "hubspot",
    "google",
    "microsoft",
    "oracle",
    "slack",
    "adobe",
    "amazon",
    "linkedin",
    "outreach",
    "gong",
    "clari",
    "zoominfo",
    "servicenow",
    "workday",
)


def test_generator_is_deterministic_and_fictional():
    first = generate_deals()
    second = generate_deals()
    assert [deal.model_dump() for deal in first] == [deal.model_dump() for deal in second]
    blob = json.dumps([deal.model_dump() for deal in first]).lower()
    for banned in BANNED:
        assert banned not in blob
    lost = [deal for deal in first if deal.outcome == "lost"]
    won = [deal for deal in first if deal.outcome == "won"]
    opened = [deal for deal in first if deal.outcome == "open"]
    assert len(lost) == 17
    assert len(won) == 11
    assert {deal.id for deal in opened} == {
        "deal_open_price",
        "deal_open_champion",
        "deal_open_gap",
        "deal_open_dark",
    }
    reasons = {deal.label_primary_reason for deal in lost}
    assert len(reasons) == 10


def test_baseline_matches_every_generated_loss_and_ignores_labels():
    extractor = HeuristicExtractor()
    deals = generate_deals()
    for deal in deals:
        if deal.outcome != "lost":
            continue
        # The label field is not evidence. Flipping it must not change the read.
        tampered = deal.model_copy(
            update={"label_primary_reason": "timing", "label_competitor": "Cindervault"}
        )
        extraction = extractor.extract(tampered)
        assert extraction.primary_reason == deal.label_primary_reason
    won = next(deal for deal in deals if deal.outcome == "won")
    won.activities[0].body = "Finance said we were too expensive and over budget."
    assert extractor.extract(won).outcome == "won"
    assert extractor.extract(won).primary_reason is None


def test_prompt_payload_strips_labels():
    deal = next(deal for deal in generate_deals() if deal.outcome == "lost")
    deal = deal.model_copy(update={"label_primary_reason": "price", "label_competitor": "Aperture"})
    payload = deal.prompt_payload()
    assert "label_primary_reason" not in payload
    assert "label_competitor" not in payload


def test_memory_crm_skips_open_deals_and_refuses_writes():
    crm = MemoryCRM(generate_deals(), writes_enabled=False)
    closed = crm.list_closed_deals(since="2026-11-29", until="2026-12-05")
    assert closed
    assert all(deal.outcome in {"won", "lost"} for deal in closed)
    assert crm.get_deal("deal_open_price") is not None
    with pytest.raises(CRMWriteDisabled):
        crm.update_deal_properties("deal_0001", {"loss_reason_primary": "price"})


def test_golden_file_matches_generator_and_scores_perfectly():
    lost = [deal.model_dump(mode="json") for deal in generate_deals() if deal.outcome == "lost"]
    path = default_golden_path()
    assert path.exists(), "evals/golden/lost_deals.json is missing"
    assert json.loads(path.read_text(encoding="utf-8")) == lost
    report = run_eval(load_deals(path))
    assert report.n == len(lost)
    assert report.accuracy == 1.0
    assert report.macro_f1 == 1.0
    assert report.competitor_accuracy == 1.0
    assert report.mismatches == []
    assert {row.label for row in report.per_label} == {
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
    }
