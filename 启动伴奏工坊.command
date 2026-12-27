#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
export PYTHONUTF8=1
export PYTHONDONTWRITEBYTECODE=1
unset PYTHONPATH PYTHONHOME
data="${STUDIO_DATA_DIR:-$PWD}"
mkdir -p "$data"
export UV_PROJECT_ENVIRONMENT="$data/.venv"
if [[ "$(uname -m)" != arm64 ]]; then
  echo "此 Mac 启动器需要原生 Apple 芯片环境。"
  exit 1
fi
if ! command -v uv >/dev/null && [[ ! -x "$data/.local/uv" ]]; then
  echo "正在为此程序准备 uv…"
  mkdir -p "$data/.local"
  (
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    curl --retry 2 --connect-timeout 20 --max-time 240 -fsSL 'https://github.com/astral-sh/uv/releases/download/0.12.23/uv-aarch64-apple-darwin.tar.gz' -o "$tmp/uv.tar.gz"
    printf '50487ae565ccd96e499056b4674d438f4c53170202617b4c759defe0c6a1b544  %s\n' "$tmp/uv.tar.gz" | shasum -a 256 -c -
    tar -xzf "$tmp/uv.tar.gz" -C "$tmp" uv-aarch64-apple-darwin/uv
    mv "$tmp/uv-aarch64-apple-darwin/uv" "$data/.local/uv"
  )
fi
if [[ -x "$data/.local/uv" ]]; then UV="$data/.local/uv"; else UV=$(command -v uv); fi
"$UV" sync --locked --inexact --no-dev
"$UV_PROJECT_ENVIRONMENT/bin/python" -m studio --prepare
exec "$UV_PROJECT_ENVIRONMENT/bin/python" -m studio "$@"
