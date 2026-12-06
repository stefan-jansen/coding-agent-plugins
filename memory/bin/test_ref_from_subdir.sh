#!/usr/bin/env bash
# Behavioral test: a memory file read while the session works in a subdirectory still
# counts as a reference. Claude Code's PreToolUse payload carries the shell's current
# directory as `cwd`; the hook took that as the project root, looked for
# <subdir>/.workspace/memory, and recorded nothing, so memory-gc saw such files as unread.
set -uo pipefail

HOOK="$(cd "$(dirname "${BASH_SOURCE[0]}")/../hooks" && pwd)/pre_tooluse_memory_ref.py"
PASS=0; FAIL=0
ok()  { echo "  ok   $1"; PASS=$((PASS+1)); }
bad() { echo "  FAIL $1"; FAIL=$((FAIL+1)); }

R=$(mktemp -d); OTHER=$(mktemp -d)
trap 'rm -rf "$R" "$OTHER"' EXIT
mkdir -p "$R/src" "$R/.workspace/memory" "$OTHER/.workspace/memory"
printf 'a note\n' > "$R/.workspace/memory/note.md"
printf 'other\n' > "$OTHER/.workspace/memory/other.md"

hook() {  # hook <project dir> <cwd> <tool> <input json>
    printf '{"tool_name":"%s","tool_input":%s,"cwd":"%s"}' "$3" "$4" "$2" |
        CLAUDE_PROJECT_DIR="$1" python3 "$HOOK"
}
recorded() {  # recorded <memory dir> <key>
    python3 -c 'import json, sys
d = json.load(open(sys.argv[1] + "/.index_state.json"))
sys.exit(0 if sys.argv[2] in d.get("files", {}) else 1)' "$1" "$2" 2>/dev/null
}

echo "test_read_from_subdirectory_is_recorded_at_the_root"
hook "$R" "$R/src" Read "{\"file_path\":\"$R/.workspace/memory/note.md\"}"
recorded "$R/.workspace/memory" note.md && ok "Read of the root's note from src/ is recorded" \
    || bad "Read of the root's note from src/ is recorded"
rm -f "$R/.workspace/memory/.index_state.json"
hook "$R" "$R/src" Bash '{"command":"cat ../.workspace/memory/note.md"}'
recorded "$R/.workspace/memory" note.md && ok "a relative path resolves against cwd, not the root" \
    || bad "a relative path resolves against cwd, not the root"
[ -z "$(cd "$R/src" && find . -mindepth 1)" ] && ok "nothing written under src/" \
    || bad "nothing written under src/"

echo "test_cwd_outside_the_project_keeps_its_own_root"
hook "$R" "$OTHER" Read "{\"file_path\":\"$OTHER/.workspace/memory/other.md\"}"
recorded "$OTHER/.workspace/memory" other.md && ok "a read in another repo is recorded in that repo" \
    || bad "a read in another repo is recorded in that repo"

echo "test_ref_from_subdir.sh: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
