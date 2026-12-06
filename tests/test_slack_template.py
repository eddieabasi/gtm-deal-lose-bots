"""The three GTM messages share one Block Kit template."""

from slack_sdk.models.blocks import Block

from gtm_agents.lose_bot.cluster import cluster_extractions
from gtm_agents.slack.blocks import build_deal_review, build_digest, build_writeback_approval


def test_empty_digest_is_a_scoreboard_and_one_line():
    readable, fallback, blocks = build_digest(
        cluster_extractions([]),
        period_start="2026-11-30",
        period_end="2026-12-06",
        run_id="run",
    )
    Block.parse_all(blocks)
    kinds = [block["type"] for block in blocks]
    assert kinds == ["header", "section", "section"]
    assert blocks[0]["text"]["text"] == "Win-loss · 30 Nov – 6 Dec 2026"
    assert "fields" in blocks[1]
    assert len(blocks[1]["fields"]) == 6
    assert blocks[2]["text"]["text"] == "No losses in this window."
    assert "None in this window" not in readable
    assert "0 won, 0 lost" in fallback


def test_a_loss_uses_fields_then_one_where_section():
    clusters = cluster_extractions([])
    clusters["closed"] = 1
    clusters["won"] = 0
    clusters["lost"] = 1
    clusters["win_rate"] = 0.0
    clusters["amount_lost"] = 18000
    clusters["by_reason"] = [{"reason": "price", "count": 1, "share": 1.0, "amount": 18000}]
    clusters["by_segment"] = [
        {"label": "mid_market", "count": 1, "top_reason": "price", "amount": 18000}
    ]
    clusters["by_competitor"] = [{"label": "Aperture", "count": 1, "top_reason": "price"}]
    clusters["by_stage"] = [{"label": "negotiation", "count": 1, "top_reason": "price"}]
    clusters["examples"] = [
        {
            "deal_id": "552379458768",
            "account": "Northwind renewal",
            "reason": "price",
            "quote": "Buyer said the proposal was too expensive versus Aperture.",
        }
    ]
    _readable, _fallback, blocks = build_digest(
        clusters,
        period_start="2026-11-30",
        period_end="2026-12-06",
        run_id="live",
    )
    Block.parse_all(blocks)
    titles = []
    for block in blocks:
        text = (block.get("text") or {}).get("text") or ""
        if text.startswith("*"):
            titles.append(text.split("\n", 1)[0])
    assert "*Loss reasons*" in titles
    assert "*Where losses landed*" in titles
    assert "*From the notes*" in titles
    evidence = next(block for block in blocks if block.get("block_id") == "live-evidence")
    assert "> *Northwind renewal* · price" in evidence["text"]["text"]
    assert "By competitor" not in evidence["text"]["text"]


def test_deal_review_and_writeback_follow_the_same_order():
    text, blocks = build_deal_review(
        {
            "deal_id": "deal_open_price",
            "risk_score": 0.42,
            "next_best_action": "Send the revised price.",
            "risk_drivers": ["price objection"],
            "meddicc_gaps": [{"element": "economic buyer"}],
            "missing_stakeholders": ["legal"],
            "stall_reason": "Active this week.",
        }
    )
    Block.parse_all(blocks)
    assert blocks[0]["type"] == "header"
    assert "fields" in blocks[1]
    assert "not a win probability" in blocks[2]["text"]["text"]
    assert "similarity index" in text

    approval, actions = build_writeback_approval(
        "thread",
        {"deal_updates": [{"deal_id": "10", "properties": {"loss_reason_primary": "price"}}]},
    )
    Block.parse_all(actions)
    assert actions[0]["text"]["text"] == "Write loss reasons to the CRM?"
    assert actions[-1]["type"] == "actions"
    assert {button["action_id"] for button in actions[-1]["elements"]} == {
        "crm_writeback_approve",
        "crm_writeback_reject",
    }
    assert "Approve" in approval
