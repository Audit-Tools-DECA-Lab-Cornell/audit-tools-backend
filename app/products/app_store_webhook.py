"""Receive App Store Connect app-version events for the two product databases."""

from __future__ import annotations

import hmac
import json
import logging
from time import time
from uuid import UUID

import aiohttp
import jwt
from fastapi import HTTPException, Request, Response
from pydantic import AwareDatetime, BaseModel, Field

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert

from app.database import get_session_factory
from app.db_urls import ProductKey
from app.models import AppStoreVersionEvent
from app.products.mobile_release_config import env_value
from app.products.mobile_release_models import MobileProduct

logger = logging.getLogger("uvicorn.error.app_store")
READY = "READY_FOR_DISTRIBUTION"


class VersionTransition(BaseModel):
	event_id: UUID = Field(alias="id")
	version_id: UUID
	occurred_at: AwareDatetime = Field(alias="timestamp")
	state: str = Field(alias="newValue", pattern=r"^[A-Z_]{1,64}$")


async def release_label(version_id: UUID) -> str | None:
	"""Resolve the marketing version when a team API key is configured."""
	issuer = env_value("ASC_ISSUER_ID")
	key_id = env_value("ASC_KEY_ID")
	private_key = env_value("ASC_PRIVATE_KEY")
	if not any((issuer, key_id, private_key)):
		return None
	if not (issuer and key_id and private_key):
		logger.warning("App Store version lookup skipped: incomplete API configuration.")
		return None

	path = f"/v1/appStoreVersions/{version_id}"
	now = int(time())
	try:
		token = jwt.encode(
			{"iss": issuer, "iat": now, "exp": now + 300, "aud": "appstoreconnect-v1", "scope": [f"GET {path}"]},
			private_key,
			algorithm="ES256",
			headers={"kid": key_id},
		)
		async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as client:
			async with client.get(
				f"https://api.appstoreconnect.apple.com{path}",
				headers={"Authorization": f"Bearer {token}"},
				allow_redirects=False,
			) as response:
				response.raise_for_status()
				label = (await response.json())["data"]["attributes"]["versionString"]
				if not isinstance(label, str) or not 0 < len(label) <= 64:
					raise ValueError("Invalid versionString")
				return label
	except (aiohttp.ClientError, TimeoutError, jwt.PyJWTError, TypeError, ValueError, KeyError) as exc:
		logger.warning("App Store version lookup failed for %s (%s).", version_id, type(exc).__name__)
		return None


async def handle_app_store_webhook(product: MobileProduct, request: Request) -> Response:
	if product == "playspace":
		secret = env_value("COPA_ASC_WEBHOOK_SECRET") or env_value("PLAYSPACE_ASC_WEBHOOK_SECRET")
	else:
		secret = env_value("YEE_ASC_WEBHOOK_SECRET")
	if not secret:
		raise HTTPException(503, "App Store webhook secret is missing.")
	body = bytearray()
	async for chunk in request.stream():
		if len(body) + len(chunk) > 65536:
			raise HTTPException(413, "App Store event exceeds 64 KiB.")
		body.extend(chunk)
	expected = "hmacsha256=" + hmac.digest(secret.encode(), body, "sha256").hex()
	signature = request.headers.get("x-apple-signature", "")
	if not hmac.compare_digest(expected.encode(), signature.encode()):
		raise HTTPException(401, "Invalid App Store signature.")
	try:
		data = json.loads(body)["data"]
		if data["type"] != "appStoreVersionAppVersionStateUpdated":
			return Response(status_code=204)
		instance = data["relationships"]["instance"]["data"]
		if instance["type"] != "appStoreVersions":
			raise ValueError("Invalid version relationship")
		event = VersionTransition(id=data["id"], version_id=instance["id"], **data["attributes"])
	except (TypeError, KeyError, ValueError) as exc:
		raise HTTPException(400, "Invalid App Store event.") from exc

	async with get_session_factory(ProductKey(product))() as session:
		statement = (
			insert(AppStoreVersionEvent)
			.values(
				event_id=event.event_id,
				version_id=event.version_id,
				occurred_at=event.occurred_at,
				state=event.state,
			)
			.on_conflict_do_nothing(index_elements=["event_id"])
			.returning(AppStoreVersionEvent.event_id)
		)
		inserted = (await session.execute(statement)).scalar_one_or_none()
		if inserted is not None and event.state == READY:
			label = await release_label(event.version_id)
			if label:
				await session.execute(
					update(AppStoreVersionEvent)
					.where(AppStoreVersionEvent.event_id == inserted)
					.values(version_label=label)
				)
		await session.commit()

	if inserted is not None and event.state == READY:
		logger.info(
			"app_store_release_available app=%s version=%s occurred_at=%s "
			"resource=https://api.appstoreconnect.apple.com/v1/appStoreVersions/%s",
			"COPA" if product == "playspace" else "YEE",
			label or event.version_id,
			event.occurred_at.isoformat(),
			event.version_id,
		)
	return Response(status_code=204)
