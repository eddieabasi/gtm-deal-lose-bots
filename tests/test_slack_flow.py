from gtm_agents.slack.blocks import validate_blocks
from gtm_agents.slack.flow import (
    deal_id_from_command,
    handle_deal_command,
    handle_lose_command,
    handle_writeback_action,
    lose_replies,
    settled_approval_blocks,
    writeback_status_text,
)


def test_command_text_and_reply_order():
    assert deal_id_from_command("  deal_open_price extra") == "deal_open_price"
    assert deal_id_from_command("  ") is None
    replies = lose_replies(
        {
            "slack": {"text": "digest", "blocks": [{"type": "divider"}]},
            "approval": {"text": "approve", "blocks": [{"type": "divider", "block_id": "a"}]},
        }
    )
    assert [reply["text"] for reply in replies] == ["digest", "approve"]
    assert writeback_status_text({"writeback_status": "rejected"}) == (
        "Write-back rejected. Nothing was written."
    )


def test_settled_approval_removes_the_buttons():
    blocks = settled_approval_blocks(
        [
            {
                "type": "header",
                "block_id": "thread-header",
                "text": {"type": "plain_text", "text": "Approve CRM write-back"},
            },
            {
                "type": "actions",
                "block_id": "thread-actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Approve write-back"},
                        "action_id": "crm_writeback_approve",
                        "value": "thread",
                    }
                ],
            },
        ],
        "Write-back rejected. Nothing was written.",
    )
    validate_blocks(blocks)
    assert [block["type"] for block in blocks] == ["header", "context"]
    assert "rejected" in blocks[-1]["elements"][0]["text"]


def test_handlers_ack_before_they_speak():
    order = []

    def ack():
        order.append("ack")

    def say(**kwargs):
        order.append(("say", kwargs["text"]))

    handle_lose_command(ack, say, run=lambda: {"slack": {"text": "digest", "blocks": []}})
    handle_deal_command(ack, say, "", run=lambda deal_id: None)
    handle_deal_command(
        ack,
        say,
        "deal_open_price",
        run=lambda deal_id: {"slack": {"text": f"review {deal_id}", "blocks": []}},
    )

    class Client:
        def chat_postMessage(self, **kwargs):
            order.append(("thread", kwargs["text"]))

        def chat_update(self, **kwargs):
            order.append(("update", kwargs["blocks"][-1]["type"]))

    handle_writeback_action(
        ack,
        {"action_id": "crm_writeback_reject", "value": "thread-1"},
        {
            "channel": {"id": "C1"},
            "message": {
                "ts": "1.2",
                "blocks": [
                    {
                        "type": "section",
                        "block_id": "thread-summary",
                        "text": {"type": "mrkdwn", "text": "Approve?"},
                    }
                ],
            },
        },
        Client(),
        resume=lambda thread_id, approved: {"writeback_status": "rejected"},
    )
    assert order[0] == "ack"
    assert ("say", "digest") in order
    assert ("say", "Usage: /gtm-deal deal_open_price") in order
    assert ("say", "review deal_open_price") in order
    assert ("thread", "Write-back rejected. Nothing was written.") in order
    assert ("update", "context") in order
