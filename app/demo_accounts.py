"""Shared helpers for stable seeded YEE demo-account protection."""

from __future__ import annotations

import os

from app.db_urls import is_live_server

DEFAULT_YEE_DEMO_EMAILS: tuple[str, ...] = (
	"manager-demo@yee.local",
	"admin-demo@yee.local",
	"auditor-demo-1@yee.local",
	"auditor-demo-2@yee.local",
	"auditor-demo-3@yee.local",
	"farah.khan@example.org",
	"jordan.alvarez@example.org",
)

_GENERATED_ORGS = ("riverbend", "summit")

# Every account that app/seed.py creates in the YEE database.
SEEDED_YEE_EMAILS: frozenset[str] = frozenset(
	(
		*DEFAULT_YEE_DEMO_EMAILS,
		"pending-auditor@yee.local",
		"former-manager@yee.local",
		*(f"{org}-manager{number}@example.org" for org in _GENERATED_ORGS for number in range(1, 4)),
		*(f"{org}-auditor{number}@example.org" for org in _GENERATED_ORGS for number in range(1, 8)),
		*(f"{org}-pending-auditor@example.org" for org in _GENERATED_ORGS),
	)
)


def get_protected_yee_demo_emails() -> tuple[str, ...]:
	"""Return the protected seeded YEE demo emails.

	Operators can override the list with ``PROTECTED_YEE_DEMO_EMAILS`` as a
	comma-separated env var. When unset, the deterministic seeded email set is
	protected by default so shared demo credentials remain stable.
	"""

	configured = os.getenv("PROTECTED_YEE_DEMO_EMAILS", "").strip()
	if not configured:
		return DEFAULT_YEE_DEMO_EMAILS
	emails = tuple(dict.fromkeys(part.strip().lower() for part in configured.split(",") if part.strip()))
	return emails or DEFAULT_YEE_DEMO_EMAILS


def is_protected_yee_demo_email(email: str | None) -> bool:
	"""Return True when the email belongs to a protected YEE demo identity."""

	if email is None:
		return False
	return email.strip().lower() in set(get_protected_yee_demo_emails())


def is_locked_yee_demo_email(email: str) -> bool:
	"""Return True when this server must refuse a seeded YEE account.

	Their shared password is in this repository, so they work on local and test
	servers only. ``PROTECTED_YEE_DEMO_EMAILS`` has no effect here.
	"""

	return email.strip().lower() in SEEDED_YEE_EMAILS and is_live_server()
