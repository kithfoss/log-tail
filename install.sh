#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="${HOME}/.local/bin/log-tail"

mkdir -p "${HOME}/.local/bin"
ln -sf "${SCRIPT_DIR}/log_tail.py" "${TARGET}"
chmod +x "${SCRIPT_DIR}/log_tail.py"

echo "Installed: log-tail -> ${TARGET}"
echo "Make sure ${HOME}/.local/bin is in your PATH."
