#!/usr/bin/env bash
# Create the canonical Claude + Codex project layout in the current directory.
# Idempotent: creates only what is missing, never overwrites a file.
# Called by /setup:project (Phase 3) and by the toolkit's agent-init.
# Usage: project-layout.sh [PROJECT_NAME]
set -euo pipefail
WS=".workspace"; CL=".claude"
PROJECT_NAME="${1:-$(basename "$PWD")}"

# Shared state (Claude + Codex)
mkdir -p "$WS/memory" "$WS/memory-auto" "$WS/transitions" "$WS/work"
touch "$WS/memory-auto/.gitkeep" "$WS/transitions/.gitkeep" "$WS/work/.gitkeep"

# Claude-only config
mkdir -p "$CL/commands"

# NOTE: transition capture is handled by the `transition` plugin's own
# PreCompact/PostCompact hooks (plugin-level, timestamped HHMMSS.md).
# Do NOT seed a per-project transition hook here — the old per-project
# UserPromptSubmit -> init-transition.sh wiring created hour-based HH.md stubs
# and was removed 2026-08-05. Enabling the plugin is all that's needed.

# Resolve marketplace path (detected in Phase 1; placeholder if absent)
MARKET=""
for cand in "$HOME/agents/coding/plugins" "$HOME/coding-agent-plugins" "$HOME/agents/plugins"; do
  [ -f "$cand/.claude-plugin/marketplace.json" ] && { MARKET="$cand"; break; }
done
[ -n "$MARKET" ] || MARKET="~/path/to/coding-agent-plugins"

# settings.json is committed, so it must not name this machine's absolute
# marketplace path: on a second machine that checks the repo out elsewhere
# (/home vs /Users) the project-level `local` entry overrides the working
# user-level one and no plugin loads. Write the marketplace block only when the
# user settings do not already define `local`.
MARKET_BLOCK=""
if ! python3 -c 'import json,os,sys; d=json.load(open(os.path.expanduser("~/.claude/settings.json"))); sys.exit(0 if "local" in d.get("extraKnownMarketplaces",{}) else 1)' 2>/dev/null; then
  MARKET_BLOCK="  \"extraKnownMarketplaces\": {
    \"local\": { \"source\": { \"source\": \"directory\", \"path\": \"$MARKET\" } }
  },"
fi

# settings.json — only if absent (never clobber a real one)
if [ ! -f "$CL/settings.json" ]; then
cat > "$CL/settings.json" << SETTINGS_EOF
{
${MARKET_BLOCK:+$MARKET_BLOCK
}  "enabledPlugins": {
    "system@local": true,
    "workflow@local": true,
    "memory@local": true,
    "development@local": true
  }
}
SETTINGS_EOF
echo "created: $CL/settings.json (marketplace: $MARKET)"
else
  echo "kept: $CL/settings.json (already present)"
fi

# Redirect Claude's auto memory into the repo, so it is committed, synced to
# the other machine, and readable by Codex.
#
# The value MUST be absolute or start with `~/`: a relative path is parsed,
# ignored, and writes go to ~/.claude/projects/<slug>/memory/ with nothing
# said (probed against Claude Code v2.1.287, 2026-10-02). An absolute path
# cannot be committed, because the two machines check the repo out at
# different paths, so it goes in per-machine settings.local.json.
if [ ! -f "$CL/settings.local.json" ]; then
  printf '{\n  "autoMemoryDirectory": "%s/.workspace/memory-auto"\n}\n' "$PWD" \
    > "$CL/settings.local.json"
  echo "created: $CL/settings.local.json (autoMemoryDirectory -> $PWD/.workspace/memory-auto)"
elif ! grep -q autoMemoryDirectory "$CL/settings.local.json" 2>/dev/null; then
  echo "note: $CL/settings.local.json exists without autoMemoryDirectory - add"
  echo "      \"autoMemoryDirectory\": \"$PWD/.workspace/memory-auto\" by hand."
fi
grep -q '^\.claude/settings\.local\.json' .gitignore 2>/dev/null \
  || echo '.claude/settings.local.json' >> .gitignore

# Memory seeds — only if absent
if [ ! -f "$WS/memory/project_state.md" ]; then
cat > "$WS/memory/project_state.md" << EOF
# Project state — $PROJECT_NAME

## What's working

-

## What's stubbed or absent

-

## Decisions to make

-
EOF
fi

if [ ! -f "$WS/memory/conventions.md" ]; then
cat > "$WS/memory/conventions.md" << 'EOF'
# Conventions

## Code

-

## Commits

- Plain `git commit`. Where pre-commit is configured, run `pre-commit install`
  once so checks fire automatically. Never `--no-verify`.
- Conventional-commit style: `feat:`, `fix:`, `chore:`, `docs:`.

## Infrastructure

- Memory + transitions live at `.workspace/` (shared by Claude and Codex). NOT `.claude/memory/`.
- `.claude/` holds only Claude-specific config: `settings.json`, `hooks/`, `commands/`.
- Session progress goes to `.workspace/transitions/YYYY-MM-DD/HHMMSS.md`,
  written by the `transition` plugin's own hooks. One file per event.
EOF
fi

if [ ! -f "$WS/memory/decisions.md" ]; then
cat > "$WS/memory/decisions.md" << 'EOF'
# Decisions

Record load-bearing choices with the reasoning. Future agents read this
before suggesting alternatives.

## YYYY-MM-DD: <Decision title>

**Why**:

**Trade-off**:
EOF
fi

# MEMORY_INDEX.md — the ONLY memory file AGENTS.md @-includes. Everything else
# in .workspace/memory/ is read on demand, so the auto-loaded cost stays the
# size of the index rather than the size of the memory directory.
if [ ! -f "$WS/memory/MEMORY_INDEX.md" ]; then
  SEEDER="$MARKET/memory/bin/memory_init_index.sh"
  if [ -x "$SEEDER" ] || [ -f "$SEEDER" ]; then
    bash "$SEEDER" >/dev/null && echo "created: $WS/memory/MEMORY_INDEX.md (memory plugin seeder)"
    # The seeder leaves the per-project cap unset and verify_index.sh warns
    # about it. Set it here so a fresh project starts without a warning.
    # awk, not GNU sed's 0,/re/ address: macOS ships BSD sed, which rejects it.
    if ! grep -q '^auto_loaded_cap:' "$WS/memory/MEMORY_INDEX.md"; then
      awk '/^---$/ && ++n == 2 { print "auto_loaded_cap: 3500" } { print }' \
        "$WS/memory/MEMORY_INDEX.md" > "$WS/memory/MEMORY_INDEX.md.tmp"
      mv "$WS/memory/MEMORY_INDEX.md.tmp" "$WS/memory/MEMORY_INDEX.md"
    fi
  else
    # Fallback: the memory plugin is not on this machine. Write a valid index
    # by hand; token counts are a chars/4 estimate and `/memory-gc` corrects
    # them on its first run.
    {
      echo "---"
      echo "# Auto-generated. This is the single auto-loaded memory artifact;"
      echo "# @-include only this file. Edit statuses through /memory-gc."
      echo "auto_loaded_cap: 3500"
      echo "---"
      echo
      echo "# Memory Index"
      echo
      for f in "$WS"/memory/*.md; do
        b=$(basename "$f")
        [ "$b" = "MEMORY_INDEX.md" ] && continue
        echo "## $b"
        echo "- status: active"
        echo "- last_referenced: $(date +%Y-%m-%d)"
        echo "- tokens: $(( $(wc -c < "$f") / 4 ))"
        echo "- anchors: -"
        echo
      done
    } > "$WS/memory/MEMORY_INDEX.md"
    echo "created: $WS/memory/MEMORY_INDEX.md (inline fallback; run /memory-gc to correct counts)"
  fi
else
  echo "kept: $WS/memory/MEMORY_INDEX.md (already present)"
fi

# No CLAUDE.md: Claude Code reads AGENTS.md natively unless a CLAUDE.md exists
# here or in a parent directory. Report one that would block it.
[ -f CLAUDE.md ] && echo "kept: CLAUDE.md (existing; it must contain @AGENTS.md)"
d="$(cd .. && pwd)"
while [ "$d" != "/" ]; do
  [ -f "$d/CLAUDE.md" ] && echo "WARNING: $d/CLAUDE.md stops Claude reading this project's AGENTS.md natively"
  d="$(dirname "$d")"
done
echo "infrastructure ready."
