"""Shared event and quota helpers used by the text adapter."""
import json
import time


def append(path, event):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"time": time.time(), **event}) + "\n")


def usage_error(value):
    return isinstance(value, dict) and value.get("codexErrorInfo") == "usageLimitExceeded"
