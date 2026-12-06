#!/usr/bin/env bash
set -euo pipefail

# Project the marketplaces' plugin skills into Codex's skills namespace.
#
# Claude Code discovers skills in a plugin's `skills/` directory; Codex discovers
# them by scanning `~/.codex/skills/<name>/SKILL.md`. A SKILL.md is plain
# markdown, so the same file serves both agents. Nothing bridges the two
# namespaces automatically, so a skill added to a plugin stays invisible to
# Codex until someone links it by hand. That is how `deslopify` shipped to
# Claude on 2026-08-17 and reached Codex only after the gap was noticed.
#
# This links rather than copies. A symlink cannot drift, so editing a SKILL.md
# changes it for both agents at once. That is the opposite choice from
# sync-from-toolkit.sh, which copies on purpose because the OSS marketplace has
# to stand alone when cloned. Here both ends are local to one machine, so the
# live link is strictly better.
#
# Usage:
#   scripts/sync-codex-skills.sh            # reconcile ~/.codex/skills/
#   scripts/sync-codex-skills.sh --check    # report drift; nonzero if any
#   scripts/sync-codex-skills.sh DIR...     # use specific marketplace roots
#
# Roots default to this marketplace plus a sibling `plugins-internal` when it
# exists. Override the destination with $CODEX_SKILLS_DIR.
#
# Not every plugin skill belongs in Codex. Codex caps its skill listing at 2% of
# the context window and shortens descriptions to fit, so a skill Codex cannot
# run still costs the matching accuracy of the ones it can. Names listed in
# scripts/codex-skills-exclude.txt are skipped here and unlinked if present;
# Claude keeps them either way. Override with $CODEX_SKILLS_EXCLUDE.
#
# Safety: only symlinks pointing inside the given roots are ever created,
# repointed, or removed. A real directory, or a symlink aimed anywhere else
# (Codex's own skills, the toolkit, hand-written ones), is reported and left
# untouched.
#
# Exit: 0 in sync (or Codex not installed); 1 drift in --check, or a fatal
# config error such as two plugins claiming the same skill name.

CHECK=0
roots=()
for arg in "$@"; do
  case "$arg" in
    --check) CHECK=1 ;;
    -*) echo "sync-codex-skills: unknown option $arg" >&2; exit 1 ;;
    *) roots+=("$arg") ;;
  esac
done

PLUGINS_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ ${#roots[@]} -eq 0 ]]; then
  roots=("$PLUGINS_ROOT")
  [[ -d "$PLUGINS_ROOT/../plugins-internal" ]] &&
    roots+=("$(cd "$PLUGINS_ROOT/../plugins-internal" && pwd)")
fi

DEST="${CODEX_SKILLS_DIR:-$HOME/.codex/skills}"

EXCLUDE_FILE="${CODEX_SKILLS_EXCLUDE:-$PLUGINS_ROOT/scripts/codex-skills-exclude.txt}"
EXCLUDED=""
[[ -f "$EXCLUDE_FILE" ]] &&
  EXCLUDED="$(sed -e 's/#.*//' -e 's/[[:space:]]//g' "$EXCLUDE_FILE" | grep . || true)"

is_excluded() { printf '%s\n' "$EXCLUDED" | grep -qxF "$1"; }

# Codex absent is not a failure: contributors who only use Claude Code must not
# be blocked by a pre-commit hook about an agent they do not run.
if [[ ! -d "$(dirname "$DEST")" ]]; then
  echo "sync-codex-skills: Codex not installed at $(dirname "$DEST"); nothing to do."
  exit 0
fi

# ---- collect skills ---------------------------------------------------------
# One record per skill: name<TAB>source dir<TAB>declaring plugin, newline
# separated. This was an associative array, which is bash 4+; macOS still ships
# bash 3.2 as /bin/bash, so the script died there before linking anything.
RECORDS=""
fatal=0

rec_field() { # rec_field <name> <field-number>
  printf '%s\n' "$RECORDS" | awk -F'\t' -v n="$1" -v f="$2" '$1 == n { print $f; exit }'
}
rec_src()   { rec_field "$1" 2; }
rec_owner() { rec_field "$1" 3; }
rec_names() { printf '%s\n' "$RECORDS" | awk -F'\t' 'NF { print $1 }' | sort; }
rec_count() { rec_names | grep -c . || true; }

# `readlink -f` is GNU; BSD readlink on older macOS has no -f. Skills are
# directories, so `cd -P` resolves them portably. Empty when the path is gone.
resolve_path() {
  [ -e "$1" ] || return 0
  if [ -d "$1" ]; then
    (cd -P "$1" 2>/dev/null && pwd -P)
  else
    (cd -P "$(dirname "$1")" 2>/dev/null && printf '%s/%s\n' "$(pwd -P)" "$(basename "$1")")
  fi
}

for root in "${roots[@]}"; do
  if [[ ! -d "$root" ]]; then
    echo "sync-codex-skills: ERROR root not found: $root" >&2
    exit 1
  fi
  # Every <plugin>/skills/<name>/SKILL.md of a plugin (a directory with
  # .claude-plugin/plugin.json). The manifests do not decide: Claude Code finds a
  # plugin's skills/ directory without them, and a skill missing from one
  # (backlog-review in workflow 1.9.0) used to stay out of Codex unnoticed.
  while IFS= read -r skill_md; do
    src="$(cd "$(dirname "$skill_md")" && pwd)"
    plugin_dir="$(dirname "$(dirname "$src")")"
    [[ -f "$plugin_dir/.claude-plugin/plugin.json" ]] || continue
    plugin="$(basename "$plugin_dir")"
    name="$(basename "$src")"
    existing="$(rec_src "$name")"
    if [[ -n "$existing" && "$existing" != "$src" ]]; then
      echo "sync-codex-skills: ERROR skill name '$name' claimed by both $(rec_owner "$name") and $plugin" >&2
      echo "  Codex's namespace is flat, so the names must be unique across marketplaces." >&2
      fatal=1
      continue
    fi
    is_excluded "$name" && continue
    [[ -n "$existing" ]] || RECORDS="${RECORDS}${name}"$'\t'"${src}"$'\t'"${plugin}"$'\n'
  done < <(find "$root" -mindepth 4 -maxdepth 4 -path '*/skills/*/SKILL.md' -print | LC_ALL=C sort)
done

[[ $fatal -ne 0 ]] && exit 1

if [[ "$(rec_count)" -eq 0 ]]; then
  echo "sync-codex-skills: no skills found in ${roots[*]}" >&2
  exit 1
fi

# Is a path inside one of the marketplace roots? Only those are ours to manage.
in_roots() {
  local p="$1" root
  for root in "${roots[@]}"; do
    [[ "$p" == "$root"/* ]] && return 0
  done
  return 1
}

mkdir -p "$DEST"

drift=0
linked=0; repointed=0; removed=0; ok=0; skipped=0

# ---- reconcile skills ------------------------------------------------------
for name in $(rec_names); do
  src="$(rec_src "$name")"
  link="$DEST/$name"

  if [[ -L "$link" ]]; then
    current="$(resolve_path "$link")"
    if [[ "$current" == "$src" ]]; then
      ok=$((ok + 1))
      continue
    fi
    if ! in_roots "$current" || [[ -z "$current" && ! -e "$link" ]]; then
      # Points outside the marketplaces, or dangles. Not ours to redirect.
      if [[ -z "$current" ]]; then
        echo "sync-codex-skills: WARN $name is a broken symlink -> $(readlink "$link"); leaving alone" >&2
      else
        echo "sync-codex-skills: WARN $name already links outside the marketplaces -> $current; leaving alone" >&2
      fi
      skipped=$((skipped + 1))
      continue
    fi
    if [[ $CHECK -eq 1 ]]; then
      echo "DRIFT: $name links to $current, expected $src" >&2
      drift=1
    else
      ln -sfn "$src" "$link"
      echo "repointed: $name -> $src"
      repointed=$((repointed + 1))
    fi
    continue
  fi

  if [[ -e "$link" ]]; then
    echo "sync-codex-skills: WARN $name exists as a real directory in $DEST; leaving alone" >&2
    skipped=$((skipped + 1))
    continue
  fi

  if [[ $CHECK -eq 1 ]]; then
    echo "DRIFT: $name is a skill of $(rec_owner "$name") but missing from $DEST" >&2
    drift=1
  else
    ln -s "$src" "$link"
    echo "linked: $name -> $src"
    linked=$((linked + 1))
  fi
done

# ---- remove links to skills that no longer exist -----------------------------
# Only symlinks aimed inside the roots. A real directory or a link elsewhere is
# someone else's, and a dangling link is only ours if it pointed into a root.
while IFS= read -r link; do
  name="$(basename "$link")"
  [[ -n "$(rec_src "$name")" ]] && continue
  if is_excluded "$name"; then
    target="$(readlink "$link")"
    in_roots "$target" || in_roots "$(resolve_path "$link")" || continue
    if [[ $CHECK -eq 1 ]]; then
      echo "DRIFT: $name is excluded from Codex but still linked in $DEST" >&2
      drift=1
    else
      rm "$link"
      echo "removed excluded: $name"
      removed=$((removed + 1))
    fi
    continue
  fi
  target="$(readlink "$link")"
  resolved="$(resolve_path "$link")"
  in_roots "$target" || in_roots "$resolved" || continue
  if [[ $CHECK -eq 1 ]]; then
    echo "DRIFT: $name links into the marketplaces but no plugin has that skill: $target" >&2
    drift=1
  else
    rm "$link"
    echo "removed stale: $name -> $target"
    removed=$((removed + 1))
  fi
done < <(find "$DEST" -mindepth 1 -maxdepth 1 -type l -print)

# ---- report -----------------------------------------------------------------
if [[ $CHECK -eq 1 ]]; then
  if [[ $drift -ne 0 ]]; then
    echo "sync-codex-skills: DRIFT detected. Run scripts/sync-codex-skills.sh to reconcile." >&2
    exit 1
  fi
  echo "sync-codex-skills: $DEST in sync ($ok skill(s) linked, $skipped left alone)."
  exit 0
fi

echo "sync-codex-skills: $(rec_count) skills; $linked linked, $repointed repointed, $removed stale removed, $ok already correct, $skipped left alone."
