#!/usr/bin/env bash
# Use the existing loopback Ollama socket without publishing a TCP host port.
set -euo pipefail
cd "$(dirname "$0")/.."
socket_dir="${OLLAMA_SOCKET_DIR:-$HOME/.local/state/nexus-review-1219/bridge}"
test -S "$socket_dir/ollama.sock" || { echo "Missing $socket_dir/ollama.sock" >&2; exit 1; }
name=nexus-kind-inference
if ! docker container inspect "$name" >/dev/null 2>&1; then
  docker run -d --network kind --name "$name" --read-only --cap-drop ALL \
    -e MODEL="${OLLAMA_MODEL:-qwen3:4b-instruct-2507-q4_K_M}" \
    -v "$socket_dir:/model:ro" -v "$PWD/scripts/kind_model_bridge.py:/app/kind_model_bridge.py:ro" \
    nexus-gateway:dev python -m uvicorn kind_model_bridge:app --host 0.0.0.0 --port 8080 >/dev/null
else
  docker start "$name" >/dev/null
fi
ip=$(docker inspect "$name" --format '{{.NetworkSettings.Networks.kind.IPAddress}}')
test -n "$ip"
echo "http://$ip:8080"
