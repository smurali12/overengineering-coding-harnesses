"""Conservative interpretation of the app-server account quota view."""
import asyncio
import math
import random
import re
import time


def quota_state(response, now=None):
    now = time.time() if now is None else now
    if not isinstance(response, dict):
        return "unknown", None
    indexed = response.get("rateLimitsByLimitId")
    if indexed is not None and not isinstance(indexed, dict):
        return "unknown", None
    buckets = [response.get("rateLimits"), *(indexed or {}).values()]
    windows, resets = [], []
    denied = response.get("ordinaryUsageAllowed") is False
    ambiguous = False
    for bucket in buckets:
        if bucket is None:
            continue
        if not isinstance(bucket, dict):
            ambiguous = True
            continue
        # These flags apply to the bucket. Only per-window usage identifies a reset.
        denied |= bool(bucket.get("rateLimitReachedType") or bucket.get("spendControlReached"))
        credits = bucket.get("credits")
        if isinstance(credits, dict) and (credits.get("hasCredits") or credits.get("unlimited")):
            return "credits_present", None
        for key in ("primary", "secondary"):
            window = bucket.get(key)
            if window is None:
                continue
            used = window.get("usedPercent") if isinstance(window, dict) else None
            if type(used) not in (int, float) or not math.isfinite(used) or used < 0:
                ambiguous = True
                continue
            windows.append(window)
            if used >= 100:
                resets.append(window.get("resetsAt"))
    if resets or denied:
        valid_resets = resets and all(
            type(reset) in (int, float) and math.isfinite(reset) and reset > now
            for reset in resets
        )
        return "paused", max(resets) if valid_resets else None
    return ("ready" if windows and not ambiguous else "unknown"), None


class QuotaReadError(RuntimeError):
    def __init__(self, status):
        self.status = status
        super().__init__(status)


async def read_quota_with_retry(server, record=lambda event: None, wait=lambda seconds: None):
    """Retry only the read RPC on the same connection, with a bounded deadline."""
    from .protocol import ProtocolError, RpcError, read_quota

    for attempt in range(1, 5):
        started = time.monotonic()
        code = None
        try:
            async with asyncio.timeout(15):
                result = await read_quota(server)
        except TimeoutError:
            status = "quota_service_unavailable"
            detail = "RPC timed out"
        except RpcError as error:
            code = error.code
            message = error.detail.lower()
            if re.search(r"authentication required|unauthorized|forbidden|(?:http(?:/\d(?:\.\d)?)?|status(?: code)?)[ : =]+(?:401|403)\b", message):
                status, detail = "authentication_error", "server rejected authentication or authorization"
            elif code == -32603:
                status = "quota_service_unavailable"
                detail = "no snapshots returned" if "no snapshots returned" in message else "internal RPC error"
            else:
                status, detail = "protocol_error", "unexpected quota RPC error"
        except (ProtocolError, ValueError, KeyError, TypeError, OSError):
            status, detail = "protocol_error", "quota response or connection invalid"
        else:
            record({"event": "quota_read", "attempt": attempt, "status": "received",
                    "elapsed_seconds": time.monotonic() - started})
            return result

        elapsed = time.monotonic() - started
        record({"event": "quota_read", "attempt": attempt, "status": status,
                "rpc_code": code, "detail": detail, "elapsed_seconds": elapsed})
        if status == "quota_service_unavailable":
            wait(elapsed)
        if status != "quota_service_unavailable" or attempt == 4:
            raise QuotaReadError(status)
        delay = 2 ** (attempt - 1) * random.uniform(0.75, 1.25)
        record({"event": "quota_backoff", "attempt": attempt, "planned_seconds": delay})
        started = time.monotonic()
        try:
            await asyncio.sleep(delay)
        finally:
            elapsed = time.monotonic() - started
            wait(elapsed)
            record({"event": "quota_backoff_end", "attempt": attempt, "elapsed_seconds": elapsed})
