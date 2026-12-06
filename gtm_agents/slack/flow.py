"""Slack commands and button replies.

`/gtm-lose` and `/gtm-deal` answer in the channel where they were typed.
Approve and Reject reply in the thread and remove the buttons. These functions
do not open a socket; `gtm-slack` registers them on the Bolt app.
"""

import logging

from gtm_agents.slack.actions import apply_writeback_action
from gtm_agents.slack.blocks import validate_blocks

logger = logging.getLogger(__name__)

LOSE_COMMAND = "/gtm-lose"
DEAL_COMMAND = "/gtm-deal"


def deal_id_from_command(text: str | None) -> str | None:
    parts = (text or "").strip().split()
    return parts[0] if parts else None


def lose_replies(result: dict) -> list[dict]:
    """Digest first, then the approval message when a write is paused."""
    slack = result.get("slack") or {}
    replies = [
        {
            "text": slack.get("text") or "Win-loss digest",
            "blocks": slack.get("blocks") or [],
        }
    ]
    approval = result.get("approval")
    if approval:
        replies.append({"text": approval["text"], "blocks": approval["blocks"]})
    return replies


def writeback_status_text(result: dict) -> str:
    status = result.get("writeback_status") or "unknown"
    if status == "written":
        return "Write-back approved. The loss properties were written."
    if status == "rejected":
        return "Write-back rejected. Nothing was written."
    if status == "partial":
        return "Write-back approved. Some deals failed and the rest were written."
    if status == "disabled":
        return "Write-back is disabled on the server. Nothing was written."
    if status == "error":
        return "Write-back did not complete. Check the run before trying again."
    return f"Write-back finished with status {status}."


def settled_approval_blocks(blocks: list[dict], note: str) -> list[dict]:
    """Drop the buttons and record how the pause ended."""
    kept = [block for block in blocks if block.get("type") != "actions"]
    prefix = "writeback"
    for block in kept:
        block_id = block.get("block_id")
        if isinstance(block_id, str) and block_id.endswith("-header"):
            prefix = block_id[: -len("-header")] or prefix
            break
    kept.append(
        {
            "type": "context",
            "block_id": f"{prefix}-settled",
            "elements": [{"type": "mrkdwn", "text": note[:2000]}],
        }
    )
    validate_blocks(kept)
    return kept


def handle_lose_command(ack, say, *, run) -> None:
    ack()
    try:
        result = run()
    except Exception:
        logger.warning("slash lose command failed", exc_info=True)
        say(text="The win-loss digest failed. Check the bot logs.")
        return
    for reply in lose_replies(result):
        say(text=reply["text"], blocks=reply["blocks"])


def handle_deal_command(ack, say, text: str | None, *, run) -> None:
    ack()
    deal_id = deal_id_from_command(text)
    if not deal_id:
        say(text="Usage: /gtm-deal deal_open_price")
        return
    try:
        result = run(deal_id)
    except Exception:
        logger.warning("slash deal command failed", exc_info=True)
        say(text="The deal review failed. Check the bot logs.")
        return
    if not result:
        say(text=f"No deal named {deal_id} is loaded.")
        return
    slack = result.get("slack") or {}
    say(text=slack.get("text") or "Deal review", blocks=slack.get("blocks") or [])


def handle_writeback_action(ack, action, body, client, *, resume) -> None:
    ack()
    try:
        result = apply_writeback_action(
            action.get("action_id") or "",
            action.get("value") or "",
            resume=resume,
        )
        note = writeback_status_text(result)
    except Exception:
        logger.warning("write-back button failed", exc_info=True)
        note = "Could not finish that write-back. Nothing was confirmed."
    channel = (body.get("channel") or {}).get("id")
    message = body.get("message") or {}
    ts = message.get("ts")
    if client is None or not channel or not ts:
        return
    client.chat_postMessage(channel=channel, thread_ts=ts, text=note)
    try:
        blocks = settled_approval_blocks(message.get("blocks") or [], note)
    except ValueError:
        return
    client.chat_update(channel=channel, ts=ts, text=note, blocks=blocks)


def register_workspace_handlers(app, *, run_lose, run_deal, resume) -> None:
    """Register the slash commands and the write-back buttons on a Bolt app."""

    @app.command(LOSE_COMMAND)
    def lose_command(ack, say):
        handle_lose_command(ack, say, run=run_lose)

    @app.command(DEAL_COMMAND)
    def deal_command(ack, command, say):
        handle_deal_command(ack, say, command.get("text"), run=run_deal)

    @app.action("crm_writeback_approve")
    def approve(ack, action, body, client):
        handle_writeback_action(ack, action, body, client, resume=resume)

    @app.action("crm_writeback_reject")
    def reject(ack, action, body, client):
        handle_writeback_action(ack, action, body, client, resume=resume)
