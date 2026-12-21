"""Conservative interpretation of the app-server account quota view."""
import math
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
