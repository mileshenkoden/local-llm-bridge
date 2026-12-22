#!/usr/bin/env python3
"""CLI for Claude Code: delegate a simple task to the local model.

  ask_local.py -c summarize -f /abs/log.txt "Summarize errors in 5 bullets" [--out /abs/out.md] [--max 300]
Prints a one-line receipt `[id=xxxx 12.3s]` then the answer (or only the receipt with --out).
Exit codes: 0 ok, 2 server down (fall back to a haiku subagent or do it yourself), 1 other error.
Close every call with: ledger.py outcome <id> accepted|edited|rejected ["note"]
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import local_llm as core  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("task")
    ap.add_argument("-c", "--category", required=True, choices=core.CATEGORIES)
    ap.add_argument("-f", "--file", action="append", default=[], help="file the model should read (repeatable)")
    ap.add_argument("--context", help="short extra text; prefer -f")
    ap.add_argument("--out", help="write answer here; print only the receipt")
    ap.add_argument("--max", type=int, default=512, help="max answer tokens (default 512)")
    ap.add_argument("--think", action="store_true", help="enable reasoning (much slower)")
    ap.add_argument("--caller", default="claude-code")
    a = ap.parse_args()
    if not core.health():
        print(f"LOCAL_MODEL_DOWN: no server at {core.BASE_URL}. Fall back; start with start-server.sh if the user wants.", file=sys.stderr)
        return 2
    try:
        r = core.delegate(a.task, context=a.context, files=a.file, category=a.category, caller=a.caller,
                          max_tokens=a.max, think=a.think, out_path=a.out)
    except core.ServerDown as e:
        print(f"LOCAL_MODEL_DOWN: {e}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"[id={r['id']} {r['latency_s']}s in={r['in_chars']}c out={r['out_chars']}c]")
    if a.out:
        print(f"wrote {a.out}")
    else:
        print(r["text"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
