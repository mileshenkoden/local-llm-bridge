#!/bin/sh
# Starts the local model server (Qwen3.5 4B, Q4_K_M) on 127.0.0.1:8080.
# The model is cached by llama.cpp in ~/Library/Caches/llama.cpp after the first run.
exec llama-server -hf unsloth/Qwen3.5-4B-GGUF:Q4_K_M --no-mmproj \
  -c 8192 -np 1 -ngl 99 --host 127.0.0.1 --port 8080 --alias qwen3.5-4b --jinja \
  --cors-origins http://127.0.0.1:8080 --no-cors-credentials
