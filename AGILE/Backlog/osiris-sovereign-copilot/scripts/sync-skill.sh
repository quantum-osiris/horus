#!/usr/bin/env bash
# sync-skill.sh - validate this skill, then copy (default) or symlink it from
# its master folder into agent skill folders. Run it in WSL.
#
#   bash sync-skill.sh               copy to $WS/.github/skills and $WS/.agents/skills
#   bash sync-skill.sh --home        also ~/.agents/skills, ~/.copilot/skills, ~/.claude/skills
#   bash sync-skill.sh --mode link   symlink each target to the master instead
#   bash sync-skill.sh --dry-run     validate, print the plan, change nothing
#   bash sync-skill.sh --prune       delete stale files inside this skill's targets
#   options: --src DIR (default: folder above this script), --workspace DIR
#
# WS = --workspace, else $OSIRIS_WORKSPACE, else $HOME/src/quantum-osiris.
# Validation is scripts/check-skill.py (needs python3). Targets that resolve to
# the same folder are synced once. Nothing is deleted without --prune; nothing
# is committed. Exit: 0 ok, 1 validation or copy failure, 2 usage error.
set -euo pipefail

MODE=copy; HOME_TARGETS=0; PRUNE=0; DRY=0
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
WS="${OSIRIS_WORKSPACE:-$HOME/src/quantum-osiris}"

usage() { sed -n '2,15p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }
die() { echo "FAIL: $*" >&2; exit 1; }
run() { if [ "$DRY" -eq 1 ]; then echo "  [dry-run] $*"; else "$@"; fi; }

while [ $# -gt 0 ]; do
  case "$1" in
    --mode) MODE="${2:?--mode needs copy or link}"; shift 2 ;;
    --home) HOME_TARGETS=1; shift ;;
    --prune) PRUNE=1; shift ;;
    --dry-run) DRY=1; shift ;;
    --src) SRC="$(cd "${2:?--src needs a folder}" && pwd -P)"; shift 2 ;;
    --workspace) WS="${2:?--workspace needs a folder}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done
case "$MODE" in copy|link) ;; *) echo "--mode must be copy or link" >&2; exit 2 ;; esac

NAME="$(basename "$SRC")"
[ -f "$SRC/SKILL.md" ] || die "no SKILL.md in $SRC"

# ---- validate the master copy; any failure stops before a single write ----
command -v python3 > /dev/null 2>&1 || die "python3 is required to run scripts/check-skill.py"
[ -f "$SRC/scripts/check-skill.py" ] || die "missing $SRC/scripts/check-skill.py"
python3 -I "$SRC/scripts/check-skill.py" "$SRC" || die "validation failed; nothing was copied"

# The skill is SKILL.md, references/*.md and scripts/*.sh|*.ps1|*.py. Anything
# else in the master folder stays behind (check-skill.py lists it).
mapfile -t FILES < <(cd "$SRC" && {
  echo SKILL.md
  find references -maxdepth 1 -type f -name '*.md' 2>/dev/null || true
  find scripts -maxdepth 1 -type f \( -name '*.sh' -o -name '*.ps1' -o -name '*.py' \) 2>/dev/null || true
} | LC_ALL=C sort -u)
declare -A IN_SKILL=()
for f in "${FILES[@]}"; do IN_SKILL["$f"]=1; done

# ---- targets ----
[ -d "$WS" ] || die "workspace $WS not found (set OSIRIS_WORKSPACE or pass --workspace)"
TARGETS=("$WS/.github/skills/$NAME" "$WS/.agents/skills/$NAME")
if [ "$HOME_TARGETS" -eq 1 ]; then
  TARGETS+=("$HOME/.agents/skills/$NAME" "$HOME/.copilot/skills/$NAME" "$HOME/.claude/skills/$NAME")
fi
# bootstrap_osiris_agents.py --global-links turns ~/.claude/skills into a link
# to ~/.agents/skills; sync each real skills folder once. Resolve the parent
# only, so a target that is itself a link to the master (--mode link) still
# counts as its own target.
declare -A SEEN=()
UNIQUE=()
for t in "${TARGETS[@]}"; do
  r="$(realpath -m -- "$(dirname "$t")")/$NAME"
  if [ -n "${SEEN[$r]:-}" ]; then echo "skip $t (same folder as ${SEEN[$r]})"; continue; fi
  SEEN["$r"]="$t"; UNIQUE+=("$t")
done
TARGETS=("${UNIQUE[@]}")

sync_one() {
  local dst="$1" parent f mode
  parent="$(dirname "$dst")"
  [ "$(basename "$dst")" = "$NAME" ] || die "refusing target $dst (its last folder must be $NAME)"
  if [ ! -L "$dst" ] && [ "$(realpath -m -- "$dst")" = "$SRC" ]; then
    echo "skip $dst (this is the master)"; return 0
  fi
  run mkdir -p "$parent"
  if [ "$MODE" = link ]; then
    if [ -L "$dst" ]; then run ln -sfn "$SRC" "$dst"
    elif [ -e "$dst" ]; then die "$dst is a real folder; use --mode copy, or move it aside yourself first"
    else run ln -s "$SRC" "$dst"; fi
    echo "OK link $dst -> $SRC"; return 0
  fi
  # copy mode: an old symlink is replaced by a real folder (rm on a link never touches the master)
  if [ -L "$dst" ]; then run rm -- "$dst"; fi
  for f in "${FILES[@]}"; do
    mode=0644; case "$f" in scripts/*.sh|scripts/*.py) mode=0755 ;; esac
    run install -D -m "$mode" "$SRC/$f" "$dst/$f"
  done
  if [ "$DRY" -eq 0 ]; then
    for f in "${FILES[@]}"; do
      [ "$(sha256sum < "$SRC/$f")" = "$(sha256sum < "$dst/$f")" ] || die "hash mismatch after copy: $dst/$f"
    done
    local present=()
    mapfile -t present < <(cd "$dst" && find . -type f | sed 's|^\./||' | LC_ALL=C sort)
    for f in "${present[@]}"; do
      [ -z "${IN_SKILL[$f]:-}" ] || continue
      if [ "$PRUNE" -eq 1 ]; then rm -f -- "$dst/$f"; echo "  pruned $dst/$f"
      else echo "  stale, left in place (use --prune): $dst/$f"; fi
    done
  fi
  if [ "$DRY" -eq 1 ]; then echo "PLAN copy $dst (${#FILES[@]} files)"; return 0; fi
  echo "OK copy $dst (${#FILES[@]} files, sha256 checked)"
  if git -C "$parent" rev-parse --is-inside-work-tree > /dev/null 2>&1; then
    echo "  note: inside git repo $(git -C "$parent" rev-parse --show-toplevel); files show as untracked. Nothing was committed."
  fi
}

for t in "${TARGETS[@]}"; do sync_one "$t"; done
echo "done: mode=$MODE dry_run=$DRY targets=${#TARGETS[@]}. Edit only the master, then run this again."
