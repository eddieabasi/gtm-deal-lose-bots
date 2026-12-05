"""Group loss reasons by segment, competitor, and stage."""

from collections import defaultdict


def _top_reason(counts: dict[str, int]) -> str | None:
    if not counts:
        return None
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]


def _buckets(rows: list[dict], key: str) -> list[dict]:
    grouped: dict[str | None, list[dict]] = defaultdict(list)
    for row in rows:
        grouped[row.get(key)].append(row)
    buckets = []
    for value, items in grouped.items():
        reasons: dict[str, int] = defaultdict(int)
        for item in items:
            reason = item.get("primary_reason")
            if reason:
                reasons[reason] += 1
        buckets.append(
            {
                "key": value,
                "label": value if value else "None recorded",
                "count": len(items),
                "amount": sum(int(item.get("amount") or 0) for item in items),
                "top_reason": _top_reason(reasons),
                "reasons": dict(sorted(reasons.items())),
            }
        )
    buckets.sort(key=lambda bucket: (-bucket["count"], bucket["label"]))
    return buckets


def cluster_extractions(extractions: list[dict]) -> dict:
    """Summarize a window. Only lost deals with a reason enter the loss buckets."""
    wins = [row for row in extractions if row.get("outcome") == "won"]
    losses = [row for row in extractions if row.get("outcome") == "lost"]
    labeled = [row for row in losses if row.get("primary_reason")]
    closed = len(wins) + len(losses)
    reason_counts: dict[str, list[dict]] = defaultdict(list)
    for row in labeled:
        reason_counts[row["primary_reason"]].append(row)
    by_reason = []
    for reason, items in reason_counts.items():
        by_reason.append(
            {
                "reason": reason,
                "count": len(items),
                "amount": sum(int(item.get("amount") or 0) for item in items),
                "share": (len(items) / len(losses)) if losses else 0.0,
            }
        )
    by_reason.sort(key=lambda item: (-item["count"], item["reason"]))
    examples = sorted(labeled, key=lambda row: (-int(row.get("amount") or 0), row["deal_id"]))[:3]
    return {
        "won": len(wins),
        "lost": len(losses),
        "unlabeled_losses": len(losses) - len(labeled),
        "closed": closed,
        "win_rate": (len(wins) / closed) if closed else None,
        "amount_lost": sum(int(row.get("amount") or 0) for row in losses),
        "by_reason": by_reason,
        "by_segment": _buckets(labeled, "segment"),
        "by_competitor": _buckets(labeled, "competitor"),
        "by_stage": _buckets(labeled, "stage"),
        "examples": [
            {
                "deal_id": row["deal_id"],
                "account": row.get("account"),
                "reason": row.get("primary_reason"),
                "amount": row.get("amount"),
                "quote": (row.get("evidence") or [""])[0],
            }
            for row in examples
        ],
    }
