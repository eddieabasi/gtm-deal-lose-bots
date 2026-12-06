import json

import httpx
import pytest
from fastapi.testclient import TestClient

from gtm_agents.api.app import create_app, parse_hubspot_events
from gtm_agents.config import Settings
from gtm_agents.crm.hubspot import HubSpotCRM, build_closed_search_payload
from gtm_agents.errors import CRMError, CRMWriteDisabled
from gtm_agents.slack.blocks import validate_blocks
from gtm_agents.slack.delivery import deliver_message
from gtm_agents.synthetic.generator import generate_deals


def test_hubspot_retries_503_and_does_not_hide_auth_errors():
    calls = {"search": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/search"):
            calls["search"] += 1
            if calls["search"] == 1:
                return httpx.Response(503, text="unavailable")
            return httpx.Response(200, json={"results": []})
        if "/associations/" in path:
            return httpx.Response(401, text="nope")
        return httpx.Response(200, json={"results": []})

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport, base_url="https://api.hubapi.com")
    crm = HubSpotCRM(token="pat-secret", client=client)
    crm._retry_delays = (0.0, 0.0)
    assert crm.list_closed_deals(since="2026-11-29", until="2026-12-05") == []
    assert calls["search"] == 2

    def auth_fail(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/search"):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "10",
                            "properties": {
                                "dealname": "Halcyon Metering",
                                "amount": "nan",
                                "dealstage": "closedlost",
                                "closedate": "2026-12-01T00:00:00.000Z",
                            },
                        }
                    ]
                },
            )
        return httpx.Response(401, text="expired")

    authed = HubSpotCRM(
        token="pat-secret",
        client=httpx.Client(
            transport=httpx.MockTransport(auth_fail), base_url="https://api.hubapi.com"
        ),
    )
    authed._retry_delays = (0.0, 0.0)
    with pytest.raises(CRMError, match="HTTP 401"):
        authed.list_closed_deals(since="2026-11-29", until="2026-12-05")


def test_webhook_requires_a_v3_signature_when_the_secret_is_set(monkeypatch):
    import time

    from gtm_agents.crm.hubspot import hubspot_v3_signature

    monkeypatch.setenv("HUBSPOT_CLIENT_SECRET", "topsecret")
    client = TestClient(create_app())
    body = json.dumps(
        [
            {
                "objectId": 42,
                "propertyName": "dealstage",
                "propertyValue": "closedlost",
            }
        ]
    )
    uri = "http://testserver/v1/webhooks/hubspot"
    fresh = str(int(time.time() * 1000))
    signature = hubspot_v3_signature(
        secret="topsecret", method="POST", uri=uri, body=body, timestamp=fresh
    )
    headers = {
        "content-type": "application/json",
        "x-hubspot-request-timestamp": fresh,
        "x-hubspot-signature-v3": signature,
    }
    assert client.post("/v1/webhooks/hubspot", content=body, headers=headers).status_code == 200
    bad = dict(headers)
    bad["x-hubspot-signature-v3"] = "not-the-signature"
    assert client.post("/v1/webhooks/hubspot", content=body, headers=bad).status_code == 401
    stale = str(int(time.time() * 1000) - 10 * 60 * 1000)
    stale_headers = {
        "content-type": "application/json",
        "x-hubspot-request-timestamp": stale,
        "x-hubspot-signature-v3": hubspot_v3_signature(
            secret="topsecret", method="POST", uri=uri, body=body, timestamp=stale
        ),
    }
    stale_response = client.post("/v1/webhooks/hubspot", content=body, headers=stale_headers)
    assert stale_response.status_code == 401


def test_search_payload_ors_won_and_lost_stages():
    payload = build_closed_search_payload(
        won_stages=["closedwon"],
        lost_stages=["closedlost"],
        properties=["dealname"],
        since="2026-11-29",
        until="2026-12-05",
        after=None,
    )
    assert len(payload["filterGroups"]) == 2
    assert payload["filterGroups"][0]["filters"][0]["value"] == "closedwon"
    assert payload["filterGroups"][1]["filters"][0]["value"] == "closedlost"


def test_hubspot_adapter_maps_deals_and_blocks_writes():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/search"):
            body = json.loads(request.content)
            if body.get("after"):
                return httpx.Response(200, json={"results": []})
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "10",
                            "properties": {
                                "dealname": "Halcyon Metering - new logo",
                                "amount": "50000",
                                "dealstage": "closedlost",
                                "closedate": "2026-12-01T00:00:00.000Z",
                                "segment": "mid_market",
                                "industry": "manufacturing",
                                "competitor": "Aperture",
                                "stage_lost": "negotiation",
                                "hubspot_owner_id": "9",
                            },
                        }
                    ],
                    "paging": {"next": {"after": "cursor-1"}},
                },
            )
        if path.endswith("/associations/notes"):
            return httpx.Response(200, json={"results": [{"toObjectId": 5}]})
        if "/associations/" in path:
            return httpx.Response(200, json={"results": []})
        if path.endswith("/notes/batch/read"):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "5",
                            "properties": {
                                "hs_note_body": "<p>too expensive</p>",
                                "hs_timestamp": "2026-12-01T00:00:00.000Z",
                            },
                        }
                    ]
                },
            )
        if request.method == "PATCH":
            return httpx.Response(200, json={"id": "10"})
        if request.method == "GET" and path.endswith("/deals/missing"):
            return httpx.Response(404, text="missing")
        return httpx.Response(500, text="boom test-token")

    client = httpx.Client(
        base_url="https://api.hubapi.test", transport=httpx.MockTransport(handler)
    )
    crm = HubSpotCRM(
        token="test-token",
        writes_enabled=False,
        client=client,
    )
    deals = crm.list_closed_deals(since="2026-11-29", until="2026-12-05")
    assert len(deals) == 1
    assert deals[0].outcome == "lost"
    assert deals[0].amount == 50000
    assert deals[0].stage_lost == "negotiation"
    assert deals[0].competitor == "Aperture"
    assert deals[0].activities[0].body == "too expensive"
    assert crm.get_deal("missing") is None
    with pytest.raises(CRMWriteDisabled):
        crm.update_deal_properties("10", {"loss_reason_primary": "price"})

    crm.writes_enabled = True
    crm.update_deal_properties("10", {"loss_reason_primary": "price"})

    with pytest.raises(CRMError, match="redacted") as caught:
        client_for_error = httpx.Client(
            base_url="https://api.hubapi.test",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(500, text="see test-token")
            ),
        )
        HubSpotCRM(token="test-token", client=client_for_error)._request(
            "GET", "/crm/v3/objects/deals/1"
        )
    assert "test-token" not in str(caught.value)


def test_dry_run_prints_block_kit_and_post_uses_the_poster(capsys):
    payload = {
        "text": "Win-loss fallback",
        "blocks": [
            {
                "type": "header",
                "block_id": "h",
                "text": {"type": "plain_text", "text": "Win-loss digest"},
            },
            {
                "type": "section",
                "block_id": "s",
                "text": {"type": "mrkdwn", "text": "*1* lost"},
            },
            {"type": "divider", "block_id": "d"},
            {
                "type": "context",
                "block_id": "c",
                "elements": [{"type": "mrkdwn", "text": "Extractor: heuristic"}],
            },
        ],
    }
    validate_blocks(payload["blocks"])
    from slack_sdk.models.blocks import Block

    Block.parse_all(payload["blocks"])
    settings = Settings(slack_dry_run=True)
    result = deliver_message(
        payload, settings, emit_stdout=True, dry_run=True, digest_text="Weekly win-loss digest"
    )
    assert result["dry_run"] is True
    printed = capsys.readouterr().out
    assert "Weekly win-loss digest" in printed
    assert "--- slack block kit ---" in printed
    posted = {}

    def poster(message):
        posted.update(message)

    live = Settings(slack_bot_token="xoxb-test", slack_channel_id="C123", slack_dry_run=False)
    delivered = deliver_message(payload, live, emit_stdout=False, dry_run=False, poster=poster)
    assert delivered["dry_run"] is False
    assert posted["text"] == "Win-loss fallback"


def test_api_health_webhook_and_runs(isolated_env):
    deals = [deal.model_dump(mode="json") for deal in generate_deals()]
    client = TestClient(create_app())
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["ok"] is True
    assert health.json()["model"] == "grok-4.7"
    assert health.json()["crm_writeback_enabled"] is False

    parsed = parse_hubspot_events(
        [
            {
                "subscriptionType": "deal.propertyChange",
                "objectId": 42,
                "propertyName": "dealstage",
                "propertyValue": "closedlost",
            },
            {"propertyName": "amount", "propertyValue": "10", "objectId": 7},
        ],
        closed_lost_stages=["closedlost"],
    )
    assert parsed["closed_lost"] == ["42"]
    webhook = client.post(
        "/v1/webhooks/hubspot",
        json=[
            {
                "objectId": 42,
                "propertyName": "dealstage",
                "propertyValue": "closedlost",
            }
        ],
    )
    assert webhook.status_code == 200
    assert webhook.json()["closed_lost"] == ["42"]
    assert client.post("/v1/webhooks/hubspot", json={"nope": True}).status_code == 400

    lose = client.post(
        "/v1/lose-bot/runs",
        json={"deals": deals, "as_of": "2026-12-05", "database_url": isolated_env},
    )
    assert lose.status_code == 200
    body = lose.json()
    assert body["writeback_status"] == "disabled"
    assert body["signals_written"] == 17
    assert body["slack"]["blocks"][0]["type"] == "header"
    validate_blocks(body["slack"]["blocks"])

    deal = client.post(
        "/v1/deal-bot/runs",
        json={
            "deals_ignored": True,
            "deal_id": "deal_open_price",
            "input_path": None,
            "deal": None,
        },
    )
    # Missing both deal and input_path.
    assert deal.status_code == 400
    opened = next(item for item in deals if item["id"] == "deal_open_price")
    deal = client.post(
        "/v1/deal-bot/runs",
        json={"deal": opened, "database_url": isolated_env},
    )
    assert deal.status_code == 200
    assert deal.json()["status"] == "reviewed"
    assert deal.json()["risk_score"] is not None
    assert "probability" in deal.json()["slack"]["text"]
    assert "price" in [row["primary_reason"] for row in deal.json()["retrieved_signals"]]

    refused = client.post(
        "/v1/lose-bot/runs",
        json={"deals": deals, "database_url": "postgresql+psycopg://db/gtm"},
    )
    assert refused.status_code == 400
    escaped = client.post(
        "/v1/lose-bot/runs",
        json={"input_path": "../../etc/passwd", "database_url": isolated_env},
    )
    assert escaped.status_code == 400
    retarget = client.post(
        "/v1/lose-bot/runs",
        json={"deals": deals[:1], "database_url": "sqlite:////tmp/evil.db"},
    )
    assert retarget.status_code == 400
    invalid = client.post("/v1/lose-bot/runs", json={"deals": [{"id": "bad"}]})
    assert invalid.status_code == 400
    wide = client.post(
        "/v1/lose-bot/runs",
        json={"deals": deals, "window_days": 0, "database_url": isolated_env},
    )
    assert wide.status_code == 422
    assert client.get("/ready").status_code == 200
