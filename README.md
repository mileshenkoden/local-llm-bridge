# local-llm-bridge

🇺🇦 Локальна Qwen 4B (llama.cpp) як дешевий субагент для Claude Code / MCP, з журналом результатів і аудитом, що підлаштовує маршрутизацію задач.

Use a small local Qwen model (via `llama.cpp`) as a free, private, offline subagent for simple tasks (summaries, extraction, docstrings, commit messages…). Every delegation is written to an **outcome ledger**; an **audit** then proposes which task categories to promote, demote or keep on the local model. Pure Python standard library — no dependencies.

## Why

Frontier models are wasted on "summarize this log" or "write a commit message". Offloading those to a local model saves tokens and money, but only if it is actually good enough. The ledger measures that: you mark each answer `accepted`, `edited` or `rejected`, and the audit turns the data into routing decisions.

## Architecture

```mermaid
flowchart LR
    CC[Claude Code] -->|MCP stdio| MCP[server.py<br/>ask_local_model / record_outcome]
    CC -->|shell| CLI[ask_local.py]
    MCP --> CORE[local_llm.py]
    CLI --> CORE
    CORE -->|HTTP 127.0.0.1:8080| LLAMA[llama-server<br/>Qwen GGUF]
    CORE -->|append| LED[(ledger.jsonl)]
    CC -->|outcome accepted/edited/rejected| LED
    LED --> AUDIT[ledger.py audit]
    AUDIT -->|DEMOTE / TRY / SLOW / UNCLOSED| ROUTE[routing proposals]
```

| File | Role |
|---|---|
| `start-server.sh` | Starts the model on `127.0.0.1:8080` (web chat at that URL). CORS limited to its own origin. |
| `local_llm.py` | Core: model call, file loading (≤16k chars), ledger writes. |
| `ask_local.py` | CLI: `ask_local.py -c <category> [-f file]... [--out file] [--max N] "task"`. Exit code 2 = server down. |
| `server.py` | MCP stdio server `local-llm` with tools `ask_local_model` and `record_outcome`. |
| `ledger.py` | `outcome`, `record`, `audit [--check]`. |

## Setup

1. Install llama.cpp (provides `llama-server`):
   ```sh
   brew install llama.cpp        # or build from https://github.com/ggml-org/llama.cpp
   ```
2. Start the server. The model is downloaded from Hugging Face on first run (~2.6 GB, [unsloth/Qwen3.5-4B-GGUF](https://huggingface.co/unsloth/Qwen3.5-4B-GGUF), a GGUF build of the official Qwen model):
   ```sh
   ./start-server.sh
   ```
   Any other GGUF works too: edit the `-hf` argument and set `LOCAL_LLM_MODEL`.
3. Register the MCP server in Claude Code:
   ```sh
   claude mcp add local-llm -- python3 /absolute/path/to/local-llm-bridge/server.py
   ```
   or in `.mcp.json`:
   ```json
   {
     "mcpServers": {
       "local-llm": {
         "command": "python3",
         "args": ["/absolute/path/to/local-llm-bridge/server.py"]
       }
     }
   }
   ```

Environment variables: `LOCAL_LLM_URL` (default `http://127.0.0.1:8080`), `LOCAL_LLM_MODEL` (default `qwen3.5-4b`), `AGENT_LEDGER` (default `~/.local/state/agent-ledger/ledger.jsonl`).

## CLI usage

```sh
python3 ask_local.py -c summarize -f build.log "Summarize the errors in 5 bullets" --max 300
# [id=a1b2c3d4 12.3s in=5120c out=640c]
# - ...

python3 ledger.py outcome a1b2c3d4 accepted "good enough"
```

Categories: `summarize extract classify translate docstring rename boilerplate regex format-check commit-msg test-data other`.

Log a result from another model (e.g. a Claude subagent) to compare tiers:

```sh
python3 ledger.py record -m haiku -c extract -o edited "missed one field"
```

## Audit

```sh
python3 ledger.py audit --check   # AUDIT DUE: 12 new outcomes since last audit
python3 ledger.py audit           # writes a markdown report next to the ledger
```

Example report rows and proposals:

```
| Model | Category  | n  | acc/edit/rej | score | pending | median s |
| qwen  | summarize | 14 | 11/2/1       | 0.89  | 0       | 18       |
| qwen  | regex     | 6  | 1/1/4        | 0.25  | 0       | 25       |

TRY `summarize` on a cheaper tier (probation) — score 0.89, n=14
DEMOTE `regex` from qwen → a stronger tier (score 0.25, n=6)
```

## Limitations

- A 4B model is weak: no architecture, multi-file changes, debugging or security review. Use it for small, self-contained tasks.
- Slow on small machines (~5–6 tokens/s generation on an M1 8 GB), 8K context, input files truncated to 16k chars.
- Token-savings figures in the audit are rough estimates (chars / 4).
- Audit quality depends on you closing every call with an outcome (`UNCLOSED` warns when you don't).
- The ledger is local-only and git-ignored; nothing is sent anywhere.

## License

MIT
