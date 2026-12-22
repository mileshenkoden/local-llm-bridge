#!/usr/bin/env python3
"""MCP stdio bridge (for MCP clients (Claude Code, etc.)): exposes the local model as tools ask_local_model + record_outcome.

Stdlib only. Newline-delimited JSON-RPC 2.0 on stdin/stdout (MCP stdio transport).
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import local_llm as core  # noqa: E402

ASK = {
    "name": "ask_local_model",
    "description": (
        "Delegate a SIMPLE, self-contained subtask to a small local model (Qwen3.5 4B on this Mac; free, "
        "private, offline, ~5-6 tokens/s, 8K context). Good for: short summaries, extraction, classification, "
        "docstrings, translation, rename ideas, commit messages, regex drafts, test data. NOT for: architecture, "
        "multi-file changes, debugging, security review. Pass files by path in `files` instead of pasting them. "
        "Keep max_tokens small. Verify output, then call record_outcome with the returned id."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "task": {"type": "string", "description": "What to do, stated completely."},
            "category": {"type": "string", "enum": core.CATEGORIES, "description": "Task category for the ledger."},
            "files": {"type": "array", "items": {"type": "string"}, "description": "Absolute paths the bridge reads itself."},
            "context": {"type": "string", "description": "Short extra text (prefer files)."},
            "max_tokens": {"type": "integer", "default": 512},
            "out_path": {"type": "string", "description": "Write the answer to this file and return only a short receipt."},
            "think": {"type": "boolean", "default": False, "description": "Step-by-step reasoning (much slower)."},
        },
        "required": ["task", "category"],
    },
}

OUTCOME = {
    "name": "record_outcome",
    "description": "Record how a delegation turned out, for the auditor: accepted (used as is), edited (needed fixes), rejected (redone elsewhere).",
    "inputSchema": {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "outcome": {"type": "string", "enum": ["accepted", "edited", "rejected"]},
            "note": {"type": "string", "description": "One line: what was wrong, if anything."},
        },
        "required": ["id", "outcome"],
    },
}


def text_result(text, is_error=False):
    r = {"content": [{"type": "text", "text": text}]}
    if is_error:
        r["isError"] = True
    return r


def call_tool(name, args):
    if name == "ask_local_model":
        try:
            r = core.delegate(
                args["task"], context=args.get("context"), files=args.get("files"),
                category=args.get("category", "other"), caller="antigravity",
                max_tokens=args.get("max_tokens", 512), think=args.get("think", False),
                out_path=args.get("out_path"),
            )
        except core.ServerDown as e:
            return text_result(f"{e}. Start it: ~/Antigravity/local-llm-bridge/start-server.sh — or route to flash_lite.", True)
        except (OSError, ValueError) as e:
            return text_result(f"local model error: {e}", True)
        head = f"[id={r['id']} {r['latency_s']}s]"
        if args.get("out_path"):
            return text_result(f"{head} wrote {r['out_chars']} chars to {args['out_path']}")
        return text_result(f"{head}\n{r['text']}")
    if name == "record_outcome":
        core.append_ledger({"kind": "outcome", "id": args["id"], "ts": int(time.time()),
                            "outcome": args["outcome"], "note": (args.get("note") or "")[:300]})
        return text_result("recorded")
    raise ValueError(f"unknown tool: {name}")


def handle(req):
    method = req.get("method")
    params = req.get("params") or {}
    if method == "initialize":
        return {
            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "local-llm", "version": "1.1.0"},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [ASK, OUTCOME]}
    if method == "tools/call":
        return call_tool(params.get("name"), params.get("arguments") or {})
    raise LookupError(method)


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "id" not in req:  # notification
            continue
        resp = {"jsonrpc": "2.0", "id": req["id"]}
        try:
            resp["result"] = handle(req)
        except LookupError as e:
            resp["error"] = {"code": -32601, "message": f"method not found: {e}"}
        except Exception as e:
            resp["error"] = {"code": -32603, "message": str(e)}
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
