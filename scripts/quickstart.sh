#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$REPO_ROOT/.env"
ENV_EXAMPLE="$REPO_ROOT/.env.example"

MODE="docker"
CHECK_ONLY=0
INIT_ENV_ONLY=0
USE_GPU=0
NO_PULL=0
MODEL_OVERRIDE=""

usage() {
  cat <<'EOF'
CrowdLens local-first quickstart

Usage:
  ./scripts/quickstart.sh [options]

Options:
  --check           Read-only preflight check (does not modify .env or start services)
  --init-env-only   Create/populate .env safely and exit without starting services
  --manual          Use local Python/Node + host Ollama/Neo4j instead of Docker Compose
  --gpu             Include docker-compose.gpu.yml for NVIDIA GPU acceleration (Docker mode)
  --model <name>    Set or pull a specific Ollama chat model (e.g. qwen2.5:14b)
  --no-pull         Skip pulling missing Ollama models in Docker mode
  -h, --help        Show this help message
EOF
}

validate_model_name() {
  local value="$1"
  if [[ ! "$value" =~ ^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$ ]]; then
    echo "[FAIL] Invalid model name: '$value' (expected letters, digits, ., _, :, /, -)" >&2
    return 1
  fi
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --check)
      CHECK_ONLY=1
      shift
      ;;
    --init-env-only)
      INIT_ENV_ONLY=1
      shift
      ;;
    --manual)
      MODE="manual"
      shift
      ;;
    --gpu)
      USE_GPU=1
      shift
      ;;
    --no-pull)
      NO_PULL=1
      shift
      ;;
    --model)
      if [[ $# -lt 2 ]]; then
        echo "[FAIL] --model requires a model name (e.g. --model qwen2.5:14b)" >&2
        exit 1
      fi
      MODEL_OVERRIDE="$2"
      validate_model_name "$MODEL_OVERRIDE"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "[FAIL] Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

detect_ram_gib() {
  if [[ -r /proc/meminfo ]]; then
    awk '/^MemTotal:/ { printf "%d\n", int($2 / 1024 / 1024) }' /proc/meminfo
  elif command -v sysctl >/dev/null 2>&1; then
    sysctl -n hw.memsize 2>/dev/null | awk '{ printf "%d\n", int($1 / 1024 / 1024 / 1024) }'
  else
    echo ""
  fi
}

recommend_model_for_ram() {
  local ram_gib="$1"
  if [[ -z "$ram_gib" ]]; then
    echo "qwen2.5:14b"
  elif (( ram_gib < 12 )); then
    echo "qwen2.5:7b"
  elif (( ram_gib < 24 )); then
    echo "qwen2.5:14b"
  else
    echo "qwen2.5:32b"
  fi
}

read_env_value() {
  local file="$1"
  local key="$2"
  [[ -f "$file" ]] || return 0
  awk -F= -v k="$key" '
    /^[[:space:]]*#/ { next }
    {
      line = $0
      sub(/^[[:space:]]+/, "", line)
      if (index(line, k "=") == 1) {
        val = substr(line, length(k) + 2)
        gsub(/\r$/, "", val)
        sub(/^[[:space:]]+/, "", val)
        sub(/[[:space:]]+$/, "", val)
        if ((substr(val, 1, 1) == "\"" && substr(val, length(val), 1) == "\"") ||
            (substr(val, 1, 1) == "\047" && substr(val, length(val), 1) == "\047")) {
          if (length(val) >= 2) {
            val = substr(val, 2, length(val) - 2)
          }
        }
        print val
      }
    }
  ' "$file" | tail -n 1
}

probe_local_ollama() {
  local base_url="${1:-http://127.0.0.1:11434}"
  local chat_model="${2:-}"
  local embed_model="${3:-}"
  if ! command -v python3 >/dev/null 2>&1; then
    echo "[INFO] python3 unavailable; skipping host Ollama /api/tags probe"
    return 0
  fi
  python3 - "$base_url" "$chat_model" "$embed_model" <<'PY'
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

raw_base = (sys.argv[1] or "http://127.0.0.1:11434").strip().rstrip("/")
chat_model = (sys.argv[2] or "").strip()
embed_model = (sys.argv[3] or "").strip()

parsed = urllib.parse.urlsplit(raw_base)
host = (parsed.hostname or "").lower()
if host not in {"127.0.0.1", "localhost", "::1"}:
    print(f"[INFO] Configured LLM endpoint ({raw_base}) is non-loopback; skipping host Ollama probe")
    sys.exit(0)

tags_url = raw_base.removesuffix("/v1") + "/api/tags"
try:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(tags_url, timeout=2) as resp:
        data = json.loads(resp.read(262144).decode("utf-8"))
except (urllib.error.URLError, TimeoutError, OSError, ValueError):
    print(f"[INFO] No host Ollama detected at {tags_url} (expected if running Ollama via Docker)")
    sys.exit(0)

models = [row.get("name") or row.get("model") for row in data.get("models", []) if isinstance(row, dict)]
models = sorted({m for m in models if isinstance(m, str) and m})
print(f"[OK] Host Ollama reachable at {tags_url} ({len(models)} model(s) installed)")
if models:
    preview = ", ".join(models[:6])
    suffix = f" (+{len(models) - 6} more)" if len(models) > 6 else ""
    print(f"     Installed: {preview}{suffix}")

def has_model(wanted):
    if not wanted:
        return True
    candidates = {wanted, f"{wanted}:latest"} if ":" not in wanted else {wanted}
    return bool(candidates & set(models))

if chat_model:
    if has_model(chat_model):
        print(f"[OK] Configured chat model '{chat_model}' is installed on host Ollama")
    else:
        print(f"[WARN] Chat model '{chat_model}' is not installed on host Ollama -> run: ollama pull {chat_model}")
if embed_model:
    if has_model(embed_model):
        print(f"[OK] Configured embedding model '{embed_model}' is installed on host Ollama")
    else:
        print(f"[WARN] Embedding model '{embed_model}' is not installed on host Ollama -> run: ollama pull {embed_model}")
PY
}

init_env_safely() {
  if [[ ! -f "$ENV_EXAMPLE" ]]; then
    echo "[FAIL] Missing $ENV_EXAMPLE" >&2
    exit 1
  fi

  local ram_gib recommended_model chosen_model
  ram_gib="$(detect_ram_gib)"
  recommended_model="$(recommend_model_for_ram "$ram_gib")"
  chosen_model="${MODEL_OVERRIDE:-$recommended_model}"

  if [[ ! -f "$ENV_FILE" ]]; then
    if ! command -v python3 >/dev/null 2>&1; then
      echo "[FAIL] python3 is required to safely generate .env from .env.example" >&2
      exit 1
    fi
    (
      umask 077
      python3 - "$ENV_EXAMPLE" "$ENV_FILE" "$MODE" "$chosen_model" <<'PY'
from pathlib import Path
import secrets
import sys

src = Path(sys.argv[1])
dst = Path(sys.argv[2])
mode = sys.argv[3]
chosen_model = sys.argv[4]

password = secrets.token_hex(24)
updates = {"NEO4J_PASSWORD": password}
if chosen_model:
    updates["LLM_MODEL_NAME"] = chosen_model
if mode == "docker":
    updates.update({
        "LLM_BASE_URL": "http://ollama:11434/v1",
        "OPENAI_API_BASE_URL": "http://ollama:11434/v1",
        "EMBEDDING_BASE_URL": "http://ollama:11434",
        "NEO4J_URI": "bolt://neo4j:7687",
    })

lines = src.read_text(encoding="utf-8").splitlines(keepends=True)
out = []
seen = set()
for line in lines:
    stripped = line.lstrip()
    if stripped and not stripped.startswith("#") and "=" in stripped:
        key = stripped.split("=", 1)[0].strip()
        if key in updates:
            ending = "\r\n" if line.endswith("\r\n") else "\n"
            out.append(f"{key}={updates[key]}{ending}")
            seen.add(key)
            continue
    out.append(line)

for key, val in updates.items():
    if key not in seen:
        out.append(f"{key}={val}\n")

dst.write_text("".join(out), encoding="utf-8")
PY
    )
    chmod 600 "$ENV_FILE"
    echo "[OK] Created .env from .env.example (chmod 600, generated random NEO4J_PASSWORD, LLM_MODEL_NAME=$chosen_model)"
  else
    local existing_pass
    existing_pass="$(read_env_value "$ENV_FILE" "NEO4J_PASSWORD")"
    if [[ -z "$existing_pass" ]]; then
      if ! command -v python3 >/dev/null 2>&1; then
        echo "[FAIL] NEO4J_PASSWORD is empty in .env and python3 is unavailable to populate it" >&2
        exit 1
      fi
      python3 - "$ENV_FILE" <<'PY'
from pathlib import Path
import secrets
import sys

dst = Path(sys.argv[1])
password = secrets.token_hex(24)
lines = dst.read_text(encoding="utf-8").splitlines(keepends=True)
out = []
replaced = False
for line in lines:
    stripped = line.lstrip()
    if stripped and not stripped.startswith("#") and stripped.startswith("NEO4J_PASSWORD="):
        ending = "\r\n" if line.endswith("\r\n") else "\n"
        out.append(f"NEO4J_PASSWORD={password}{ending}")
        replaced = True
    else:
        out.append(line)
if not replaced:
    out.append(f"\nNEO4J_PASSWORD={password}\n")
dst.write_text("".join(out), encoding="utf-8")
PY
      chmod 600 "$ENV_FILE"
      echo "[OK] Populated empty NEO4J_PASSWORD in existing .env (other settings untouched)"
    else
      echo "[OK] Preserving existing .env"
    fi
    if [[ -n "$MODEL_OVERRIDE" ]]; then
      local existing_model
      existing_model="$(read_env_value "$ENV_FILE" "LLM_MODEL_NAME")"
      if [[ -n "$existing_model" && "$existing_model" != "$MODEL_OVERRIDE" ]]; then
        echo "[INFO] .env keeps LLM_MODEL_NAME=$existing_model (update .env to switch the default model to $MODEL_OVERRIDE)"
      fi
    fi
  fi
}

run_preflight() {
  local missing=0
  local ram_gib recommended_model
  ram_gib="$(detect_ram_gib)"
  recommended_model="$(recommend_model_for_ram "$ram_gib")"

  echo "CrowdLens preflight check (mode: $MODE)"
  if [[ -n "$ram_gib" ]]; then
    echo "[INFO] Detected system memory: ${ram_gib} GiB (recommended local chat model: $recommended_model)"
  else
    echo "[INFO] System memory unknown (recommended local chat model: $recommended_model)"
  fi

  if [[ "$MODE" == "docker" ]]; then
    if command -v docker >/dev/null 2>&1; then
      echo "[OK] docker: $(docker --version 2>/dev/null || echo available)"
      if docker compose version >/dev/null 2>&1; then
        echo "[OK] docker compose: $(docker compose version 2>/dev/null)"
      else
        echo "[FAIL] docker compose plugin is missing"
        missing=1
      fi
    else
      echo "[FAIL] docker is not installed (install Docker or use --manual)"
      missing=1
    fi
  else
    for bin in python3 uv node pnpm; do
      if command -v "$bin" >/dev/null 2>&1; then
        echo "[OK] $bin: $(command -v "$bin")"
      else
        echo "[FAIL] $bin is not installed (required for --manual mode)"
        missing=1
      fi
    done
  fi

  local active_env="$ENV_EXAMPLE"
  if [[ -f "$ENV_FILE" ]]; then
    active_env="$ENV_FILE"
    local pw
    pw="$(read_env_value "$ENV_FILE" "NEO4J_PASSWORD")"
    if [[ -n "$pw" ]]; then
      echo "[OK] .env exists with NEO4J_PASSWORD set"
    else
      echo "[WARN] .env exists but NEO4J_PASSWORD is empty (run ./scripts/quickstart.sh --init-env-only)"
    fi
  else
    echo "[WARN] .env does not exist yet (run ./scripts/quickstart.sh --init-env-only to bootstrap safely)"
  fi

  local provider llm_base llm_model embed_model
  provider="$(read_env_value "$active_env" "LLM_DEFAULT_PROVIDER")"
  llm_base="$(read_env_value "$active_env" "LLM_BASE_URL")"
  llm_model="${MODEL_OVERRIDE:-$(read_env_value "$active_env" "LLM_MODEL_NAME")}"
  embed_model="$(read_env_value "$active_env" "EMBEDDING_MODEL")"

  echo "[INFO] Configured provider=${provider:-ollama}, chat_model=${llm_model:-qwen2.5:32b}, embedding_model=${embed_model:-nomic-embed-text}"
  if [[ "$MODE" == "docker" && -f "$ENV_FILE" && ( "$llm_base" == *"localhost"* || "$llm_base" == *"127.0.0.1"* ) ]]; then
    echo "[WARN] .env sets LLM_BASE_URL=$llm_base; inside Docker Compose, use http://ollama:11434/v1 for the Ollama container"
  fi
  if [[ "${provider:-ollama}" == "ollama" ]]; then
    probe_local_ollama "${llm_base:-http://127.0.0.1:11434}" "$llm_model" "$embed_model"
  fi

  return "$missing"
}

if [[ "$CHECK_ONLY" -eq 1 ]]; then
  run_preflight
  exit $?
fi

if [[ "$INIT_ENV_ONLY" -eq 1 ]]; then
  init_env_safely
  exit 0
fi

run_preflight
init_env_safely

cd "$REPO_ROOT"

if [[ "$MODE" == "docker" ]]; then
  COMPOSE_ARGS=(-f docker-compose.yml)
  if [[ "$USE_GPU" -eq 1 ]]; then
    COMPOSE_ARGS+=(-f docker-compose.gpu.yml)
  fi

  BUILD_REV="$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || echo local)"
  echo "[INFO] Starting CrowdLens Docker Compose stack (revision: ${BUILD_REV:0:12})..."
  CROWDLENS_BUILD_REVISION="$BUILD_REV" docker compose "${COMPOSE_ARGS[@]}" up -d --build

  provider="$(read_env_value "$ENV_FILE" "LLM_DEFAULT_PROVIDER")"
  embed_provider="$(read_env_value "$ENV_FILE" "EMBEDDING_PROVIDER")"
  chat_model="${MODEL_OVERRIDE:-$(read_env_value "$ENV_FILE" "LLM_MODEL_NAME")}"
  embed_model="$(read_env_value "$ENV_FILE" "EMBEDDING_MODEL")"

  if [[ "$NO_PULL" -eq 0 ]]; then
    installed_list="$(docker compose "${COMPOSE_ARGS[@]}" exec -T ollama ollama list 2>/dev/null | awk 'NR>1 {print $1}' || true)"
    pull_if_missing() {
      local target="$1"
      [[ -n "$target" ]] || return 0
      validate_model_name "$target"
      if printf '%s\n' "$installed_list" | grep -Fxq "$target" || printf '%s\n' "$installed_list" | grep -Fxq "${target}:latest"; then
        echo "[OK] Ollama model '$target' is already available"
      else
        echo "[INFO] Pulling Ollama model '$target'..."
        docker compose "${COMPOSE_ARGS[@]}" exec -T ollama ollama pull "$target"
      fi
    }
    if [[ "${provider:-ollama}" == "ollama" ]]; then
      pull_if_missing "${chat_model:-qwen2.5:14b}"
    fi
    if [[ "${embed_provider:-ollama}" == "ollama" ]]; then
      pull_if_missing "${embed_model:-nomic-embed-text}"
    fi
  fi

  echo "[INFO] Waiting for CrowdLens backend health check at http://127.0.0.1:5001/health..."
  for _ in $(seq 1 30); do
    if python3 -c "import urllib.request; opener = urllib.request.build_opener(urllib.request.ProxyHandler({})); opener.open('http://127.0.0.1:5001/health', timeout=2)" >/dev/null 2>&1; then
      echo "[OK] CrowdLens is ready at http://localhost:3000"
      exit 0
    fi
    sleep 2
  done
  echo "[WARN] Services started, but http://127.0.0.1:5001/health did not respond within 60s. Check: docker compose logs -f crowdlens"
  exit 0
fi

# Manual local development mode
if [[ ! -d "$REPO_ROOT/backend/.venv" ]]; then
  echo "[INFO] Installing backend Python dependencies with uv..."
  (cd "$REPO_ROOT/backend" && UV_PYTHON=3.11 uv sync --frozen --dev)
fi
if [[ ! -d "$REPO_ROOT/node_modules" || ! -d "$REPO_ROOT/frontend/node_modules" ]]; then
  echo "[INFO] Installing frontend dependencies..."
  pnpm run setup
fi

echo "[INFO] Launching CrowdLens in local development mode (http://localhost:3000)..."
exec env UV_PYTHON=3.11 pnpm dev
