#!/usr/bin/env bash
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
# Install or restore the single-command `horus` launcher for HORUS S10-TUI without modifying main's .venv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BIN_DIR="${HOME}/.local/bin"
TARGET="${BIN_DIR}/horus"
BACKUP="${BIN_DIR}/horus.main.bak"

mkdir -p "${BIN_DIR}"

if [[ "${1:-install}" == "restore" ]]; then
  if [[ -f "${BACKUP}" ]]; then
    cp -f "${BACKUP}" "${TARGET}"
    chmod +x "${TARGET}"
    echo "Restored ${TARGET} from ${BACKUP}"
  else
    echo "No backup found at ${BACKUP}" >&2
    exit 1
  fi
  exit 0
fi

if [[ -f "${TARGET}" && ! -f "${BACKUP}" ]]; then
  cp -p "${TARGET}" "${BACKUP}"
fi

PYTHON_BIN="/home/osiris/.venvs/osiris/bin/python"
if [[ ! -x "${PYTHON_BIN}" ]]; then
  PYTHON_BIN="$(command -v python3)"
fi

cat > "${TARGET}" <<EOF
#!${PYTHON_BIN}
# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, "${REPO_ROOT}/src")
from horus.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
EOF

chmod +x "${TARGET}"
echo "Installed HORUS S10 launcher at ${TARGET} -> ${REPO_ROOT}/src (backup: ${BACKUP})"
