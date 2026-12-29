#!/usr/bin/env bash
set -euo pipefail

EPHEMERAL_ROOT="/tmp/comfy"
mkdir -p "${EPHEMERAL_ROOT}/output" "${EPHEMERAL_ROOT}/user/default/workflows"

if [ -d /opt/preset_workflows ]; then
  cp -f /opt/preset_workflows/*.json "${EPHEMERAL_ROOT}/user/default/workflows/" 2>/dev/null || true
fi

echo "[ComfyUI Cloud Run L4] Stateless RAM-only mode active (zero Cloud Storage persistence)."
python -c "import torch; print('CUDA available:', torch.cuda.is_available(), '| Device:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU')"

exec python /opt/ComfyUI/main.py \
  --listen 0.0.0.0 \
  --port "${PORT:-8188}" \
  --enable-cors-header "*" \
  --disable-partner-nodes \
  --output-directory "${EPHEMERAL_ROOT}/output" \
  --user-directory "${EPHEMERAL_ROOT}/user"
