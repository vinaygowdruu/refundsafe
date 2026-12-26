#!/usr/bin/env bash
# Collects everything that setup.sh would download, for a computer without internet.
# Run it on a computer with internet, then copy the whole project folder.
#   ./scripts/offline_bundle.sh            Python packages, about 40 MB
#   ./scripts/offline_bundle.sh --model    the AI model too, 1.3 GB more
set -euo pipefail
cd "$(dirname "$0")/.."
VENV="${REFUNDSAFE_VENV:-$HOME/.venvs/refundsafe}"
[ -x "$VENV/bin/python" ] || { echo "Run scripts/setup.sh first."; exit 1; }
PIP=("$VENV/bin/pip" --disable-pip-version-check)
MACHINE=$(uname -m)
mkdir -p offline/wheels
download() {   # list of packages; for Python 3.12 and 3.13
  for version in 3.12 3.13; do
    "${PIP[@]}" download -q -d offline/wheels -r "$1" --only-binary=:all: --no-deps \
      --python-version "$version" --platform "manylinux2014_$MACHINE" \
      --platform "manylinux_2_17_$MACHINE" --platform "manylinux_2_28_$MACHINE"
  done
}
download requirements.lock
if [ "${1:-}" = "--model" ]; then
  ./scripts/get_model.sh
  grep -v '^llama-cpp-python' requirements-model.lock > offline/others.txt
  download offline/others.txt
  rm offline/others.txt
  echo "Building llama.cpp again, without the special instructions of this processor"
  CMAKE_ARGS="-DGGML_NATIVE=OFF" "${PIP[@]}" wheel -q --no-deps --no-cache-dir \
    --no-binary llama-cpp-python -w offline/wheels "$(grep '^llama-cpp-python' requirements-model.lock)"
  cp "${REFUNDSAFE_MODEL:-$HOME/.cache/refundsafe/models/Qwen3-1.7B-Q4_K_M.gguf}" offline/
fi
echo "Ready: offline/ ($(du -sh offline | cut -f1)). Copy the whole project folder."
