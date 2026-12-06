"""Slack Block Kit for the weekly win-loss digest.

Block shapes follow the Slack docs for header, section, divider, and context
(fetched 2026-12-05). mrkdwn uses single asterisks for bold.
"""


def escape_mrkdwn(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def slack_text(text: str) -> str:
    """User text inside a mrkdwn string. Strip the characters that toggle formatting.

    Underscores are turned into spaces so a value like mid_market stays readable.
    Slack uses a single underscore for italic.
    """
    cleaned = escape_mrkdwn(text).replace("_", " ")
    for token in ("*", "~", "`"):
        cleaned = cleaned.replace(token, "")
    return " ".join(cleaned.split())


def _header(block_id: str, text: str) -> dict:
    return {
        "type": "header",
        "block_id": block_id,
        "text": {"type": "plain_text", "text": text[:150]},
    }


def _section(block_id: str, text: str) -> dict:
    body = text.strip() or "No detail."
    return {
        "type": "section",
        "block_id": block_id,
        "text": {"type": "mrkdwn", "text": body[:3000]},
    }


def _divider(block_id: str) -> dict:
    return {"type": "divider", "block_id": block_id}


def _context(block_id: str, text: str) -> dict:
    return {
        "type": "context",
        "block_id": block_id,
        "elements": [{"type": "mrkdwn", "text": text[:2000]}],
    }


def _money(amount: int) -> str:
    return f"${amount:,.0f}"


def _pct(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100:.1f}%"


def _reason_label(reason: str | None) -> str:
    if not reason:
        return "unlabeled"
    return reason.replace("_", " ")


def _bucket_label(value: str | None) -> str:
    if not value or value == "None recorded":
        return "None recorded"
    return value.replace("_", " ")


def _count(count: int, singular: str, plural: str) -> str:
    return f"{count} {singular if count == 1 else plural}"


def _lines(title: str, rows: list[str]) -> str:
    if not rows:
        return f"*{title}*\nNone in this window."
    return f"*{title}*\n" + "\n".join(rows)


def build_digest(
    clusters: dict, *, period_start: str, period_end: str, run_id: str
) -> tuple[str, str, list[dict]]:
    """Return (readable digest, notification fallback, blocks)."""
    won = clusters["won"]
    lost = clusters["lost"]
    win_rate = _pct(clusters["win_rate"])
    amount = _money(clusters["amount_lost"])
    top = clusters["by_reason"][0]["reason"] if clusters["by_reason"] else None

    summary = (
        f"*{clusters['closed']}* closed deals in this window. "
        f"*{won}* won, *{lost}* lost. Win rate *{win_rate}*. "
        f"Lost revenue *{amount}*."
    )
    reason_rows = [
        (
            f"• *{slack_text(_reason_label(row['reason']))}* — "
            f"{_count(row['count'], 'deal', 'deals')} "
            f"({row['share'] * 100:.1f}%), {_money(row['amount'])}"
        )
        for row in clusters["by_reason"]
    ]
    segment_rows = [
        (
            f"• *{slack_text(_bucket_label(row['label']))}* — "
            f"{_count(row['count'], 'loss', 'losses')}, "
            f"top reason {slack_text(_reason_label(row['top_reason']))}, {_money(row['amount'])}"
        )
        for row in clusters["by_segment"]
    ]
    competitor_rows = [
        (
            f"• *{slack_text(_bucket_label(row['label']))}* — "
            f"{_count(row['count'], 'loss', 'losses')}, "
            f"top reason {slack_text(_reason_label(row['top_reason']))}"
        )
        for row in clusters["by_competitor"]
    ]
    stage_rows = [
        (
            f"• *{slack_text(_bucket_label(row['label']))}* — "
            f"{_count(row['count'], 'loss', 'losses')}, "
            f"top reason {slack_text(_reason_label(row['top_reason']))}"
        )
        for row in clusters["by_stage"]
    ]
    evidence_rows = []
    for example in clusters["examples"]:
        quote = slack_text(example.get("quote") or "")
        evidence_rows.append(
            f"• *{slack_text(example.get('account') or example['deal_id'])}* "
            f"({slack_text(_reason_label(example.get('reason')))}): {quote}"
        )

    def text_section(title: str, rows: list[str]) -> list[str]:
        return ["", title, *(rows or ["- none"])]

    reason_lines = [
        (
            f"- {_reason_label(row['reason'])}: {_count(row['count'], 'deal', 'deals')} "
            f"({row['share'] * 100:.1f}%), {_money(row['amount'])}"
        )
        for row in clusters["by_reason"]
    ]
    segment_lines = [
        (
            f"- {_bucket_label(row['label'])}: {_count(row['count'], 'loss', 'losses')}, "
            f"top {_reason_label(row['top_reason'])}"
        )
        for row in clusters["by_segment"]
    ]
    competitor_lines = [
        (
            f"- {_bucket_label(row['label'])}: {_count(row['count'], 'loss', 'losses')}, "
            f"top {_reason_label(row['top_reason'])}"
        )
        for row in clusters["by_competitor"]
    ]
    stage_lines = [
        (
            f"- {_bucket_label(row['label'])}: {_count(row['count'], 'loss', 'losses')}, "
            f"top {_reason_label(row['top_reason'])}"
        )
        for row in clusters["by_stage"]
    ]
    note_lines = [
        f"- {example.get('account')}: {example.get('quote') or ''}"
        for example in clusters["examples"]
    ]
    readable = "\n".join(
        [
            "Weekly win-loss digest",
            f"Window: {period_start} to {period_end}",
            "",
            (
                f"Reviewed {clusters['closed']} closed deals. "
                f"{won} won, {lost} lost. Win rate {win_rate}. Lost revenue {amount}."
            ),
            *text_section("Top loss reasons", reason_lines),
            *text_section("By segment", segment_lines),
            *text_section("By competitor", competitor_lines),
            *text_section("By stage lost", stage_lines),
            *text_section("From the notes", note_lines),
        ]
    )

    fallback = (
        f"Win-loss {period_start} to {period_end}: {won} won, {lost} lost, win rate {win_rate}."
    )
    if top:
        fallback += f" Top loss reason: {_reason_label(top)}."

    prefix = run_id[:24] or "digest"
    blocks = [
        _header(f"{prefix}-header", f"Win-loss digest {period_start} to {period_end}"),
        _section(f"{prefix}-summary", summary),
        _divider(f"{prefix}-d1"),
        _section(f"{prefix}-reasons", _lines("Top loss reasons", reason_rows)),
        _section(f"{prefix}-segments", _lines("By segment", segment_rows)),
        _section(f"{prefix}-competitors", _lines("By competitor", competitor_rows)),
        _section(f"{prefix}-stages", _lines("By stage lost", stage_rows)),
        _divider(f"{prefix}-d2"),
        _section(f"{prefix}-evidence", _lines("From the notes", evidence_rows)),
    ]
    return readable, fallback, blocks


def with_footer(blocks: list[dict], *, run_id: str, footer: str) -> list[dict]:
    prefix = run_id[:24] or "digest"
    return [*blocks, _context(f"{prefix}-context", footer)]


def build_deal_review(result: dict) -> tuple[str, list[dict]]:
    """Slack message for one live deal. The score line says it is not a probability."""
    deal_id = slack_text(str(result.get("deal_id") or "unknown deal"))
    score = result.get("risk_score")
    score_text = "n/a" if score is None else f"{float(score):.3f}"
    action = result.get("next_best_action") or "No action recorded."
    drivers = result.get("risk_drivers") or []
    gaps = [row.get("element") or "" for row in result.get("meddicc_gaps") or []]
    missing = result.get("missing_stakeholders") or []
    stall = result.get("stall_reason") or "Stall was not checked."
    prefix = deal_id.replace(" ", "-")[:24] or "deal"
    summary = (
        f"*{deal_id}*\n"
        f"Risk index *{score_text}* against stored losses. "
        "This is a similarity index, not a win probability.\n"
        f"Next: {slack_text(action)}"
    )
    detail = _lines(
        "Drivers",
        [f"• {slack_text(item)}" for item in drivers] or ["• none"],
    )
    qual = (
        f"*MEDDICC gaps:* {slack_text(', '.join(gaps) if gaps else 'none')}\n"
        f"*Missing stakeholders:* {slack_text(', '.join(missing) if missing else 'none')}\n"
        f"*Stall:* {slack_text(stall)}"
    )
    blocks = [
        _header(f"{prefix}-header", f"Deal review {deal_id}"[:150]),
        _section(f"{prefix}-summary", summary),
        _section(f"{prefix}-drivers", detail),
        _section(f"{prefix}-qual", qual),
    ]
    fallback = (
        f"Deal review {deal_id}. Risk index {score_text} "
        f"(similarity index, not a win probability). {action}"
    )
    validate_blocks(blocks)
    return fallback[:3000], blocks


def build_writeback_approval(thread_id: str, proposal: dict) -> tuple[str, list[dict]]:
    """Approve / reject buttons for a paused CRM write. Button values are the thread id."""
    updates = proposal.get("deal_updates") or []
    lines = []
    for update in updates[:8]:
        props = update.get("properties") or {}
        reason = slack_text(str(props.get("loss_reason_primary") or "unlabeled"))
        deal_id = slack_text(str(update.get("deal_id") or "deal"))
        lines.append(f"• *{deal_id}* — {reason}")
    if len(updates) > 8:
        lines.append(f"• and {len(updates) - 8} more")
    prefix = (thread_id or "writeback")[:24]
    summary = "*Approve writing loss-reason properties back to the CRM?*\n" + (
        "\n".join(lines) if lines else "No deals to update."
    )
    blocks = [
        _header(f"{prefix}-header", "Approve CRM write-back"),
        _section(f"{prefix}-summary", summary),
        {
            "type": "actions",
            "block_id": f"{prefix}-actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Approve write-back"},
                    "style": "primary",
                    "action_id": "crm_writeback_approve",
                    "value": thread_id[:2000],
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Reject"},
                    "action_id": "crm_writeback_reject",
                    "value": thread_id[:2000],
                },
            ],
        },
    ]
    fallback = f"Approve CRM write-back for {len(updates)} deals."
    validate_blocks(blocks)
    return fallback, blocks


def validate_blocks(blocks: list[dict]) -> None:
    """Check the constraints documented for the blocks this digest uses."""
    if not blocks:
        raise ValueError("A digest needs at least one block.")
    if len(blocks) > 50:
        raise ValueError("Slack messages allow at most 50 blocks.")
    seen: set[str] = set()
    for block in blocks:
        block_id = block.get("block_id")
        if block_id is not None:
            if not isinstance(block_id, str) or len(block_id) > 255:
                raise ValueError("block_id must be a string of at most 255 characters.")
            if block_id in seen:
                raise ValueError(f"Duplicate block_id {block_id}.")
            seen.add(block_id)
        kind = block.get("type")
        if kind == "header":
            text = block.get("text") or {}
            if text.get("type") != "plain_text":
                raise ValueError("Header text must be a plain_text object.")
            value = text.get("text") or ""
            if not 1 <= len(value) <= 150:
                raise ValueError("Header text must be 1 to 150 characters.")
        elif kind == "section":
            text = block.get("text")
            fields = block.get("fields")
            if text is None and not fields:
                raise ValueError("A section needs text or fields.")
            if text is not None:
                if text.get("type") not in {"mrkdwn", "plain_text"}:
                    raise ValueError("Section text type must be mrkdwn or plain_text.")
                value = text.get("text") or ""
                if not 1 <= len(value) <= 3000:
                    raise ValueError("Section text must be 1 to 3000 characters.")
            if fields is not None and len(fields) > 10:
                raise ValueError("A section allows at most 10 fields.")
        elif kind == "divider":
            extra = set(block) - {"type", "block_id"}
            if extra:
                raise ValueError(f"Divider has unsupported fields: {sorted(extra)}.")
        elif kind == "context":
            elements = block.get("elements") or []
            if not 1 <= len(elements) <= 10:
                raise ValueError("A context block needs 1 to 10 elements.")
            for element in elements:
                if element.get("type") not in {"mrkdwn", "plain_text", "image"}:
                    raise ValueError("Context elements must be text or image.")
                if element.get("type") != "image" and not element.get("text"):
                    raise ValueError("Context text elements need text.")
        elif kind == "actions":
            elements = block.get("elements") or []
            if not 1 <= len(elements) <= 25:
                raise ValueError("An actions block needs 1 to 25 elements.")
            action_ids: set[str] = set()
            for element in elements:
                if element.get("type") != "button":
                    raise ValueError("This message only uses button elements in actions.")
                text = element.get("text") or {}
                if text.get("type") != "plain_text":
                    raise ValueError("Button text must be plain_text.")
                label = text.get("text") or ""
                if not 1 <= len(label) <= 75:
                    raise ValueError("Button text must be 1 to 75 characters.")
                action_id = element.get("action_id") or ""
                if not action_id or len(action_id) > 255 or action_id in action_ids:
                    raise ValueError("Each button needs a unique action_id.")
                action_ids.add(action_id)
                value = element.get("value") or ""
                if len(value) > 2000:
                    raise ValueError("Button value must be at most 2000 characters.")
                style = element.get("style")
                if style not in {None, "primary", "danger"}:
                    raise ValueError("Button style must be primary or danger.")
        else:
            raise ValueError(f"Unsupported block type {kind!r}.")
