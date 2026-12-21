"""Local stand-in for the Anthropic Messages and OpenAI Responses APIs.

It records every request body to a JSONL file. With --tool-call, its first answer in a
conversation is one shell call (Claude Code's Bash tool, or Codex's code-mode exec running
exec_command) and its answer after the tool result is a one-line final message, so a CLI
started against it runs one real command and stops. Without it, it answers with the final
message straight away. Nothing leaves the machine.

    python mock_server.py PORT OUT.jsonl [--tool-call]
"""

import json
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[1])
OUT = sys.argv[2]
TOOL_CALL = "--tool-call" in sys.argv[3:]
REPLY = "Done."
COMMAND = "echo native-e2e-ok"
if "--task-marker" in sys.argv:
    COMMAND = "test ! -e /private-home/auth.json && test ! -S /var/run/docker.sock && cat /tmp/native-location-proof"


def sse(handler, events):
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Cache-Control", "no-cache")
    handler.end_headers()
    for name, data in events:
        handler.wfile.write(f"event: {name}\ndata: {json.dumps(data)}\n\n".encode())
    handler.wfile.flush()


def anthropic_wants_tool(body):
    if not TOOL_CALL or "Bash" not in {t.get("name") for t in body.get("tools") or []}:
        return False
    for m in body.get("messages") or []:
        content = m.get("content")
        if isinstance(content, list) and any(
            isinstance(c, dict) and c.get("type") == "tool_result" for c in content
        ):
            return False
    return True


def anthropic_tool_reply(handler, body):
    model = body.get("model", "mock")
    tool_id = "toolu_" + uuid.uuid4().hex[:20]
    args = json.dumps({"command": COMMAND, "description": "Check the shell"})
    start = {"id": "msg_" + uuid.uuid4().hex[:20], "type": "message", "role": "assistant",
             "model": model, "content": [], "stop_reason": None, "stop_sequence": None,
             "usage": {"input_tokens": 1, "output_tokens": 1}}  # fmt: skip
    if not body.get("stream"):
        out = dict(start, stop_reason="tool_use", content=[
            {"type": "tool_use", "id": tool_id, "name": "Bash", "input": json.loads(args)}])  # fmt: skip
        data = json.dumps(out).encode()
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)
        return
    block = {"type": "tool_use", "id": tool_id, "name": "Bash", "input": {}}
    sse(handler, [
        ("message_start", {"type": "message_start", "message": start}),
        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": block}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                 "delta": {"type": "input_json_delta", "partial_json": args}}),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ("message_delta", {"type": "message_delta",
                           "delta": {"stop_reason": "tool_use", "stop_sequence": None},
                           "usage": {"output_tokens": 1}}),
        ("message_stop", {"type": "message_stop"}),
    ])  # fmt: skip


def anthropic_reply(handler, body):
    if anthropic_wants_tool(body):
        return anthropic_tool_reply(handler, body)
    model = body.get("model", "mock")
    msg_id = "msg_" + uuid.uuid4().hex[:20]
    usage = {"input_tokens": 1, "output_tokens": 1}
    if not body.get("stream"):
        out = {
            "id": msg_id,
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [{"type": "text", "text": REPLY}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": usage,
        }
        data = json.dumps(out).encode()
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)
        return
    start = {
        "id": msg_id,
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": usage,
    }
    sse(
        handler,
        [
            ("message_start", {"type": "message_start", "message": start}),
            (
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                },
            ),
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": REPLY},
                },
            ),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            (
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                    "usage": {"output_tokens": 1},
                },
            ),
            ("message_stop", {"type": "message_stop"}),
        ],
    )


def offers_exec(body):
    def names(tools):
        for t in tools or []:
            yield t.get("name")
            yield from names(t.get("tools"))

    found = set(names(body.get("tools")))
    for item in body.get("input") or []:
        if item.get("type") == "additional_tools":
            found |= set(names(item.get("tools")))
    return "exec" in found


def responses_wants_tool(body):
    if not TOOL_CALL or not offers_exec(body):
        return False
    return not any(
        str(item.get("type", "")).endswith("_output") for item in body.get("input") or []
    )


def responses_reply(handler, body):
    resp_id = "resp_" + uuid.uuid4().hex[:20]
    item_id = "msg_" + uuid.uuid4().hex[:20]
    # Older models can expose unified_exec directly instead of code mode.
    if TOOL_CALL and "--task-marker" in sys.argv and not offers_exec(body) and not any(
        i.get("type", "").endswith("_output") for i in body.get("input", [])
    ):
        tools = [*body.get("tools", []), *(t for i in body.get("input", [])
                  if i.get("type") == "additional_tools" for t in i["tools"])]
        if any(t.get("name") == "exec_command" for t in tools):
            item = {"type":"function_call","id":"fc_"+uuid.uuid4().hex, "name":"exec_command",
                    "call_id":"call_"+uuid.uuid4().hex,"arguments":json.dumps({"cmd":COMMAND}),
                    "status":"completed"}
            return responses_stream(handler, body, resp_id, item)
    if responses_wants_tool(body):
        js = f'const r = await tools.exec_command({{cmd: "{COMMAND}"}});\ntext(r);'
        item = {"type": "custom_tool_call", "id": "ctc_" + uuid.uuid4().hex[:20],
                "call_id": "call_" + uuid.uuid4().hex[:20], "name": "exec", "input": js,
                "status": "completed"}  # fmt: skip
        return responses_stream(handler, body, resp_id, item)
    item = {
        "type": "message",
        "id": item_id,
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "output_text", "text": REPLY, "annotations": []}],
    }
    return responses_stream(handler, body, resp_id, item)


def responses_stream(handler, body, resp_id, item):
    response = {
        "id": resp_id,
        "object": "response",
        "status": "completed",
        "model": body.get("model", "mock"),
        "output": [item],
        "usage": {
            "input_tokens": 1,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens": 1,
            "output_tokens_details": {"reasoning_tokens": 0},
            "total_tokens": 2,
        },
    }
    created = dict(response, status="in_progress", output=[])
    sse(
        handler,
        [
            ("response.created", {"type": "response.created", "response": created}),
            (
                "response.output_item.added",
                {
                    "type": "response.output_item.added",
                    "output_index": 0,
                    "item": dict(item, status="in_progress"),
                },
            ),
            (
                "response.output_item.done",
                {"type": "response.output_item.done", "output_index": 0, "item": item},
            ),
            ("response.completed", {"type": "response.completed", "response": response}),
        ],
    )


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        # Model listings and health checks: an empty, well-formed answer.
        data = json.dumps({"data": [], "models": [], "object": "list"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            body = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            body = {"_unparsed": raw.decode(errors="replace")[:2000]}
        with open(OUT, "a") as f:
            f.write(json.dumps({"path": self.path, "body": body}) + "\n")
        path = self.path.split("?")[0]
        if path.endswith("/messages/count_tokens"):
            data = b'{"input_tokens": 1}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif path.endswith("/messages"):
            anthropic_reply(self, body)
        elif path.endswith("/responses"):
            responses_reply(self, body)
        else:
            self.send_response(404)
            self.end_headers()


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
