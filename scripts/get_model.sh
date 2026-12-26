#!/usr/bin/env bash
# Adds the small AI model (optional). Downloads 1.3 GB once; after that it works offline.
# Qwen3 1.7B, Apache 2.0 license, 4-bit file made by the llama.cpp team.
set -euo pipefail
cd "$(dirname "$0")/.."
VENV="${REFUNDSAFE_VENV:-$HOME/.venvs/refundsafe}"
[ -x "$VENV/bin/python" ] || { echo "Run scripts/setup.sh first."; exit 1; }
REVISION=daeb8e2d528a760970442092f6bf1e55c3b659eb
NAME=Qwen3-1.7B-Q4_K_M.gguf
SHA256=d2387ca2dbfee2ffabce7120d3770dadca0b293052bc2f0e138fdc940d9bc7b5
FILE="${REFUNDSAFE_MODEL:-$HOME/.cache/refundsafe/models/$NAME}"

if [ -f "offline/$NAME" ]; then   # made by scripts/offline_bundle.sh --model
  "$VENV/bin/pip" install -q --disable-pip-version-check --no-index --find-links offline/wheels \
    -r requirements-model.lock
  echo "$SHA256  offline/$NAME" | sha256sum -c --quiet
  mkdir -p "$(dirname "$FILE")"
  cp "offline/$NAME" "$FILE"
  echo "Ready, without internet. Start RefundSafe again to use the model."
  exit 0
fi

echo "1/2 Installing llama.cpp. It is built on this computer, which can take 10 to 30 minutes."
if ! command -v g++ >/dev/null || ! command -v curl >/dev/null; then
  if [ "$(id -u)" = 0 ]; then apt-get update -q; apt-get install -y -q build-essential curl
  else sudo apt-get update -q; sudo apt-get install -y -q build-essential curl; fi
fi
"$VENV/bin/pip" install --disable-pip-version-check -r requirements-model.lock

echo "2/2 Downloading the model"
mkdir -p "$(dirname "$FILE")"
if [ ! -f "$FILE" ]; then
  curl -fL --retry 5 -C - -o "$FILE.part" \
    "https://huggingface.co/ggml-org/Qwen3-1.7B-GGUF/resolve/$REVISION/$NAME"
  if ! echo "$SHA256  $FILE.part" | sha256sum -c --quiet; then
    rm -f "$FILE.part"
    echo "The downloaded file is damaged, so it was removed. Run this again."
    exit 1
  fi
  mv "$FILE.part" "$FILE"
fi
echo "Ready. Start RefundSafe again to use the model."
