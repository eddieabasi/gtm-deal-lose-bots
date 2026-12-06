"""Slack Block Kit for GTM bot messages.

The layout follows Slack's Block Kit guidance (docs.slack.dev, checked 2026-12-06):
a header states the message, a section `fields` grid holds the facts, one section
covers each remaining idea, and a context block carries the run metadata.
mrkdwn uses a single asterisk for bold. The written rules are in
`docs/slack-messages.md`.
"""

from datetime import date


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


def _field(label: str, value: str) -> dict:
    """One cell of a section fields grid. Slack renders these two per row."""
    text = f"*{label}*\n{value}"
    return {"type": "mrkdwn", "text": text[:2000]}


def _fields(block_id: str, pairs: list[tuple[str, str]]) -> dict:
    return {
        "type": "section",
        "block_id": block_id,
        "fields": [_field(label, value) for label, value in pairs[:10]],
    }


def _window_label(start: str, end: str) -> str:
    """Short date range for a header. Falls back to the raw strings."""
    try:
        first = date.fromisoformat(start)
        last = date.fromisoformat(end)
    except ValueError:
        return f"{start} to {end}"
    if first == last:
        return f"{first.day} {first.strftime('%b')} {first.year}"
    if first.year == last.year and first.month == last.month:
        return f"{first.day}–{last.day} {last.strftime('%b')} {last.year}"
    if first.year == last.year:
        return f"{first.day} {first.strftime('%b')} – {last.day} {last.strftime('%b')} {last.year}"
    return (
        f"{first.day} {first.strftime('%b')} {first.year} – "
        f"{last.day} {last.strftime('%b')} {last.year}"
    )


def build_digest(
    clusters: dict, *, period_start: str, period_end: str, run_id: str
) -> tuple[str, str, list[dict]]:
    """Return (readable digest, notification fallback, blocks)."""
    won = clusters["won"]
    lost = clusters["lost"]
    win_rate = _pct(clusters["win_rate"])
    amount = _money(clusters["amount_lost"])
    top = clusters["by_reason"][0]["reason"] if clusters["by_reason"] else None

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
            f"• *Segment* {slack_text(_bucket_label(row['label']))} — "
            f"{_count(row['count'], 'loss', 'losses')}, "
            f"{slack_text(_reason_label(row['top_reason']))}, {_money(row['amount'])}"
        )
        for row in clusters["by_segment"]
    ]
    competitor_rows = [
        (
            f"• *Competitor* {slack_text(_bucket_label(row['label']))} — "
            f"{_count(row['count'], 'loss', 'losses')}, "
            f"{slack_text(_reason_label(row['top_reason']))}"
        )
        for row in clusters["by_competitor"]
    ]
    stage_rows = [
        (
            f"• *Stage* {slack_text(_bucket_label(row['label']))} — "
            f"{_count(row['count'], 'loss', 'losses')}, "
            f"{slack_text(_reason_label(row['top_reason']))}"
        )
        for row in clusters["by_stage"]
    ]
    evidence_rows = []
    for example in clusters["examples"]:
        quote = slack_text(example.get("quote") or "")
        who = slack_text(example.get("account") or example["deal_id"])
        reason = slack_text(_reason_label(example.get("reason")))
        evidence_rows.append(f"*{who}* · {reason}\n{quote}" if quote else f"*{who}* · {reason}")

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
                f"Reviewed {_count(clusters['closed'], 'closed deal', 'closed deals')}. "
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
    label = _window_label(period_start, period_end)
    blocks: list[dict] = [
        _header(f"{prefix}-header", f"Win-loss · {label}"[:150]),
        _fields(
            f"{prefix}-summary",
            [
                ("Closed", str(clusters["closed"])),
                ("Won", str(won)),
                ("Lost", str(lost)),
                ("Win rate", win_rate),
                ("Lost revenue", amount),
                ("Top reason", slack_text(_reason_label(top)) if top else "None"),
            ],
        ),
    ]
    if not reason_rows and not evidence_rows:
        blocks.append(_section(f"{prefix}-empty", "No losses in this window."))
    else:
        blocks.append(_divider(f"{prefix}-d1"))
        blocks.append(_section(f"{prefix}-reasons", _lines("Loss reasons", reason_rows)))
        where = [*segment_rows, *competitor_rows, *stage_rows]
        if where:
            blocks.append(_section(f"{prefix}-where", _lines("Where losses landed", where)))
        if evidence_rows:
            quoted = [
                "\n".join(f"> {line}" if line else ">" for line in row.split("\n"))
                for row in evidence_rows
            ]
            blocks.append(_divider(f"{prefix}-d2"))
            blocks.append(_section(f"{prefix}-evidence", _lines("From the notes", quoted)))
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
    blocks = [
        _header(f"{prefix}-header", f"Deal review · {deal_id}"[:150]),
        _fields(
            f"{prefix}-summary",
            [
                ("Deal", deal_id),
                ("Risk index", score_text),
                ("Stall", slack_text(stall)[:300]),
            ],
        ),
        _section(
            f"{prefix}-next",
            f"*Next*\n{slack_text(action)}\n_Similarity index, not a win probability._",
        ),
        _section(
            f"{prefix}-drivers",
            _lines("Watch for", [f"• {slack_text(item)}" for item in drivers]),
        ),
        _section(
            f"{prefix}-qual",
            "\n".join(
                [
                    f"*MEDDICC gaps*\n{slack_text(', '.join(gaps) if gaps else 'none')}",
                    "*Missing stakeholders*\n"
                    + slack_text(", ".join(missing) if missing else "none"),
                ]
            ),
        ),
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
        _header(f"{prefix}-header", "Write loss reasons to the CRM?"),
        _section(f"{prefix}-summary", summary),
        _context(f"{prefix}-note", "Nothing is written until you approve."),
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
            if fields is not None:
                if len(fields) > 10:
                    raise ValueError("A section allows at most 10 fields.")
                for field in fields:
                    if field.get("type") not in {"mrkdwn", "plain_text"}:
                        raise ValueError("Section fields must be mrkdwn or plain_text.")
                    value = field.get("text") or ""
                    if not 1 <= len(value) <= 2000:
                        raise ValueError("A section field must be 1 to 2000 characters.")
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
