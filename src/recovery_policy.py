"""Bounded self-healing policy for provider reads, explicit quota rejections and durable jobs.

Ambiguous writes are never retried here. The existing external-command outbox owns
delivery identity and reconciliation. No credentials or message contents are logged.
"""
from __future__ import annotations
import json
import random
import threading
import time
from datetime import timedelta
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone

TRANSIENT_HTTP = {408, 429, 500, 502, 503, 504}
QUOTA_REASONS = {"ratelimitexceeded", "userratelimitexceeded", "quotaexceeded"}
_pace_lock = threading.Lock()
_next_request = 0.0


def quota_rejected(response):
    status = getattr(response, "status_code", 200 if getattr(response, "ok", False) else 0)
    if status == 429:
        return True
    if status != 403:
        return False
    try:
        error = response.json().get("error", {})
        return any(str(x.get("reason", "")).lower() in QUOTA_REASONS
                   for x in error.get("errors", []))
    except (AttributeError, TypeError, ValueError):
        return False


def retry_delay(attempt, retry_after=None, *, base=2, cap=60, jitter=random.random):
    delay = min(cap, base * (2 ** max(0, attempt))) * (0.75 + 0.25 * jitter())
    if retry_after:
        try:
            requested = float(retry_after)
        except (TypeError, ValueError):
            try:
                requested = (parsedate_to_datetime(retry_after) - datetime.now(timezone.utc)).total_seconds()
            except (TypeError, ValueError, OverflowError):
                requested = 0
        delay = max(delay, requested)
    # Do not retry earlier than the provider asks when beyond our worker budget.
    return delay if delay <= cap else None


def _pace(interval=1.5):
    global _next_request
    with _pace_lock:
        remaining = _next_request - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)
        _next_request = time.monotonic() + interval


def provider_request(call, *args, write=False, attempts=3, pause=time.sleep,
                     pace=_pace, transient_exceptions=(TimeoutError, ConnectionError), **kwargs):
    """Retry safe reads or explicit quota rejections only; never replay ambiguous sends."""
    for n in range(attempts):
        pace()
        try:
            response = call(*args, **kwargs)
        except transient_exceptions:
            if write or n + 1 == attempts:
                raise
            pause(retry_delay(n))
            continue
        transient = quota_rejected(response) or (not write and getattr(response, "status_code", 200 if getattr(response, "ok", False) else 0) in TRANSIENT_HTTP)
        if not transient or n + 1 == attempts:
            return response
        delay = retry_delay(n, getattr(response, "headers", {}).get("Retry-After"), base=10 if quota_rejected(response) else 2)
        if delay is None:
            return response
        pause(delay)


def gmail_request(call, *args, write=False, **kwargs):
    import requests
    return provider_request(call, *args, write=write,
                            transient_exceptions=(requests.Timeout, requests.ConnectionError), **kwargs)


def run_attempt(error):
    try:
        return max(1, int(json.loads(error or "{}").get("attempt", 1)))
    except (TypeError, ValueError, AttributeError):
        return 1


def claim_decision(status, started_at, completed_at, error, now):
    """Succeed once per window; allow bounded retries after failure or stale ownership."""
    attempt = run_attempt(error)
    if status == "succeeded":
        return "succeeded", attempt, 0
    if status == "running" and started_at and now - started_at < timedelta(minutes=45):
        return "running", attempt, 0
    if attempt >= 4:
        return "exhausted", attempt, 0
    if status == "failed" and completed_at:
        ready = completed_at + timedelta(seconds=min(600, 60 * 2 ** (attempt - 1)))
        if now < ready:
            return "cooldown", attempt, max(1, int((ready - now).total_seconds()))
    if status not in {"failed", "running"}:
        return "unknown", attempt, 0
    return "retry", attempt + 1, 0


def recovery_summary(result):
    """Safe metrics and machine-readable incident classification for operators."""
    if result.get("ok") is True:
        return {"state": "healthy", "action": "none"}
    error = str(result.get("error") or "")
    status = result.get("status", "")
    if status == "running":
        return {"state": "in_progress", "action": "wait_for_lease"}
    if status == "cooldown":
        return {"state": "recovering", "action": "retry_after_backoff"}
    if status == "exhausted":
        return {"state": "needs_review", "action": "retry_budget_exhausted"}
    if error == "INBOUND_SCAN_FAILED":
        return {"state": "recovering", "action": "pause_sends_until_inbox_recovers"}
    return {"state": "degraded", "action": "retry_safe_work_or_review"}
