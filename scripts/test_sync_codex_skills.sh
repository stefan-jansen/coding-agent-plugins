#!/usr/bin/env bash
# Behavioral tests for sync-codex-skills.sh. The script linked only the skills a plugin's
# plugin.json listed, so a skill directory missing from its manifest (backlog-review in
# workflow 1.9.0) never reached Codex, and --check reported it in sync.
set -uo pipefail

PLUGINS_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SYNC="$PLUGINS_ROOT/scripts/sync-codex-skills.sh"
PASS=0; FAIL=0
ok()  { echo "  ok   $1"; PASS=$((PASS+1)); }
bad() { echo "  FAIL $1"; FAIL=$((FAIL+1)); }

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

skill() {  # skill <root> <plugin> <name> [declare]: a skill directory, optionally in plugin.json
    mkdir -p "$1/$2/.claude-plugin" "$1/$2/skills/$3"
    printf -- '---\nname: %s\ndescription: test skill %s\n---\nbody\n' "$3" "$3" > "$1/$2/skills/$3/SKILL.md"
    [ -f "$1/$2/.claude-plugin/plugin.json" ] || printf '{"name":"%s","skills":[]}\n' "$2" > "$1/$2/.claude-plugin/plugin.json"
    if [ "${4:-}" = declare ]; then
        python3 - "$1/$2/.claude-plugin/plugin.json" "$3" <<'PY'
import json, sys
d = json.load(open(sys.argv[1])); d.setdefault("skills", []).append(f"./skills/{sys.argv[2]}")
json.dump(d, open(sys.argv[1], "w"))
PY
    fi
}

echo "test_sync_includes_every_skill"
DEST="$WORK/codex1/skills"; mkdir -p "$DEST"
CODEX_SKILLS_DIR="$DEST" bash "$SYNC" "$PLUGINS_ROOT" > /dev/null 2>&1
want=$(cd "$PLUGINS_ROOT" && for f in */skills/*/SKILL.md; do
           [ -f "${f%%/*}/.claude-plugin/plugin.json" ] && basename "$(dirname "$f")"; done |
       grep -vxF -f <(sed -e 's/#.*//' -e 's/[[:space:]]//g' "$PLUGINS_ROOT/scripts/codex-skills-exclude.txt" | grep .) |
       LC_ALL=C sort)
have=$(ls "$DEST" | LC_ALL=C sort)
[ -L "$DEST/backlog-review" ] && ok "backlog-review is linked" || bad "backlog-review is linked"
[ "$want" = "$have" ] && ok "the links are exactly the skill directories minus the excluded names" \
    || bad "the links are exactly the skill directories minus the excluded names (missing: $(comm -23 <(echo "$want") <(echo "$have") | tr '\n' ' ') extra: $(comm -13 <(echo "$want") <(echo "$have") | tr '\n' ' '))"

echo "test_check_flags_unsynced_skill"
R="$WORK/root2"; DEST="$WORK/codex2/skills"; mkdir -p "$DEST"
skill "$R" p a declare
CODEX_SKILLS_DIR="$DEST" CODEX_SKILLS_EXCLUDE=/dev/null bash "$SYNC" "$R" > /dev/null 2>&1
CODEX_SKILLS_DIR="$DEST" CODEX_SKILLS_EXCLUDE=/dev/null bash "$SYNC" --check "$R" > /dev/null 2>&1 \
    && ok "--check passes right after a sync" || bad "--check passes right after a sync"
skill "$R" p b
CODEX_SKILLS_DIR="$DEST" CODEX_SKILLS_EXCLUDE=/dev/null bash "$SYNC" --check "$R" > /dev/null 2>&1 \
    && bad "--check fails on a skill directory added without a sync (exit 0)" \
    || ok "--check fails on a skill directory added without a sync"

echo "test_excluded_and_foreign_untouched"
R="$WORK/root3"; DEST="$WORK/codex3/skills"; mkdir -p "$DEST" "$WORK/elsewhere/mine" "$DEST/handmade"
skill "$R" p kept; skill "$R" p hidden declare
printf 'hidden\n' > "$WORK/exclude.txt"
ln -s "$WORK/elsewhere/mine" "$DEST/mine"
CODEX_SKILLS_DIR="$DEST" CODEX_SKILLS_EXCLUDE="$WORK/exclude.txt" bash "$SYNC" "$R" > /dev/null 2>&1
[ -L "$DEST/kept" ] && ok "a skill no manifest lists is linked" || bad "a skill no manifest lists is linked"
[ ! -e "$DEST/hidden" ] && ok "an excluded skill is not linked" || bad "an excluded skill is not linked"
[ "$(readlink "$DEST/mine")" = "$WORK/elsewhere/mine" ] && ok "a foreign link keeps its target" \
    || bad "a foreign link keeps its target"
[ -d "$DEST/handmade" ] && [ ! -L "$DEST/handmade" ] && ok "a real directory stays" || bad "a real directory stays"
CODEX_SKILLS_DIR="$DEST" CODEX_SKILLS_EXCLUDE="$WORK/exclude.txt" bash "$SYNC" --check "$R" > /dev/null 2>&1 \
    && ok "--check passes with foreign entries and an excluded skill" \
    || bad "--check passes with foreign entries and an excluded skill"

echo "test_sync_codex_skills.sh: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
