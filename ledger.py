#!/usr/bin/env python3
"""Delegation ledger + audit for every model the orchestrator hands work to.

  ledger.py outcome <id> accepted|edited|rejected ["note"]        close a local-model delegation
  ledger.py record -m haiku -c search -o accepted ["note"]        log a Claude/Gemini subagent result
  ledger.py audit [--check]                                       stats + routing proposals (--check: is an audit due?)

Ledger: ~/.local/state/agent-ledger/ledger.jsonl (env AGENT_LEDGER). Audit reports go next to it.
"""
import argparse
import json
import os
import statistics
import sys
import time
from collections import defaultdict
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import local_llm as core  # noqa: E402

OUTCOMES = ["accepted", "edited", "rejected"]
SCORE = {"accepted": 1.0, "edited": 0.5, "rejected": 0.0}
EXTRA_CATEGORIES = ["search", "explore", "edit-mechanical", "code", "debug", "review", "research", "architecture"]
ALL_CATEGORIES = core.CATEGORIES + EXTRA_CATEGORIES
# cheapest -> most capable, per tool; used only to word the proposals
LADDERS = [
    ["qwen3.5-4b", "haiku", "sonnet", "opus"],
    ["qwen3.5-4b", "flash_lite", "flash", "claude-sonnet-5-5-low", "claude-sonnet-5-5-medium",
     "claude-opus-5-5-medium", "claude-opus-5-5-high"],
]
MIN_N, DEMOTE_BELOW, PROMOTE_AT, PROMOTE_MIN_N = 5, 0.6, 0.9, 8
SLOW_P90_S = 90
DUE_NEW_OUTCOMES, DUE_DAYS = 25, 14
MARKER = core.LEDGER.parent / "last_audit.json"


def neighbours(model):
    for lad in LADDERS:
        if model in lad:
            i = lad.index(model)
            return (lad[i - 1] if i > 0 else None), (lad[i + 1] if i + 1 < len(lad) else None)
    return None, None


def read_ledger():
    if not core.LEDGER.exists():
        return []
    rows = []
    for line in core.LEDGER.read_text().splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return rows


def cmd_outcome(a):
    known = {r["id"] for r in read_ledger() if r.get("kind") == "delegation"}
    if a.id not in known:
        print(f"unknown delegation id {a.id}", file=sys.stderr)
        return 1
    core.append_ledger({"kind": "outcome", "id": a.id, "ts": int(time.time()), "outcome": a.outcome,
                        "note": (a.note or "")[:300]})
    print("recorded")
    return 0


def cmd_record(a):
    core.append_ledger({"kind": "record", "id": core.new_id(), "ts": int(time.time()), "model": a.model,
                        "caller": a.caller, "category": a.category, "outcome": a.outcome,
                        "note": (a.note or "")[:300]})
    print("recorded")
    return 0


def collect():
    rows = read_ledger()
    outcomes = {r["id"]: r for r in rows if r.get("kind") == "outcome"}
    cells = defaultdict(lambda: {"res": [], "lat": [], "pending": 0, "insufficient": 0,
                                 "saved_tok": 0, "notes": []})
    for r in rows:
        if r.get("kind") == "delegation":
            c = cells[(r["model"], r["category"])]
            c["lat"].append(r.get("latency_s") or 0)
            c["insufficient"] += bool(r.get("insufficient"))
            o = outcomes.get(r["id"])
            if not o:
                c["pending"] += 1
                continue
            c["res"].append(o["outcome"])
            if o.get("note"):
                c["notes"].append(o["note"])
            if o["outcome"] != "rejected":  # rough: Claude did not write the answer nor read the input
                c["saved_tok"] += (r.get("out_chars", 0) + r.get("in_chars", 0)) // 4
        elif r.get("kind") == "record":
            c = cells[(r["model"], r["category"])]
            c["res"].append(r["outcome"])
            if r.get("note"):
                c["notes"].append(r["note"])
    return rows, cells


def proposals(model, cat, c):
    n = len(c["res"])
    out = []
    if n >= MIN_N:
        s = sum(SCORE[x] for x in c["res"]) / n
        cheaper, stronger = neighbours(model)
        if s < DEMOTE_BELOW:
            out.append(f"DEMOTE `{cat}` from {model} → {stronger or 'a stronger tier'} (score {s:.2f}, n={n})")
        elif s >= PROMOTE_AT and n >= PROMOTE_MIN_N and cheaper:
            out.append(f"TRY `{cat}` on {cheaper} (probation) — {model} scores {s:.2f}, n={n}")
    if c["lat"] and len(c["lat"]) >= MIN_N:
        p90 = sorted(c["lat"])[int(0.9 * (len(c["lat"]) - 1))]
        if p90 > SLOW_P90_S:
            out.append(f"SLOW `{cat}` on {model}: p90 {p90:.0f}s — cut input size / max tokens or move up")
    total = len(c["res"]) + c["pending"]
    if total >= MIN_N and c["pending"] / total > 0.3:
        out.append(f"UNCLOSED `{cat}` on {model}: {c['pending']}/{total} without outcome — data unreliable")
    return out


def cmd_audit(a):
    rows, cells = collect()
    n_outcomes = sum(1 for r in rows if r.get("kind") in ("outcome", "record"))
    marker = json.loads(MARKER.read_text()) if MARKER.exists() else {"ts": 0, "outcomes": 0}
    new = n_outcomes - marker["outcomes"]
    days = (time.time() - marker["ts"]) / 86400
    if a.check:
        due = new >= DUE_NEW_OUTCOMES or (days >= DUE_DAYS and new >= MIN_N)
        since = f"{days:.0f} days" if marker["ts"] else "never audited"
        print(f"{'AUDIT DUE' if due else 'OK'}: {new} new outcomes since last audit ({since})")
        return 0
    lines = [f"# Delegation audit {date.today()}", "",
             f"Ledger: {core.LEDGER} — {n_outcomes} outcomes ({new} new since last audit).", "",
             "| Model | Category | n | accepted/edited/rejected | score | pending | median s | est. Claude tokens saved |",
             "|---|---|---|---|---|---|---|---|"]
    props = []
    for (model, cat), c in sorted(cells.items()):
        n = len(c["res"])
        s = f"{sum(SCORE[x] for x in c['res']) / n:.2f}" if n else "—"
        aer = "/".join(str(c["res"].count(x)) for x in OUTCOMES)
        med = f"{statistics.median(c['lat']):.0f}" if c["lat"] else "—"
        saved = str(c["saved_tok"]) if c["lat"] else "—"
        lines.append(f"| {model} | {cat} | {n} | {aer} | {s} | {c['pending']} | {med} | {saved} |")
        props += proposals(model, cat, c)
    lines += ["", "## Proposed routing changes (auditor decides)", ""]
    lines += [f"- {p}" for p in props] or ["- none: not enough data or all cells healthy"]
    lines += ["", "## Notes on edited/rejected results", ""]
    for (model, cat), c in sorted(cells.items()):
        for note in c["notes"][-5:]:
            lines.append(f"- {model}/{cat}: {note}")
    report = core.LEDGER.parent / f"audit-{date.today()}.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text("\n".join(lines) + "\n")
    MARKER.write_text(json.dumps({"ts": int(time.time()), "outcomes": n_outcomes}))
    print(f"report: {report}")
    print("\n".join(f"- {p}" for p in props) if props else "no routing changes proposed")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("outcome")
    p.add_argument("id")
    p.add_argument("outcome", choices=OUTCOMES)
    p.add_argument("note", nargs="?")
    p.set_defaults(fn=cmd_outcome)
    p = sub.add_parser("record")
    p.add_argument("-m", "--model", required=True)
    p.add_argument("-c", "--category", required=True, choices=ALL_CATEGORIES)
    p.add_argument("-o", "--outcome", required=True, choices=OUTCOMES)
    p.add_argument("--caller", default="claude-code")
    p.add_argument("note", nargs="?")
    p.set_defaults(fn=cmd_record)
    p = sub.add_parser("audit")
    p.add_argument("--check", action="store_true")
    p.set_defaults(fn=cmd_audit)
    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
