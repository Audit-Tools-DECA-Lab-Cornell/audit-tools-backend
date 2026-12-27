"""The YEE accounts in the sample data work on local and test servers only.

Their password is in this repository, so a live server refuses them, ends their
open sessions, and never puts a changed account back.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.demo_accounts import DEFAULT_YEE_DEMO_EMAILS, SEEDED_YEE_EMAILS
from app.main import app
from app.models import User
from app.seed import _build_yee_entities
from tests.products.playspace.conftest import PlayspaceSeedSnapshot
from tests.products.yee._helpers import (
	SEED_AUDITOR_EMAIL,
	SEED_PASSWORD,
	_bearer_headers,
	_login_auditor,
	_signup_primary_manager,
)


@pytest.fixture
def live_server(monkeypatch: pytest.MonkeyPatch) -> None:
	"""Run the app the way it runs on Render."""

	monkeypatch.setenv("RENDER", "true")


async def _change_email(session_factory: async_sessionmaker[AsyncSession], old: str, new: str) -> None:
	"""Give a user another address."""

	async with session_factory() as session:
		await session.execute(update(User).where(User.email == old).values(email=new))
		await session.commit()


def test_lock_covers_the_whole_sample_data() -> None:
	"""An account that is added to the sample data has to be added to the lock too."""

	assert {entity.email for entity in _build_yee_entities() if isinstance(entity, User)} == SEEDED_YEE_EMAILS


@pytest.mark.usefixtures("live_server")
@pytest.mark.parametrize("email", sorted(SEEDED_YEE_EMAILS))
def test_live_server_refuses_seeded_sign_in(yee_client: TestClient, email: str) -> None:
	"""No seeded account can sign in on a live server, whatever the case of the address."""

	for typed_email in (email, f" {email.upper()} "):
		response = yee_client.post("/yee/auth/login", json={"email": typed_email, "password": SEED_PASSWORD})
		assert response.status_code == 403, response.text
		assert response.json() == {"detail": "This demo account is locked. Please sign in with your own account."}


@pytest.mark.parametrize("email", [SEED_AUDITOR_EMAIL, "riverbend-auditor1@example.org"])
def test_live_server_ends_open_seeded_sessions(
	yee_client: TestClient, monkeypatch: pytest.MonkeyPatch, email: str
) -> None:
	"""A seeded account's session that is already open stops working on a live server."""

	headers = _bearer_headers(_login_auditor(yee_client, email))
	assert yee_client.get("/yee/auth/me", headers=headers).status_code == 200

	monkeypatch.setenv("RENDER", "true")
	assert yee_client.get("/yee/auth/me", headers=headers).status_code == 401


@pytest.mark.usefixtures("live_server")
def test_live_server_keeps_other_accounts(
	yee_client: TestClient,
	yee_test_session_factory: async_sessionmaker[AsyncSession],
) -> None:
	"""Every other account signs in and keeps its session on a live server."""

	manager = _signup_primary_manager(yee_client, yee_test_session_factory)
	assert yee_client.get("/yee/auth/me", headers=manager["headers"]).status_code == 200


@pytest.mark.usefixtures("live_server")
def test_live_server_keeps_test_auditors(
	yee_client: TestClient,
	yee_test_session_factory: async_sessionmaker[AsyncSession],
) -> None:
	"""The accounts from scripts/add_test_auditors.py keep working on a live server."""

	test_auditor_email = "test-auditor-02@example.org"
	asyncio.run(_change_email(yee_test_session_factory, SEED_AUDITOR_EMAIL, test_auditor_email))
	try:
		headers = _bearer_headers(_login_auditor(yee_client, test_auditor_email))
		assert yee_client.get("/yee/auth/me", headers=headers).status_code == 200
	finally:
		asyncio.run(_change_email(yee_test_session_factory, test_auditor_email, SEED_AUDITOR_EMAIL))


@pytest.mark.usefixtures("live_server")
def test_live_server_keeps_playspace_user_with_a_demo_address(
	playspace_client: TestClient,
	playspace_seed_snapshot: PlayspaceSeedSnapshot,
	playspace_test_session_factory: async_sessionmaker[AsyncSession],
) -> None:
	"""The lock is for YEE users only, although both products share the token check."""

	seeded_email = playspace_seed_snapshot.seeded_auditor_email
	demo_email = DEFAULT_YEE_DEMO_EMAILS[0]

	asyncio.run(_change_email(playspace_test_session_factory, seeded_email, demo_email))
	try:
		login = playspace_client.post("/playspace/auth/login", json={"email": demo_email, "password": SEED_PASSWORD})
		assert login.status_code == 200, login.text
		headers = _bearer_headers(login.json()["access_token"])
		for path in ("/playspace/auth/me", "/playspace/me", "/playspace/api/notifications"):
			response = playspace_client.get(path, headers=headers)
			assert response.status_code == 200, f"{path}: {response.text}"
	finally:
		asyncio.run(_change_email(playspace_test_session_factory, demo_email, seeded_email))


def test_server_start_leaves_demo_accounts_alone(
	yee_client: TestClient,
	yee_test_session_factory: async_sessionmaker[AsyncSession],
) -> None:
	"""Starting the server does not put a demo account's password back."""

	email = DEFAULT_YEE_DEMO_EMAILS[-1]

	async def _set_password_hash(password_hash: str) -> str:
		async with yee_test_session_factory() as session:
			previous = (await session.execute(select(User.password_hash).where(User.email == email))).scalar_one()
			await session.execute(update(User).where(User.email == email).values(password_hash=password_hash))
			await session.commit()
		return previous

	seeded_hash = asyncio.run(_set_password_hash("changed"))
	with TestClient(app):
		pass
	assert asyncio.run(_set_password_hash(seeded_hash)) == "changed"
