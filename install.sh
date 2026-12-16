#!/usr/bin/env bash
# install.sh — copy Agent Cognition Skills into a Copilot skills directory.
#
# Usage:
#   bash install.sh [target-dir] [--research] [--converge]
#
# Default target: ~/.copilot/skills (user-global).
# Pass a path to install into a project: bash install.sh ./my-repo/.copilot/skills
# Add --research to include Probe; add --converge to include Converge (PMMC).
set -e

SKILLS=(intent goal improve record learn)

SRC=$(cd "$(dirname "$0")" && pwd)
DST="$HOME/.copilot/skills"
RESEARCH=0
CONVERGE=0
TARGET_SET=0

for arg in "$@"; do
  case "$arg" in
    --research)
      RESEARCH=1
      ;;
    --converge)
      CONVERGE=1
      ;;
    *)
      if [ "$TARGET_SET" -eq 1 ]; then
        echo "ERROR: unexpected argument: $arg" >&2
        exit 2
      fi
      DST="$arg"
      TARGET_SET=1
      ;;
  esac
done

if [ "$RESEARCH" -eq 1 ]; then
  SKILLS+=(probe)
fi
if [ "$CONVERGE" -eq 1 ]; then
  SKILLS+=(converge)
fi

for skill in "${SKILLS[@]}"; do
  if [ ! -f "$SRC/$skill/SKILL.md" ]; then
    echo "ERROR: missing required skill file: $SRC/$skill/SKILL.md. Installation not started." >&2
    exit 1
  fi
done

mkdir -p "$DST"

for skill in "${SKILLS[@]}"; do
  mkdir -p "$DST/$skill"
  cp "$SRC/$skill/SKILL.md" "$DST/$skill/SKILL.md"
  echo "  installed: $skill"
done

# The Trail skill was renamed Record in v5.0.0; remove a stale installed copy (only if it is that skill).
if grep -qx 'name: trail' "$DST/trail/SKILL.md" 2>/dev/null; then
  rm -rf "$DST/trail"
  echo "  removed: trail (renamed to record)"
fi

# The Orient skill was renamed Learn in v6.0.0; remove a stale installed copy (only if it is that skill).
if grep -qx 'name: orient' "$DST/orient/SKILL.md" 2>/dev/null; then
  rm -rf "$DST/orient"
  echo "  removed: orient (renamed to learn)"
fi

# The Destination skill was renamed Goal in v7.0.0; remove a stale installed copy (only if it is that skill).
if grep -qx 'name: destination' "$DST/destination/SKILL.md" 2>/dev/null; then
  rm -rf "$DST/destination"
  echo "  removed: destination (renamed to goal)"
fi

# Optional: PRINCIPLES.md alongside the skills folders
if [ -f "$SRC/PRINCIPLES.md" ]; then
  cp "$SRC/PRINCIPLES.md" "$DST/PRINCIPLES.md"
  echo "  installed: PRINCIPLES.md"
fi

# Record what was installed so a run can show which skill text governed it (EAOM LF-12).
FILES=()
for skill in "${SKILLS[@]}"; do FILES+=("$skill/SKILL.md"); done
if [ -f "$SRC/PRINCIPLES.md" ]; then FILES+=("PRINCIPLES.md"); fi
sha256_of() {
  local raw=""
  if command -v sha256sum >/dev/null 2>&1; then
    raw=$(sha256sum "$1" | awk '{print $1}')
  elif command -v shasum >/dev/null 2>&1; then
    raw=$(shasum -a 256 "$1" | awk '{print $1}')
  elif command -v openssl >/dev/null 2>&1; then
    raw=$(openssl dgst -sha256 "$1" | awk '{print $NF}')
  elif command -v python3 >/dev/null 2>&1; then
    raw=$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$1")
  elif command -v python >/dev/null 2>&1; then
    raw=$(python -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$1")
  else
    echo "ERROR: cannot compute SHA-256 for $1 (need sha256sum, shasum, openssl, python3, or python)" >&2
    return 1
  fi
  raw=$(printf '%s' "$raw" | tr 'A-F' 'a-f')
  if [[ ! "$raw" =~ ^[0-9a-f]{64}$ ]]; then
    echo "ERROR: invalid SHA-256 digest '$raw' for $1" >&2
    return 1
  fi
  printf '%s' "$raw"
}
DIGESTS=()
for i in "${!FILES[@]}"; do
  d=$(sha256_of "$DST/${FILES[$i]}") || exit 1
  DIGESTS+=("$d")
done
SOURCE="unknown"
DIRTY="null"
if command -v git >/dev/null 2>&1 && COMMIT=$(git -C "$SRC" rev-parse HEAD 2>/dev/null); then
  SOURCE="$COMMIT"
  if [ -n "$(git -C "$SRC" status --porcelain -- "${SKILLS[@]}" PRINCIPLES.md 2>/dev/null)" ]; then DIRTY="true"; else DIRTY="false"; fi
fi
{
  printf '{\n  "source": "%s",\n  "source_dirty": %s,\n  "installed_at": "%s",\n  "files": {\n' \
    "$SOURCE" "$DIRTY" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  last=$(( ${#FILES[@]} - 1 ))
  for i in "${!FILES[@]}"; do
    sep=","; [ "$i" -eq "$last" ] && sep=""
    printf '    "%s": "sha256:%s"%s\n' "${FILES[$i]}" "${DIGESTS[$i]}" "$sep"
  done
  printf '  }\n}\n'
} > "$DST/acs-install.json"
echo "  recorded: acs-install.json"

echo ""
echo "Installed Agent Cognition Skills to: $DST"
echo "Action: Run (/improve)"
echo "Automatic: intent before work; record afterward; goal and learning when evidence requires them"
if [ "$RESEARCH" -eq 1 ]; then
  echo "Research: /probe installed for ARF experiments"
else
  echo "Probe omitted. Re-run with --research only for ARF experiments"
fi
