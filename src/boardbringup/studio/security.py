"""Loopback-only authentication and request-header validation."""
from __future__ import annotations

import math
import secrets
import threading
import time
from collections.abc import Sequence

MAX_BODY_BYTES = 2 * 1024 * 1024
STATIC_FILES = {"/": "index.html", "/index.html": "index.html",
                "/app.css": "app.css", "/app.js": "app.js"}


class StudioSecurity:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.bootstrap_token: str | None = secrets.token_urlsafe(32)
        self._bootstrap_tickets: dict[str, float] = {}
        self._preview_tickets: dict[str, tuple[str, float]] = {}
        self._used_bootstrap_tokens: set[str] = set()
        self._session_tokens: set[str] = set()
        self._session_token: str | None = None

    @staticmethod
    def _matches(left: str, right: str) -> bool:
        return secrets.compare_digest(left.encode("utf-8"), right.encode("utf-8"))

    def issue_bootstrap_ticket(self, ttl_seconds: float = 120.0) -> str:
        if not math.isfinite(ttl_seconds) or ttl_seconds <= 0:
            raise ValueError("Bootstrap ticket TTL must be finite and positive")
        with self._lock:
            now = time.monotonic()
            self._bootstrap_tickets = {ticket: expires for ticket, expires in self._bootstrap_tickets.items()
                                       if expires > now}
            ticket = secrets.token_urlsafe(32)
            self._bootstrap_tickets[ticket] = now + ttl_seconds
            return ticket

    def issue_preview_ticket(self, artifact_id: str, ttl_seconds: float = 60.0) -> str:
        if not artifact_id or not math.isfinite(ttl_seconds) or ttl_seconds <= 0:
            raise ValueError("Preview ticket requires an artifact_id and positive finite TTL")
        with self._lock:
            now = time.monotonic()
            self._preview_tickets = {ticket: value for ticket, value in self._preview_tickets.items()
                                     if value[1] > now}
            ticket = secrets.token_urlsafe(32)
            self._preview_tickets[ticket] = (artifact_id, now + ttl_seconds)
            return ticket

    def consume_preview_ticket(self, ticket: str) -> str:
        with self._lock:
            now = time.monotonic()
            matched = next((key for key in self._preview_tickets if self._matches(ticket, key)), None)
            if not ticket or matched is None:
                raise PermissionError("Invalid or expired preview ticket")
            artifact_id, expires = self._preview_tickets.pop(matched)
            if expires <= now:
                raise PermissionError("Invalid or expired preview ticket")
            return artifact_id

    def exchange_bootstrap_token(self, token: str) -> str:
        with self._lock:
            if not token or any(self._matches(token, used) for used in self._used_bootstrap_tokens):
                raise PermissionError("Invalid or already consumed bootstrap token")
            initial = self.bootstrap_token is not None and self._matches(token, self.bootstrap_token)
            ticket = next((value for value in self._bootstrap_tickets if self._matches(token, value)), None)
            if not initial and (ticket is None or self._bootstrap_tickets[ticket] <= time.monotonic()):
                if ticket is not None:
                    del self._bootstrap_tickets[ticket]
                raise PermissionError("Invalid or already consumed bootstrap token")
            if initial:
                self.bootstrap_token = None
            if ticket is not None:
                del self._bootstrap_tickets[ticket]
            self._used_bootstrap_tokens.add(token)
            self._session_token = secrets.token_urlsafe(32)
            self._session_tokens.add(self._session_token)
            return self._session_token

    @staticmethod
    def validate_host(host_values: Sequence[str], expected_host: str) -> bool:
        return len(host_values) == 1 and host_values[0].lower() == expected_host.lower()

    @staticmethod
    def validate_origin(origin_values: Sequence[str], expected_origin: str) -> bool:
        return len(origin_values) == 1 and origin_values[0] == expected_origin

    def validate_session_token(self, token: str | None) -> bool:
        with self._lock:
            if not token:
                return False
            matched = False
            for active_token in self._session_tokens:
                matched |= self._matches(token, active_token)
            return matched
