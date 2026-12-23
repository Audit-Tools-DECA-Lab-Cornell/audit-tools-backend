"""App Store Connect ingress across the two production route mounts."""

import asyncio
import hmac
import json
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest

from app.main import app
from app.models import AppStoreVersionEvent
from app.products import app_store_webhook as webhook

client = TestClient(app)


def post(product, body, key):
	raw = json.dumps(body).encode()
	signature = "hmacsha256=" + hmac.digest(key.encode(), raw, "sha256").hex()
	return client.post(
		f"/{product}/mobile-release-policy/app-store-webhook",
		content=raw,
		headers={"X-Apple-Signature": signature},
	)


@pytest.mark.parametrize(
	("product", "setting"),
	[
		("playspace", "COPA_ASC_WEBHOOK_SECRET"),
		("playspace", "PLAYSPACE_ASC_WEBHOOK_SECRET"),
		("yee", "YEE_ASC_WEBHOOK_SECRET"),
	],
)
def test_signature_and_ping(product, setting, monkeypatch):
	mock_config = {setting: product}
	monkeypatch.setattr(webhook, "env_value", mock_config.get)
	ping = {"data": {"type": "webhookPingCreated"}}
	assert post(product, ping, "wrong-product-key").status_code == 401
	assert post(product, ping, product).status_code == 204
	assert post(product, {"data": {"type": "appStoreVersionAppVersionStateUpdated"}}, product).status_code == 400
	mock_config.clear()
	assert post(product, ping, product).status_code == 503


def test_copa_secret_takes_precedence(monkeypatch):
	config = {"COPA_ASC_WEBHOOK_SECRET": "primary", "PLAYSPACE_ASC_WEBHOOK_SECRET": "fallback"}
	monkeypatch.setattr(webhook, "env_value", config.get)
	ping = {"data": {"type": "webhookPingCreated"}}
	assert post("playspace", ping, "primary").status_code == 204
	assert post("playspace", ping, "fallback").status_code == 401
	assert post("yee", ping, "primary").status_code == 503


@pytest.mark.parametrize("product", ["playspace", "yee"])
def test_release_delivery(product, request, monkeypatch):
	factory = request.getfixturevalue(f"{product}_test_session_factory")
	monkeypatch.setattr(webhook, "env_value", {f"{product.upper()}_ASC_WEBHOOK_SECRET": product}.get)
	lookup = AsyncMock(return_value="1.2.3")
	monkeypatch.setattr(webhook, "release_label", lookup)
	notice = Mock()
	monkeypatch.setattr(webhook.logger, "info", notice)
	version_id = uuid4()
	data = {
		"type": "appStoreVersionAppVersionStateUpdated",
		"id": str(uuid4()),
		"version": 1,
		"attributes": {"timestamp": "2026-12-20T10:11:12Z", "newValue": "READY_FOR_DISTRIBUTION"},
		"relationships": {"instance": {"data": {"type": "appStoreVersions", "id": str(version_id)}}},
	}
	release_id = UUID(data["id"])
	assert post(product, {"data": data}, product).status_code == 204
	assert post(product, {"data": data}, product).status_code == 204
	data["id"] = str(uuid4())
	data["attributes"] = {"timestamp": "2026-12-19T10:11:12Z", "newValue": "IN_REVIEW"}
	assert post(product, {"data": data}, product).status_code == 204
	notice.assert_called_once()
	lookup.assert_awaited_once_with(version_id)

	async def read_events():
		async with factory() as session:
			release = await session.get(AppStoreVersionEvent, release_id)
			review = await session.get(AppStoreVersionEvent, UUID(data["id"]))
			assert release.version_label == "1.2.3"
			assert release.version_id == version_id
			assert release.state == "READY_FOR_DISTRIBUTION"
			assert review.state == "IN_REVIEW"
			assert review.occurred_at < release.occurred_at

	asyncio.run(read_events())


def test_optional_version_lookup(monkeypatch):
	from unittest.mock import MagicMock

	version_id = uuid4()
	config = {}
	monkeypatch.setattr(webhook, "env_value", config.get)
	assert asyncio.run(webhook.release_label(version_id)) is None
	config.update(ASC_ISSUER_ID="test-issuer", ASC_KEY_ID="test-key", ASC_PRIVATE_KEY="test-placeholder")
	monkeypatch.setattr(webhook.jwt, "encode", Mock(return_value="stub-token"))
	response = Mock()
	response.json = AsyncMock(return_value={"data": {"attributes": {"versionString": "1.2.3"}}})
	session = MagicMock()
	session.get.return_value.__aenter__.return_value = response
	client = MagicMock()
	client.return_value.__aenter__.return_value = session
	monkeypatch.setattr(webhook.aiohttp, "ClientSession", client)
	assert asyncio.run(webhook.release_label(version_id)) == "1.2.3"
	session.get.assert_called_once_with(
		f"https://api.appstoreconnect.apple.com/v1/appStoreVersions/{version_id}",
		headers={"Authorization": "Bearer stub-token"},
		allow_redirects=False,
	)
	response.json.side_effect = TimeoutError()
	assert asyncio.run(webhook.release_label(version_id)) is None
