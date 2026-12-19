#!/usr/bin/env bash
# Download the fastembed models into MODELS_DIR, skipping any that are already present.
#
# Used locally (default .models/, gitignored) and by the Dockerfile, which bakes the models into
# /app/.models so the container never downloads at startup (HF_HUB_OFFLINE=1).
# It deliberately does not import `supportops`: the Docker layer that runs it then depends only
# on the lockfile and this script, so editing the app code doesn't re-download the models.
#
# The model ids must match backend/src/supportops/spike/steps.py (a unit test checks this).
#
# Usage: bash scripts/download_models.sh
#   MODELS_DIR  target directory (default: .models)
#   PYTHON      interpreter with fastembed installed (default: venv/Scripts/python,
#               then venv/bin/python, then python)
set -euo pipefail

EMBED_MODEL="BAAI/bge-small-en-v1.5"
RERANK_MODEL="Xenova/ms-marco-MiniLM-L-6-v2"

MODELS_DIR="${MODELS_DIR:-.models}"

if [[ -z "${PYTHON:-}" ]]; then
  if [[ -x venv/Scripts/python ]]; then
    PYTHON=venv/Scripts/python
  elif [[ -x venv/bin/python ]]; then
    PYTHON=venv/bin/python
  else
    PYTHON=python
  fi
fi

mkdir -p "$MODELS_DIR"

# Paths and ids go in as arguments, never pasted into the Python source.
"$PYTHON" - "$MODELS_DIR" "$EMBED_MODEL" "$RERANK_MODEL" <<'PY'
import sys

from fastembed import TextEmbedding
from fastembed.rerank.cross_encoder import TextCrossEncoder

models_dir, embed_model, rerank_model = sys.argv[1:4]

for model_id, model_class in ((embed_model, TextEmbedding), (rerank_model, TextCrossEncoder)):
    try:
        # Offline first: succeeds only if the model is already complete in models_dir.
        model_class(model_id, cache_dir=models_dir, local_files_only=True)
    except ValueError:
        print(f"downloading {model_id}", flush=True)
        model_class(model_id, cache_dir=models_dir)
    else:
        print(f"skipping {model_id} (present)", flush=True)
PY
