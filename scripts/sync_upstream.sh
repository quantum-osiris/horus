#!/usr/bin/env bash
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
#
# Idempotent shallow/sparse upstream checkout helper for Project HORUS.
# Checkouts are placed in upstream/<name>/ (gitignored via .gitignore) with nested
# .git directories stripped and exact commit SHAs verified against upstream/UPSTREAM_LOCK.json.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
UPSTREAM_DIR="${REPO_ROOT}/upstream"
LOCK_FILE="${UPSTREAM_DIR}/UPSTREAM_LOCK.json"

FORCE=0
LATEST=0
for arg in "$@"; do
  case "$arg" in
    --force) FORCE=1 ;;
    --latest) LATEST=1 ;;
    -h|--help)
      echo "Usage: $0 [--force] [--latest]"
      echo "  --force   Re-fetch even if upstream/<name>/.upstream_commit already matches."
      echo "  --latest  Fetch remote HEAD instead of pinned SHAs in UPSTREAM_LOCK.json."
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

mkdir -p "${UPSTREAM_DIR}"

lookup_pinned_sha() {
  local name="$1"
  if [[ "$LATEST" -eq 1 ]] || [[ ! -f "${LOCK_FILE}" ]]; then
    return 0
  fi
  python3 - "$LOCK_FILE" "$name" <<'PY'
import json, sys
lock_path, name = sys.argv[1], sys.argv[2]
with open(lock_path, "r", encoding="utf-8") as f:
    data = json.load(f)
for entry in data.get("upstreams", []):
    if entry.get("name") == name and entry.get("commit_sha"):
        print(entry["commit_sha"])
        break
PY
}

sync_repo() {
  local name="$1"
  local url="$2"
  local mode="$3"   # "full" or "sparse"
  shift 3
  local sparse_paths=("$@")

  local dest="${UPSTREAM_DIR}/${name}"
  local marker="${dest}/.upstream_commit"
  local pinned_sha
  pinned_sha="$(lookup_pinned_sha "${name}")"

  if [[ "$FORCE" -eq 0 ]] && [[ -d "${dest}" ]] && [[ -f "${marker}" ]]; then
    local current_sha
    current_sha="$(cat "${marker}")"
    if [[ -z "${pinned_sha}" ]] || [[ "${current_sha}" == "${pinned_sha}" ]]; then
      echo "[skip] ${name} already synced at ${current_sha}"
      return 0
    fi
  fi

  local tmp_dir
  tmp_dir="$(mktemp -d)"
  trap 'rm -rf "${tmp_dir}"' RETURN

  echo "[sync] ${name} <- ${url} (${mode})"
  if [[ -n "${pinned_sha}" ]]; then
    git -C "${tmp_dir}" init -q
    git -C "${tmp_dir}" remote add origin "${url}"
    if [[ "${mode}" == "sparse" ]]; then
      git -C "${tmp_dir}" config core.sparseCheckout true
      git -C "${tmp_dir}" sparse-checkout init --no-cone
      git -C "${tmp_dir}" sparse-checkout set "${sparse_paths[@]}"
    fi
    git -C "${tmp_dir}" fetch --depth 1 --filter=blob:none origin "${pinned_sha}" -q
    git -C "${tmp_dir}" checkout -q FETCH_HEAD
  else
    if [[ "${mode}" == "sparse" ]]; then
      git clone --depth 1 --filter=blob:none --sparse --no-checkout "${url}" "${tmp_dir}/repo" -q
      mv "${tmp_dir}/repo/.git" "${tmp_dir}/.git"
      rmdir "${tmp_dir}/repo"
      git -C "${tmp_dir}" sparse-checkout init --no-cone
      git -C "${tmp_dir}" sparse-checkout set "${sparse_paths[@]}"
      git -C "${tmp_dir}" checkout -q
    else
      git clone --depth 1 "${url}" "${tmp_dir}/repo" -q
      shopt -s dotglob
      mv "${tmp_dir}/repo/"* "${tmp_dir}/"
      shopt -u dotglob
      rmdir "${tmp_dir}/repo"
    fi
  fi

  local resolved_sha
  resolved_sha="$(git -C "${tmp_dir}" rev-parse HEAD)"

  rm -rf "${tmp_dir}/.git"
  rm -rf "${dest}"
  mkdir -p "${dest}"
  shopt -s dotglob
  mv "${tmp_dir}/"* "${dest}/"
  shopt -u dotglob
  printf '%s\n' "${resolved_sha}" > "${marker}"

  rm -rf "${tmp_dir}"
  trap - RETURN
  echo "[ok]   ${name} @ ${resolved_sha}"
}

sync_repo "skill2env" "https://github.com/NVlabs/Skill2Env.git" "full"

sync_repo "harbor" "https://github.com/harbor-framework/harbor.git" "sparse" \
  "/LICENSE" \
  "/README.md" \
  "/src/harbor/verifier/" \
  "/src/harbor/models/verifier/" \
  "/src/harbor/models/task/"

sync_repo "exercism-python" "https://github.com/exercism/python.git" "sparse" \
  "/LICENSE" \
  "/exercises/practice/two-fer/" \
  "/exercises/practice/leap/" \
  "/exercises/practice/isogram/" \
  "/exercises/practice/pangram/" \
  "/exercises/practice/hamming/" \
  "/exercises/practice/rna-transcription/" \
  "/exercises/practice/word-count/" \
  "/exercises/practice/binary-search/"

sync_repo "inspect_ai" "https://github.com/UKGovernmentBEIS/inspect_ai.git" "sparse" \
  "/LICENSE" \
  "/README.md" \
  "/src/inspect_ai/scorer/"

sync_repo "nemo-gym" "https://github.com/NVIDIA-NeMo/Gym.git" "sparse" \
  "/LICENSE" \
  "/ATTRIBUTIONS.md" \
  "/README.md" \
  "/nemo_gym/"

sync_repo "mem0" "https://github.com/mem0ai/mem0.git" "sparse" \
  "/LICENSE" \
  "/README.md" \
  "/mem0/memory/storage.py"

sync_repo "litert-lm" "https://github.com/google-ai-edge/LiteRT-LM.git" "sparse" \
  "/LICENSE" \
  "/README.md" \
  "/python/" \
  "/schema/"

echo "Upstream sync complete under ${UPSTREAM_DIR}."
