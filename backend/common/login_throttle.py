"""Login throttling shared by every login surface of the project.

Policy: **five failed attempts per login route, then a five minute cool
down.** The counter lives in the default Django cache, which in
production is Redis and therefore shared across the Gunicorn workers
(the local dev server falls back to a per-process LocMem cache, which is
good enough for development).

Two counters guard each route:

- one per **account** (``user``): protects an account from being attacked
  from many different IPs;
- one per **IP**: stops a single host from spraying many accounts.

The caller is locked out as soon as either counter reaches the limit, and
the failure response says how many attempts are left.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from functools import wraps

from django.core.cache import cache
from django.http import JsonResponse

MAX_ATTEMPTS = 5
# The per-IP limit is looser on purpose: a clinic works behind a single NAT,
# so five typos from anyone would lock the whole office out. The per-account
# limit is the one that protects an account; the per-IP one only has to
# stop a host from spraying many accounts.
MAX_ATTEMPTS_PER_IP = 20
LOCKOUT_SECONDS = 300
CACHE_PREFIX = "login_throttle"


@dataclass(frozen=True)
class LoginAttemptState:
    """State of the login throttle for one scope."""

    allowed: bool
    attempts: int
    remaining: int
    retry_after: int
    limit: int = MAX_ATTEMPTS


def client_ip(request) -> str:
    """Best-effort client IP, not spoofable by the caller.

    Nginx sets ``X-Real-IP`` to the peer address and APPENDS the peer to
    ``X-Forwarded-For`` (``$proxy_add_x_forwarded_for``), so the LAST value
    of that header is the real client. Taking the FIRST one would let any
    caller send its own ``X-Forwarded-For`` and get a fresh counter on
    every request, which would defeat the per-IP limit entirely.
    """
    if request is None:
        return ""
    real_ip = request.META.get("HTTP_X_REAL_IP")
    if real_ip:
        return real_ip.strip()
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        last = forwarded.split(",")[-1].strip()
        if last:
            return last
    return (request.META.get("REMOTE_ADDR") or "").strip()


def _counters(scope: str, identifier: str, ip: str) -> list[tuple[str, int]]:
    """The counters guarding a scope, with the limit of each one."""
    counters: list[tuple[str, int]] = []
    if identifier:
        counters.append(
            (f"{CACHE_PREFIX}:{scope}:user:{identifier.strip().lower()}", MAX_ATTEMPTS)
        )
    if ip:
        counters.append((f"{CACHE_PREFIX}:{scope}:ip:{ip}", MAX_ATTEMPTS_PER_IP))
    return counters


def _read(key: str) -> tuple[int, float]:
    raw = cache.get(key)
    if not raw:
        return 0, 0.0
    try:
        data = json.loads(raw)
        return int(data.get("n", 0)), float(data.get("ts", 0.0))
    except (TypeError, ValueError, AttributeError):
        return 0, 0.0


def attempt_state(scope: str, identifier: str, ip: str) -> LoginAttemptState:
    """Current state, without mutating anything."""
    worst: LoginAttemptState | None = None
    for key, limit in _counters(scope, identifier, ip):
        count, last_failure = _read(key)
        retry_after = 0
        if count >= limit:
            retry_after = max(0, int(LOCKOUT_SECONDS - (time.time() - last_failure)))
        state = LoginAttemptState(
            allowed=count < limit,
            attempts=count,
            remaining=max(0, limit - count),
            retry_after=retry_after,
            limit=limit,
        )
        if worst is None or state.remaining < worst.remaining:
            worst = state
    if worst is None:
        return LoginAttemptState(True, 0, MAX_ATTEMPTS, 0, MAX_ATTEMPTS)
    return worst


def register_failure(scope: str, identifier: str, ip: str) -> LoginAttemptState:
    """Record a failed attempt and return the new state."""
    now = time.time()
    for key, _limit in _counters(scope, identifier, ip):
        count, _ = _read(key)
        count += 1
        # The TTL is the cool down measured from the LAST failure, so the
        # counter expires exactly when the lockout ends.
        cache.set(key, json.dumps({"n": count, "ts": now}), LOCKOUT_SECONDS)
    return attempt_state(scope, identifier, ip)


def clear_attempts(scope: str, identifier: str, ip: str) -> None:
    """Forget the counters after a successful login."""
    for key, _limit in _counters(scope, identifier, ip):
        cache.delete(key)


def remaining_text(state: LoginAttemptState) -> str:
    if state.remaining <= 0:
        return (
            f"Superaste el limite de {state.limit} intentos. "
            f"Espera {state.retry_after} segundos antes de volver a intentar."
        )
    plural = "intento" if state.remaining == 1 else "intentos"
    return (
        f"Te quedan {state.remaining} {plural} antes del bloqueo de "
        f"{LOCKOUT_SECONDS // 60} minutos."
    )


def blocked_text(state: LoginAttemptState) -> str:
    return (
        f"Demasiados intentos fallidos. Espera {state.retry_after} segundos "
        f"antes de volver a intentar."
    )


def identifier_from_payload(request, field: str) -> str:
    """Read the identifier (username, kiosk code...) from a JSON body."""
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (ValueError, TypeError, UnicodeDecodeError):
        return ""
    if not isinstance(payload, dict):
        return ""
    return str(payload.get(field) or "").strip()


def _with_remaining(response, state: LoginAttemptState):
    """Append the remaining attempts to a JSON error response."""
    try:
        data = json.loads(response.content.decode("utf-8"))
    except (ValueError, TypeError, UnicodeDecodeError):
        return response
    if not isinstance(data, dict):
        return response
    detail = data.get("detail")
    if isinstance(detail, str) and detail:
        data["detail"] = f"{detail} {remaining_text(state)}"
    data["intentosRestantes"] = state.remaining
    data["esperaSegundos"] = state.retry_after
    response.content = json.dumps(data, ensure_ascii=False)
    return response


def throttle_login(scope: str, identifier_field: str):
    """Throttle a JSON login view.

    Blocks the request when the route already burned its attempts, counts
    the failures, and tells the caller how many attempts are left.
    """

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            identifier = identifier_from_payload(request, identifier_field)
            ip = client_ip(request)

            state = attempt_state(scope, identifier, ip)
            if not state.allowed:
                return JsonResponse(
                    {
                        "detail": blocked_text(state),
                        "intentosRestantes": 0,
                        "esperaSegundos": state.retry_after,
                    },
                    status=429,
                )

            response = view(request, *args, **kwargs)

            if response.status_code == 401:
                state = register_failure(scope, identifier, ip)
                _with_remaining(response, state)
            elif response.status_code < 400:
                clear_attempts(scope, identifier, ip)

            return response

        return wrapper

    return decorator


__all__ = [
    "MAX_ATTEMPTS",
    "MAX_ATTEMPTS_PER_IP",
    "LOCKOUT_SECONDS",
    "LoginAttemptState",
    "attempt_state",
    "blocked_text",
    "clear_attempts",
    "client_ip",
    "identifier_from_payload",
    "register_failure",
    "remaining_text",
    "throttle_login",
]
