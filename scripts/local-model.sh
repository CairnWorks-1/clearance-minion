#!/usr/bin/env bash
# Start a free local model for Clearance: llama.cpp's llama-server (CPU build)
# serving Qwen3.5-2B (Q4_K_M, ~1.3 GB) on an OpenAI-compatible endpoint.
#
#   scripts/local-model.sh          # download once, then serve on 127.0.0.1:8085
#   CLEARANCE_THREADS=4 scripts/local-model.sh
#
# Clearance talks to this server through its built-in compatibility shim
# (src/clearance/shim.py), so the model's stock chat template is used as is.
#
# No account, key or GPU needed. Files go to ${CLEARANCE_CACHE:-~/.cache/clearance}.
# Already running Ollama instead? Skip this script and use
#   clearance check --base-url http://127.0.0.1:11434/v1 --model qwen3.5:2b
set -euo pipefail

LLAMA_BUILD="${LLAMA_BUILD:-b13171}"
MODEL_REPO="${MODEL_REPO:-unsloth/Qwen3.5-2B-GGUF}"
MODEL_FILE="${MODEL_FILE:-Qwen3.5-2B-Q4_K_M.gguf}"
MODEL_ALIAS="${MODEL_ALIAS:-qwen3.5-2b}"
PORT="${CLEARANCE_PORT:-8085}"
CACHE="${CLEARANCE_CACHE:-$HOME/.cache/clearance}"
THREADS="${CLEARANCE_THREADS:-$(( $(nproc) / 2 > 0 ? $(nproc) / 2 : 1 ))}"

mkdir -p "$CACHE/llamacpp" "$CACHE/models"

case "$(uname -s)-$(uname -m)" in
  Linux-x86_64) ASSET="llama-${LLAMA_BUILD}-bin-ubuntu-x64.tar.gz" ;;
  Linux-aarch64) ASSET="llama-${LLAMA_BUILD}-bin-ubuntu-arm64.tar.gz" ;;
  *) echo "This helper covers Linux only. On macOS/Windows install llama.cpp or Ollama yourself." >&2; exit 1 ;;
esac

SERVER="$CACHE/llamacpp/llama-${LLAMA_BUILD}/llama-server"
if [ ! -x "$SERVER" ]; then
  echo "downloading llama.cpp ${LLAMA_BUILD} ..."
  curl -fL --retry 5 -C - -o "$CACHE/llamacpp/$ASSET" \
    "https://github.com/ggml-org/llama.cpp/releases/download/${LLAMA_BUILD}/${ASSET}"
  tar -xzf "$CACHE/llamacpp/$ASSET" -C "$CACHE/llamacpp"
fi

MODEL="$CACHE/models/$MODEL_FILE"
if [ ! -s "$MODEL" ] || [ -f "$MODEL.part" ]; then
  echo "downloading $MODEL_REPO/$MODEL_FILE ..."
  touch "$MODEL.part"
  curl -fL --retry 20 -C - -o "$MODEL" "https://huggingface.co/${MODEL_REPO}/resolve/main/${MODEL_FILE}"
  rm -f "$MODEL.part"
fi

echo "serving $MODEL_ALIAS on http://127.0.0.1:${PORT}/v1 with $THREADS threads (Ctrl-C to stop)"
exec "$SERVER" \
  --model "$MODEL" \
  --alias "$MODEL_ALIAS" \
  --host 127.0.0.1 --port "$PORT" \
  --ctx-size 16384 --parallel 1 --n-predict 1024 \
  --threads "$THREADS" \
  --jinja \
  --reasoning off
