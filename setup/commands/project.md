---
allowed-tools: [Read, Write, Bash, AskUserQuestion]
argument-hint: "[project-name]"
description: Bootstrap a project's agent infrastructure (.workspace/ + AGENTS.md, no CLAUDE.md) through a short interview. Detects language and existing setup; idempotent; produces the canonical Claude + Codex shared layout.
---

# /setup:project — bootstrap a project for Claude + Codex

You are running the **SETUP** step. Your job: take the current directory —
empty, or an existing repo — and bring it to the canonical agent layout that
both Claude Code and Codex expect, **through a short interview** so the
resulting `AGENTS.md` describes *this* project rather than a placeholder
skeleton.

This is the single, canonical setup command. There is no `/setup:python`,
`/setup:existing`, or `/setup:javascript` — this command subsumes all of them.
(`/setup:user` is separate: it sets up your *global* `~/AGENTS.md`, not a
project.)

## Principles

- **Dialogue-driven, but only for what the environment can't tell you.** Detect
  first; ask only the questions the files don't already answer. An empty folder
  needs more questions than a mature repo.
- **Idempotent.** Safe to re-run. Never overwrite an existing `AGENTS.md`,
  memory file, `CLAUDE.md`, or `settings.json` — enrich or skip.
- **No `CLAUDE.md`.** Claude Code (v2.1.277+) reads `AGENTS.md` natively, with
  its `@` imports, but only when no `CLAUDE.md` exists in the project or any
  directory above it. Creating one would turn that off. An existing project
  that already has a one-line `@AGENTS.md` `CLAUDE.md` keeps it; it loads the
  same content and never double-loads.
- **Canonical layout.** `AGENTS.md` (root) +
  `.workspace/{memory,transitions,work}` (shared state) + `.claude/`
  (Claude-only config). NEVER create `.claude/memory/`,
  `.claude/transitions/`, or `.claude/work/` — those are deprecated.
- **Self-contained.** Everything this command needs is inline. No sourcing of
  external scripts or shared template files.

---

## Phase 1 — Detect (read-only)

Run this block and read the report before asking anything.

```bash
echo "=== Project detection ==="
PROJECT_NAME="${1:-$(basename "$PWD")}"
echo "name: $PROJECT_NAME"
echo "cwd:  $PWD"

# Is this a git repo? Is it empty?
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "git: yes ($(git rev-parse --show-toplevel))"
else
  echo "git: no"
fi
FILECOUNT=$(find . -maxdepth 1 -mindepth 1 ! -name '.git' | wc -l | tr -d ' ')
echo "top-level entries (excl .git): $FILECOUNT"

# Already set up?
for f in AGENTS.md CLAUDE.md .workspace .claude/settings.json; do
  [ -e "$f" ] && echo "present: $f" || echo "absent:  $f"
done

# Language signals
echo "--- language signals ---"
[ -f pyproject.toml ] && echo "python: pyproject.toml"
[ -f setup.py ]       && echo "python: setup.py"
[ -f requirements.txt ] && echo "python: requirements.txt"
[ -f package.json ]   && echo "node: package.json"
[ -f go.mod ]         && echo "go: go.mod"
[ -f Cargo.toml ]     && echo "rust: Cargo.toml"
ls *.py >/dev/null 2>&1 && echo "python: loose .py files"

# Locate a plugin marketplace to wire into settings.json
echo "--- marketplace ---"
MARKET=""
for cand in "$HOME/agents/coding/plugins" "$HOME/coding-agent-plugins" "$HOME/agents/plugins"; do
  if [ -f "$cand/.claude-plugin/marketplace.json" ]; then MARKET="$cand"; break; fi
done
[ -n "$MARKET" ] && echo "marketplace: $MARKET" || echo "marketplace: not found (will use placeholder)"

# Candidates for canonical modules, and an existing table
echo "--- module candidates ---"
{ find . -maxdepth 3 -type d \( -name lib -o -name common \); find src -mindepth 1 -maxdepth 1 -type d; } 2>/dev/null \
  | grep -vE '/(\.|archive/|legacy/|node_modules/)|__pycache__|egg-info' | sort
grep -q '^## Canonical modules' AGENTS.md 2>/dev/null && echo "present: Canonical modules table"
```

Interpret the report:

- **Fully set up** (`AGENTS.md` + `.workspace` + `settings.json` all present):
  tell the user it's already bootstrapped, offer to *enrich* `AGENTS.md` via the
  interview instead of regenerating, and stop the mechanical phases unless they
  ask.
- **Partially set up:** run the generation phase — it only fills what's missing.
- **Empty / fresh:** run the full flow.

---

## Phase 2 — Interview (short, forceful, one question at a time)

Gather what `AGENTS.md` needs and the detector couldn't infer. **Ask one
question at a time**, react to each answer, and skip anything the environment
already answered. Do not batch. Do not accept vague answers — an `AGENTS.md`
built from "it's a tool for stuff" is worthless.

Cover, at minimum:

1. **Purpose** — one or two sentences: what is this project, who is it for, what
   is true when it works? Challenge fluff.
2. **What it deliberately is NOT** — the scope hedge. Force at least one
   exclusion; this is what keeps future agents from over-building.
3. **Hard rules** — load-bearing constraints an agent must not violate (pinned
   versions, "never touch X", data that must not be committed, a required tool).
   If there are none yet, say so explicitly rather than inventing them.
4. **Primary language / tooling** — only if detection was ambiguous or the folder
   is empty. Use `AskUserQuestion` for this discrete choice. If the project is
   Python (detected or chosen), ask whether to also scaffold Python tooling
   (Phase 5).
5. **Workstreams** - does the project hold more than one workstream (research
   tracks, apps or experiments that could share code)? If not, skip the rest.
   If yes, ask for the canonical module of shared statistics and helpers, then
   for each domain library (data access, costs, models), offering the Phase 1
   candidates. If `AGENTS.md` already has the table, show it and ask only for
   kinds of code it lacks.

Adapt the depth to the project: a throwaway needs two questions; a system
that will host real work deserves the full set. Play the answers back in
3-5 bullets and get an explicit "yes" before writing `AGENTS.md`.

---

## Phase 3 — Generate agent infrastructure (idempotent)

Run this once the interview is confirmed. It creates only what's missing.

```bash
set -e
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
    grep -q '^auto_loaded_cap:' "$WS/memory/MEMORY_INDEX.md" || \
      sed -i.bak '0,/^---$/!{0,/^---$/s/^---$/auto_loaded_cap: 3500\n---/}' \
        "$WS/memory/MEMORY_INDEX.md" && rm -f "$WS/memory/MEMORY_INDEX.md.bak"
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
```

---

## Phase 4 — Write AGENTS.md from the interview

If `AGENTS.md` already exists, do NOT overwrite it — offer to weave the
interview answers into the existing file instead, and show the diff first.
When the answers add nothing the file lacks, leave it byte-for-byte unchanged
and say so. Never rewrite, reorder or reformat an existing "Canonical modules"
table: append rows only for kinds of code it lacks, after its last row.

Otherwise, write `AGENTS.md` with the **Write** tool (not bash), filling
`Purpose`, `What this repo deliberately is NOT`, `Code vs data layout`, and
`Hard rules` from the interview. Keep the memory / session-progress / layout
sections verbatim — they are the canonical wiring and must not be paraphrased.

Use this structure:

```markdown
# <PROJECT_NAME>

## Purpose

<interview: one paragraph — what this project is and who it's for>

## What this repo deliberately is NOT

<interview: the scope hedge — at least one explicit exclusion>

## Code vs data layout

| Path | Purpose |
|---|---|
| <fill from detection + interview> | |

## Hard rules

- <interview: load-bearing constraints; omit the section only if the user
  confirmed there are none yet>

## Canonical modules

<only when the project has more than one workstream; omit the section otherwise>

| Kind of code | Module |
|---|---|
| <interview, one row per answer, in the order given> | `<path>` |

Reuse order: first the module this table names for that kind of code, extended
in place; then the shared libraries named in `~/AGENTS.md`; a function whose
use proves general moves into a shared library, with its tests.

## Common bash invocations

​```bash
<fill if known — build/test/lint entry points; leave empty otherwise>
​```

## Slash commands (Claude Code)

- See `.claude/commands/` for project-specific commands.

## Project memory

Memory is index-only at session start. `.workspace/memory/MEMORY_INDEX.md`
lists every memory file with its `status`, `last_referenced`, `tokens` and
`anchors`. Read the body of an indexed file on demand when its topic is
relevant; the index tells you what exists and whether it is current. Never
`@`-include a memory file other than the index — that loads the full text into
every context window and bypasses the memory budget.

@.workspace/memory/MEMORY_INDEX.md

### Claude auto-memory (writer-asymmetric)

Claude Code writes autonomous learnings to `.workspace/memory-auto/MEMORY.md`,
redirected there from the default `~/.claude/projects/<slug>/memory/` by
`autoMemoryDirectory` in **`.claude/settings.local.json`**. Claude loads
`MEMORY.md` natively on every session. Codex has no equivalent and reads it on
demand, like any other memory file.

The setting is per-machine, not committed: Claude Code accepts only an absolute
path or one starting with `~/`, and a relative path is ignored silently, so the
value names this checkout and the other machine sets its own. After cloning,
run `/setup:project` again or write the file by hand; `bin/auto_memory.py` in the memory
plugin reports which store is live.

It sits outside `.workspace/memory/` on purpose: the memory plugin recurses
into that directory, so auto-memory nested inside it would be seeded into the
index and swept by `/memory-gc`. Model-authored memory accumulates through
Claude sessions only; Codex-only sessions rely on the curated files.

### Session progress

Session progress goes to timestamped `.workspace/transitions/YYYY-MM-DD/HHMMSS.md`
files, one per event, written by the `transition` plugin's own
PreCompact/PostCompact hooks. No per-project wiring is needed. `/handoff`
covers a Claude/Codex host swap or a deliberate `/clear`; `/continue` resumes. Both agents share the files.

​```bash
ls -r .workspace/transitions/$(date +%Y-%m-%d)/*.md   # newest first
​```

## Agent infrastructure layout

​```
AGENTS.md                  # this file — Claude Code and Codex both read it natively
.workspace/                # SHARED state for both Claude and Codex
  memory/                  #   curated memory; only MEMORY_INDEX.md is @-included
  memory-auto/             #   Claude auto-memory (harness writes; Codex reads). Kept
                           #   OUT of memory/ because the memory plugin recurses
                           #   into it: model-written notes would land in the
                           #   curated index and in /memory-gc.
  transitions/             #   session progress (transition plugin writes; timestamped HHMMSS.md)
  work/                    #   active work units / plans
.claude/                   # CLAUDE-SPECIFIC ONLY (different schema from Codex)
  settings.json            #   marketplaces, enabled plugins, permissions
  settings.local.json      #   per-machine, gitignored: autoMemoryDirectory (absolute path)
  commands/                #   project slash-commands
​```
```

(The three `​```` fences above carry a zero-width marker only so this template
nests inside the command file — emit normal ```` ``` ```` fences in the real
`AGENTS.md`.)

---

## Phase 5 — Optional Python tooling (only if Python + user opted in)

If the project is Python and the user wanted tooling scaffolded, create these
only when absent. Skip the whole phase otherwise.

```bash
set -e
PROJECT_NAME="${1:-$(basename "$PWD")}"

if [ ! -f pyproject.toml ]; then
cat > pyproject.toml << EOF
[project]
name = "$PROJECT_NAME"
version = "0.1.0"
description = ""
requires-python = ">=3.10"
dependencies = []

[project.optional-dependencies]
dev = ["pytest>=8.0", "pytest-cov>=5.0", "ruff>=0.5.0", "pre-commit>=3.7"]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.ruff]
line-length = 100

[tool.ruff.lint]
select = ["E", "F", "I", "N", "W", "UP"]

[tool.pytest.ini_options]
testpaths = ["tests"]
EOF
echo "created: pyproject.toml"
fi

if [ ! -f .pre-commit-config.yaml ]; then
cat > .pre-commit-config.yaml << 'EOF'
repos:
  - repo: https://github.com/astral-sh/ruff-pre-commit
    rev: v0.5.0
    hooks:
      - id: ruff
        args: [--fix]
      - id: ruff-format
EOF
echo "created: .pre-commit-config.yaml"
fi

grep -q '^\.venv/' .gitignore 2>/dev/null || cat >> .gitignore << 'EOF'
__pycache__/
*.py[cod]
.venv/
.pytest_cache/
.ruff_cache/
.coverage
dist/
*.egg-info/
.env
EOF
mkdir -p "src/$PROJECT_NAME" tests
[ -f "src/$PROJECT_NAME/__init__.py" ] || touch "src/$PROJECT_NAME/__init__.py"
echo "python tooling ready. Next: uv venv && uv pip install -e '.[dev]' && pre-commit install"
```

---

## Phase 6 — Continuous review (roborev), opt-in

Ask once: **"Enable roborev continuous code review on every commit? [Y/n]"**
Default yes. If yes:

```bash
if command -v jq >/dev/null 2>&1 && [ -f .claude/settings.json ]; then
  tmp=$(mktemp) && jq '.enabledPlugins["roborev@local"] = true' .claude/settings.json > "$tmp" && mv "$tmp" .claude/settings.json && echo "enabled: roborev@local"
fi
command -v roborev >/dev/null 2>&1 && roborev init >/dev/null 2>&1 && echo "roborev init: hook installed" || echo "install roborev (https://roborev.io) then run 'roborev init'"
```

---

## Done

Summarize what was created vs. skipped, then point the user at the next step:
- Fill any remaining blanks in `AGENTS.md` and `.workspace/memory/project_state.md`.
- If Python tooling was scaffolded: `uv venv && uv pip install -e '.[dev]' && pre-commit install`.
- Start work with `/align` for the first work unit.
