"""Post a digest with Slack Bolt, or print the payload when dry-run is on."""

import json

from gtm_agents.config import Settings
from gtm_agents.errors import ConfigurationError


def deliver_message(
    payload: dict,
    settings: Settings,
    *,
    emit_stdout: bool,
    dry_run: bool,
    digest_text: str = "",
    poster=None,
) -> dict:
    """Deliver `payload` (`text` plus `blocks`).

    Dry-run is the default. It prints the readable digest and the Block Kit JSON
    to stdout and does not construct a Bolt app.
    """
    if dry_run:
        if emit_stdout:
            if digest_text:
                print(digest_text)
                print()
            print("--- slack block kit ---")
            print(json.dumps({"text": payload["text"], "blocks": payload["blocks"]}, indent=2))
        return {"ok": True, "dry_run": True}

    if not settings.slack_bot_token:
        raise ConfigurationError("SLACK_BOT_TOKEN is required when dry-run is off.")
    if not settings.slack_channel_id:
        raise ConfigurationError("SLACK_CHANNEL_ID is required to post to Slack.")
    if poster is not None:
        poster(payload)
        return {"ok": True, "dry_run": False}

    from slack_bolt import App

    app = App(token=settings.slack_bot_token, token_verification_enabled=False)
    response = app.client.chat_postMessage(
        channel=settings.slack_channel_id,
        text=payload["text"],
        blocks=payload["blocks"],
    )
    return {"ok": True, "dry_run": False, "ts": response.get("ts")}
