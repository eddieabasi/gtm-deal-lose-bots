"""HubSpot CRM adapter.

The public repo does not call HubSpot. Tests drive this client with a mock transport.
Property names for segment, industry, competitor, and the stage lost are configurable
because those are portal-specific custom properties.
"""

import base64
import hashlib
import hmac
import math
import re
import time
from typing import Any

import httpx

from gtm_agents.domain import Activity, Deal
from gtm_agents.errors import CRMError, CRMWriteDisabled


def _redact(text: str, secret: str | None) -> str:
    if secret:
        return text.replace(secret, "[redacted]")
    return text


def _strip_tags(value: str) -> str:
    return re.sub(r"<[^>]+>", " ", value).strip()


def _amount(value: str | None) -> int:
    if not value:
        return 0
    try:
        number = float(value)
    except ValueError:
        return 0
    if not math.isfinite(number):
        return 0
    return int(round(number))


SIGNATURE_SKEW_MS = 5 * 60 * 1000


def hubspot_v3_signature(*, secret: str, method: str, uri: str, body: str, timestamp: str) -> str:
    """HubSpot v3 signature: base64 HMAC-SHA256 of method + URI + body + timestamp."""
    raw = f"{method.upper()}{uri}{body}{timestamp}"
    digest = hmac.new(secret.encode(), raw.encode(), hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


def hubspot_signature_is_valid(
    *,
    secret: str,
    method: str,
    uri: str,
    body: str,
    timestamp: str,
    signature: str,
    now_ms: int | None = None,
) -> bool:
    """True when the v3 signature matches and the timestamp is within five minutes."""
    if not timestamp or not signature:
        return False
    try:
        sent = int(timestamp)
    except ValueError:
        return False
    now = int(time.time() * 1000) if now_ms is None else now_ms
    if abs(now - sent) > SIGNATURE_SKEW_MS:
        return False
    expected = hubspot_v3_signature(
        secret=secret, method=method, uri=uri, body=body, timestamp=timestamp
    )
    if len(expected) != len(signature):
        return False
    return hmac.compare_digest(expected, signature)


def _date_only(value: str | None) -> str:
    if not value:
        return ""
    return value.split("T", 1)[0]


def build_closed_search_payload(
    *,
    won_stages: list[str],
    lost_stages: list[str],
    properties: list[str],
    since: str | None,
    until: str | None,
    after: str | None,
    limit: int = 100,
) -> dict[str, Any]:
    """HubSpot search body. Filter groups are OR; filters inside a group are AND."""
    stages = [(stage, "closed_won") for stage in won_stages] + [
        (stage, "closed_lost") for stage in lost_stages
    ]
    groups: list[dict[str, Any]] = []
    for stage, _kind in stages:
        filters: list[dict[str, str]] = [
            {"propertyName": "dealstage", "operator": "EQ", "value": stage}
        ]
        if since:
            filters.append(
                {"propertyName": "closedate", "operator": "GTE", "value": f"{since}T00:00:00.000Z"}
            )
        if until:
            filters.append(
                {"propertyName": "closedate", "operator": "LTE", "value": f"{until}T23:59:59.999Z"}
            )
        groups.append({"filters": filters})
    payload: dict[str, Any] = {
        "filterGroups": groups,
        "properties": properties,
        "limit": limit,
    }
    if after:
        payload["after"] = after
    return payload


class HubSpotCRM:
    """Read-mostly HubSpot adapter. Writes raise unless explicitly enabled."""

    name = "hubspot"

    def __init__(
        self,
        *,
        token: str,
        writes_enabled: bool = False,
        closed_won_stages: list[str] | None = None,
        closed_lost_stages: list[str] | None = None,
        base_url: str = "https://api.hubapi.com",
        client: httpx.Client | None = None,
        segment_property: str = "segment",
        industry_property: str = "industry",
        competitor_property: str = "competitor",
        stage_lost_property: str = "stage_lost",
    ) -> None:
        self._token = token
        self.writes_enabled = writes_enabled
        self._won = closed_won_stages or ["closedwon"]
        self._lost = closed_lost_stages or ["closedlost"]
        self._segment_property = segment_property
        self._industry_property = industry_property
        self._competitor_property = competitor_property
        self._stage_lost_property = stage_lost_property
        self._client = client or httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}"},
            timeout=20.0,
        )
        self._owns_client = client is None
        self._retry_delays = (0.0, 0.25, 0.5)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        retryable = {429, 502, 503, 504}
        response: httpx.Response | None = None
        for attempt, delay in enumerate(self._retry_delays):
            if delay:
                time.sleep(delay)
            response = self._client.request(method, url, **kwargs)
            if response.status_code in retryable and attempt < len(self._retry_delays) - 1:
                continue
            break
        assert response is not None
        if response.status_code >= 400:
            body = _redact(response.text[:300], self._token)
            raise CRMError(
                f"HubSpot {method} {url} failed with HTTP {response.status_code}: {body}"
            )
        return response

    def _properties(self) -> list[str]:
        return [
            "dealname",
            "amount",
            "dealstage",
            "closedate",
            "hubspot_owner_id",
            self._segment_property,
            self._industry_property,
            self._competitor_property,
            self._stage_lost_property,
        ]

    def list_closed_deals(
        self, *, since: str | None = None, until: str | None = None
    ) -> list[Deal]:
        after: str | None = None
        seen_cursors: set[str] = set()
        raw_deals: list[dict[str, Any]] = []
        for _page in range(10):
            if after is not None:
                if after in seen_cursors:
                    break
                seen_cursors.add(after)
            payload = build_closed_search_payload(
                won_stages=self._won,
                lost_stages=self._lost,
                properties=self._properties(),
                since=since,
                until=until,
                after=after,
            )
            body = self._request("POST", "/crm/v3/objects/deals/search", json=payload).json()
            raw_deals.extend(body.get("results") or [])
            after = ((body.get("paging") or {}).get("next") or {}).get("after")
            if not after:
                break
        deals: list[Deal] = []
        for raw in raw_deals:
            deal = self._to_deal(raw)
            deal.activities = self._activities(deal.id)
            deals.append(deal)
        return deals

    def get_deal(self, deal_id: str) -> Deal | None:
        try:
            body = self._request(
                "GET",
                f"/crm/v3/objects/deals/{deal_id}",
                params={"properties": ",".join(self._properties())},
            ).json()
        except CRMError as exc:
            if "HTTP 404" in str(exc):
                return None
            raise
        deal = self._to_deal(body)
        deal.activities = self._activities(deal.id)
        return deal

    def update_deal_properties(self, deal_id: str, properties: dict[str, str]) -> None:
        if not self.writes_enabled:
            raise CRMWriteDisabled("CRM write-back is disabled.")
        self._request(
            "PATCH",
            f"/crm/v3/objects/deals/{deal_id}",
            json={"properties": properties},
        )

    def _to_deal(self, raw: dict[str, Any]) -> Deal:
        props = raw.get("properties") or {}
        stage = props.get("dealstage") or ""
        if stage in self._won:
            outcome = "won"
        elif stage in self._lost:
            outcome = "lost"
        else:
            outcome = "open"
        segment = props.get(self._segment_property) or "mid_market"
        if segment not in {"smb", "mid_market", "enterprise"}:
            segment = "mid_market"
        competitor = props.get(self._competitor_property) or None
        return Deal(
            id=str(raw.get("id")),
            name=props.get("dealname") or f"Deal {raw.get('id')}",
            # Company associations are not loaded yet, so the deal name stands in.
            account=props.get("dealname") or "Unknown account",
            segment=segment,  # type: ignore[arg-type]
            industry=props.get(self._industry_property) or "unknown",
            stage="closed_won"
            if outcome == "won"
            else "closed_lost"
            if outcome == "lost"
            else stage,
            stage_lost=props.get(self._stage_lost_property) or None,
            outcome=outcome,  # type: ignore[arg-type]
            amount=_amount(props.get("amount")),
            close_date=_date_only(props.get("closedate")),
            owner=props.get("hubspot_owner_id") or "unknown",
            competitor=competitor or None,
            source="hubspot",
        )

    def _activities(self, deal_id: str) -> list[Activity]:
        notes = self._associated(deal_id, "notes", ["hs_note_body", "hs_timestamp"], "note")
        emails = self._associated(
            deal_id,
            "emails",
            ["hs_email_subject", "hs_email_text", "hs_email_html", "hs_timestamp"],
            "email",
        )
        calls = self._associated(
            deal_id,
            "calls",
            ["hs_call_title", "hs_call_body", "hs_timestamp"],
            "transcript",
        )
        return notes + emails + calls

    def _associated(
        self,
        deal_id: str,
        object_type: str,
        properties: list[str],
        kind: str,
    ) -> list[Activity]:
        try:
            body = self._request(
                "GET", f"/crm/v4/objects/deals/{deal_id}/associations/{object_type}"
            ).json()
        except CRMError as exc:
            # A missing association type is empty. Auth and server errors are not.
            if "HTTP 404" in str(exc):
                return []
            raise
        ids = []
        for row in body.get("results") or []:
            identifier = row.get("toObjectId", row.get("id"))
            if identifier is not None:
                ids.append(str(identifier))
        if not ids:
            return []
        read = self._request(
            "POST",
            f"/crm/v3/objects/{object_type}/batch/read",
            json={"properties": properties, "inputs": [{"id": identifier} for identifier in ids]},
        ).json()
        activities: list[Activity] = []
        for row in read.get("results") or []:
            props = row.get("properties") or {}
            if kind == "note":
                text = props.get("hs_note_body") or ""
                subject = None
            elif kind == "email":
                text = props.get("hs_email_text") or _strip_tags(props.get("hs_email_html") or "")
                subject = props.get("hs_email_subject")
            else:
                text = props.get("hs_call_body") or ""
                subject = props.get("hs_call_title")
            activities.append(
                Activity(
                    id=str(row.get("id")),
                    kind=kind,  # type: ignore[arg-type]
                    occurred_at=_date_only(props.get("hs_timestamp")),
                    author="hubspot",
                    subject=subject,
                    body=_strip_tags(text) if text else "",
                )
            )
        return activities
