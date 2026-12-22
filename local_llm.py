"""Core for the local-model subagent: model call, file loading, and the shared delegation ledger.

Stdlib only. Used by server.py (MCP), ask_local.py (CLI, Claude Code) and ledger.py (audit).
Env: LOCAL_LLM_URL (default http://127.0.0.1:8080), LOCAL_LLM_MODEL (default qwen3.5-4b),
     AGENT_LEDGER (default ~/.local/state/agent-ledger/ledger.jsonl).
"""
import json
import os
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

BASE_URL = os.environ.get("LOCAL_LLM_URL", "http://127.0.0.1:8080").rstrip("/")
MODEL = os.environ.get("LOCAL_LLM_MODEL", "qwen3.5-4b")
LEDGER = Path(os.environ.get("AGENT_LEDGER", "~/.local/state/agent-ledger/ledger.jsonl")).expanduser()
TIMEOUT_S = 300
MAX_INPUT_CHARS = 16000  # ~8K-token context; prefill is ~70 tok/s on M1, so keep inputs small
TRUNC_NOTE = "\n[... truncated by bridge ...]\n"

CATEGORIES = [
    "summarize", "extract", "classify", "translate", "docstring", "rename", "boilerplate",
    "regex", "format-check", "commit-msg", "test-data", "other",
]

SYSTEM_PROMPT = (
    "You are a fast local helper subagent. Do exactly the task given, nothing more. "
    "Answer concisely, no preamble, no closing remarks. If code is requested, return only the code. "
    "If the input is insufficient, reply exactly: INSUFFICIENT: <what is missing>. "
    "Answer in the language of the task unless told otherwise."
)


class ServerDown(Exception):
    pass


def health():
    try:
        with urllib.request.urlopen(f"{BASE_URL}/health", timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


def load_files(paths):
    """Read files for the model so the caller never re-emits their content as tokens."""
    parts, total = [], 0
    for p in paths or []:
        fp = Path(p).expanduser()
        text = fp.read_text(errors="replace")
        parts.append(f"### FILE: {fp.name}\n{text}")
        total += len(text)
    return "\n\n".join(parts), total


def build_prompt(task, context=None, files=None):
    file_text, _ = load_files(files)
    body = "\n\n".join(x for x in (context, file_text) if x)
    if len(body) > MAX_INPUT_CHARS:
        half = MAX_INPUT_CHARS // 2
        body = body[:half] + TRUNC_NOTE + body[-half:]
    return task if not body else f"{task}\n\n---\n{body}", len(body)


def call_model(prompt, max_tokens=512, think=False):
    req_body = {
        "model": MODEL,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": prompt}],
        "max_tokens": int(max_tokens),
        "temperature": 0.6 if think else 0.7,
        "top_p": 0.95 if think else 0.8,
        "chat_template_kwargs": {"enable_thinking": bool(think)},
    }
    req = urllib.request.Request(
        f"{BASE_URL}/v1/chat/completions",
        data=json.dumps(req_body).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            data = json.load(r)
    except (urllib.error.URLError, ConnectionError) as e:
        raise ServerDown(f"local model server not reachable at {BASE_URL} ({e})") from e
    text = (data["choices"][0]["message"].get("content") or "").strip()
    timings = data.get("timings") or {}
    return text, timings


def append_ledger(entry):
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER.open("a") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def new_id():
    return uuid.uuid4().hex[:8]


def delegate(task, *, context=None, files=None, category="other", caller="unknown",
             max_tokens=512, think=False, out_path=None):
    """Run one local delegation and log it. Returns dict with id, text, stats."""
    if category not in CATEGORIES:
        category = "other"
    prompt, in_chars = build_prompt(task, context, files)
    t0 = time.time()
    text, timings = call_model(prompt, max_tokens, think)
    latency = round(time.time() - t0, 1)
    did = new_id()
    if out_path:
        op = Path(out_path).expanduser()
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(text + ("\n" if not text.endswith("\n") else ""))
    append_ledger({
        "kind": "delegation", "id": did, "ts": int(time.time()), "model": MODEL, "caller": caller,
        "category": category, "task": task[:200], "in_chars": in_chars, "out_chars": len(text),
        "latency_s": latency, "gen_tps": round(timings.get("predicted_per_second") or 0, 1),
        "insufficient": text.startswith("INSUFFICIENT"), "out_path": str(out_path) if out_path else None,
    })
    return {"id": did, "text": text, "latency_s": latency, "out_chars": len(text), "in_chars": in_chars}
