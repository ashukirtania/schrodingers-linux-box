#!/usr/bin/env bash
set -euo pipefail

# One-command deployment script for Schrodinger's Linux Box on Fly.io Sprites
SPRITE_NAME="${1:-schrodingers-box}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

export PATH="$HOME/.local/bin:$PATH"

if ! command -v sprite >/dev/null 2>&1; then
  echo "Installing Fly Sprites CLI..."
  curl -fsSL https://sprites.dev/install.sh | sh
fi

echo "==> Creating (or reusing) Sprite: ${SPRITE_NAME}"
if ! sprite list 2>/dev/null | grep -qw "${SPRITE_NAME}"; then
  sprite create "${SPRITE_NAME}" --skip-console
fi

echo "==> Uploading application files to /app on ${SPRITE_NAME}"
tar -czf - -C "${SCRIPT_DIR}" \
  --exclude='runtime_data' \
  --exclude='__pycache__' \
  --exclude='.git' \
  server.py checkpoint.py connectors.py detonator.py static | \
  sprite exec -s "${SPRITE_NAME}" -- bash -lc 'mkdir -p /app && tar -xzf - -C /app && rm -rf /app/runtime_data && mkdir -p /app/runtime_data/specimen_zone'

echo "==> Registering auto-waking Sprite Service on port 8080"
sprite exec -s "${SPRITE_NAME}" -- bash -lc '
  sprite-env services delete schrodinger >/dev/null 2>&1 || true
  sprite-env services create schrodinger \
    --cmd "$(which python3)" \
    --args /app/server.py \
    --dir /app \
    --http-port 8080 \
    --duration 8s
'

echo "==> Creating pristine baseline checkpoint (clean-baseline)"
sprite checkpoint create -s "${SPRITE_NAME}" --comment "clean-baseline"

echo "==> Making Sprite URL public for judges"
sprite config update -s "${SPRITE_NAME}" --url-auth public || sprite url update -s "${SPRITE_NAME}" --auth public || true

echo "==> Sprite info:"
sprite info -s "${SPRITE_NAME}"
