"""Unified Web UI authentication, one-time launch tickets, and CSRF/Origin protection.

Implements the local and LAN security boundary owned by ``hyperled_core``:
- **One-time launch tickets** (``/auth?ticket=<hex>``) minted by ``main.py`` or
  ``hyperled-tray`` over the local ``0600`` runtime socket/file, exchanged for an
  ``HttpOnly; SameSite=Strict`` session cookie with zero passwords to type.
- **6-digit PIN pairing** for couch/phone LAN access when bound to ``0.0.0.0``.
- **Strict Host / Origin validation** and ``POST`` + ``application/json``
  enforcement on ``/api/*`` mutations to block DNS-rebinding and browser CSRF.
"""

from __future__ import annotations

import hmac
import secrets
import time
from http.cookies import SimpleCookie
from typing import Any


SESSION_COOKIE_NAME = "hyperled_session"
TICKET_TTL_S = 120.0
SESSION_TTL_S = 30 * 24 * 3600.0
PIN_TTL_S = 300.0


class WebAuthManager:
    """In-memory ticket, session-cookie, and 6-digit PIN authenticator."""

    def __init__(self, *, require_auth_on_loopback: bool = True):
        self.require_auth_on_loopback = bool(require_auth_on_loopback)
        self._tickets: dict[str, float] = {}
        self._sessions: dict[str, float] = {}
        self._active_pin: str | None = None
        self._pin_expires_at: float = 0.0

    def _prune(self, now: float | None = None) -> None:
        ts = now if now is not None else time.monotonic()
        expired_tickets = [k for k, exp in self._tickets.items() if exp <= ts]
        for k in expired_tickets:
            self._tickets.pop(k, None)
        expired_sessions = [k for k, exp in self._sessions.items() if exp <= ts]
        for k in expired_sessions:
            self._sessions.pop(k, None)
        if self._active_pin and self._pin_expires_at <= ts:
            self._active_pin = None

    def mint_ticket(self, ttl_s: float = TICKET_TTL_S) -> str:
        """Create a single-use launch ticket valid for ``ttl_s`` seconds."""
        now = time.monotonic()
        self._prune(now)
        ticket = secrets.token_urlsafe(24)
        self._tickets[ticket] = now + max(5.0, float(ttl_s))
        return ticket

    def redeem_ticket(self, ticket: str) -> str | None:
        """Consume a valid launch ticket and return a fresh session token, or ``None``."""
        clean = str(ticket or "").strip()
        if not clean:
            return None
        now = time.monotonic()
        self._prune(now)
        for stored in list(self._tickets.keys()):
            if hmac.compare_digest(stored, clean):
                self._tickets.pop(stored, None)
                return self.mint_session()
        return None

    def mint_session(self, ttl_s: float = SESSION_TTL_S) -> str:
        now = time.monotonic()
        self._prune(now)
        token = secrets.token_hex(32)
        self._sessions[token] = now + max(60.0, float(ttl_s))
        return token

    def mint_pairing_pin(self, ttl_s: float = PIN_TTL_S) -> str:
        """Generate a 6-digit pairing PIN valid for ``ttl_s`` seconds."""
        now = time.monotonic()
        self._prune(now)
        self._active_pin = f"{secrets.randbelow(1_000_000):06d}"
        self._pin_expires_at = now + max(30.0, float(ttl_s))
        return self._active_pin

    def redeem_pairing_pin(self, pin: str) -> str | None:
        clean = str(pin or "").strip()
        now = time.monotonic()
        self._prune(now)
        if not self._active_pin or not clean:
            return None
        if hmac.compare_digest(self._active_pin, clean):
            self._active_pin = None
            return self.mint_session()
        return None

    def is_session_valid(self, token: str | None) -> bool:
        clean = str(token or "").strip()
        if not clean:
            return False
        now = time.monotonic()
        self._prune(now)
        for stored in self._sessions:
            if hmac.compare_digest(stored, clean):
                return True
        return False

    def extract_session_from_headers(self, headers: dict[str, str]) -> str | None:
        auth_hdr = headers.get("authorization", "").strip()
        if auth_hdr.lower().startswith("bearer "):
            cand = auth_hdr[7:].strip()
            if cand:
                return cand
        raw_cookie = headers.get("cookie", "")
        if not raw_cookie:
            return None
        jar = SimpleCookie()
        try:
            jar.load(raw_cookie)
        except Exception:
            return None
        morsel = jar.get(SESSION_COOKIE_NAME)
        return morsel.value.strip() if morsel and morsel.value else None

    def is_request_authorized(self, headers: dict[str, str], peer_ip: str = "127.0.0.1") -> bool:
        if not self.require_auth_on_loopback and peer_ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            return True
        tok = self.extract_session_from_headers(headers)
        return self.is_session_valid(tok)

    @staticmethod
    def build_session_cookie_header(session_token: str, max_age_s: int = int(SESSION_TTL_S)) -> str:
        return (
            f"{SESSION_COOKIE_NAME}={session_token}; Path=/; Max-Age={int(max_age_s)}; "
            "HttpOnly; SameSite=Strict"
        )


def validate_http_host_and_origin(
    headers: dict[str, str],
    *,
    allowed_port: int,
    allow_lan_hosts: bool = False,
    extra_hosts: tuple[str, ...] = (),
) -> tuple[bool, str]:
    """Validate ``Host`` and ``Origin`` headers against DNS-rebinding and cross-site requests."""
    raw_host = headers.get("host", "").strip().lower()
    if not raw_host:
        return False, "Missing Host header"

    allowed_loopback = {
        f"127.0.0.1:{allowed_port}",
        f"localhost:{allowed_port}",
        f"[::1]:{allowed_port}",
        "127.0.0.1",
        "localhost",
        "[::1]",
    }
    for h in extra_hosts:
        clean_h = h.strip().lower()
        if clean_h:
            allowed_loopback.add(clean_h)
            allowed_loopback.add(f"{clean_h}:{allowed_port}")

    if not allow_lan_hosts and raw_host not in allowed_loopback:
        return False, f"Disallowed Host header: {raw_host}"

    origin = headers.get("origin", "").strip().lower()
    if origin:
        if origin == "null":
            return False, "Disallowed null Origin"
        stripped = origin
        for scheme in ("http://", "https://"):
            if stripped.startswith(scheme):
                stripped = stripped[len(scheme):]
                break
        stripped = stripped.split("/", 1)[0]
        if not allow_lan_hosts and stripped not in allowed_loopback:
            return False, f"Disallowed Origin header: {origin}"
        if allow_lan_hosts and stripped != raw_host:
            return False, f"Origin {origin} does not match Host {raw_host}"

    return True, ""
