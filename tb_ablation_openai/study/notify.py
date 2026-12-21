"""Optional ntfy delivery. Benchmark data stays out of messages by default."""
import os
import sys
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener



class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def notify(title, message):
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        return True
    token = os.environ.get("NTFY_TOKEN")
    try:
        base = os.environ.get("NTFY_URL", "https://ntfy.sh").rstrip("/")
        address = urlsplit(base)
        if address.scheme != "https" or not address.hostname or address.username or address.query or address.fragment:
            raise ValueError("ntfy requires HTTPS")
        headers = {"Title": title}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = Request(f"{base}/{quote(topic, safe='')}", data=message.encode(), headers=headers)
        with build_opener(NoRedirect()).open(request, timeout=3):
            pass
        return True
    except Exception as error:
        # Do not print the URL, topic, or authorization data.
        print(f"ntfy delivery failed ({type(error).__name__})", file=sys.stderr)
        return False


if __name__ == "__main__":
    if not os.environ.get("NTFY_TOPIC"):
        raise SystemExit("Set NTFY_TOPIC first")
    raise SystemExit(0 if notify("ResearchEval test", "Phone notifications are configured.") else 1)
