#!/usr/bin/env bash
# Behavioral test: no registered hook writes .workspace (or anything else) under the
# subdirectory a session is working in. Claude Code reports the shell's current
# directory as the payload's `cwd`, which is a subdirectory after a `cd`, while
# $CLAUDE_PROJECT_DIR stays the project root. A hook that roots itself at the cwd
# scatters `.workspace/` trees through the project (capture-plan.sh did, until it was
# deleted).
#
# Runs every command each plugin's hooks/hooks.json registers, from <root>/src with
# CLAUDE_PROJECT_DIR=<root> and a minimal payload for its event, then asserts src/ is
# still empty. HOME, TMPDIR and CLAUDE_PLUGIN_DATA point into the throwaway root, so no
# hook touches the user's own state.
set -uo pipefail

PLUGINS_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PASS=0; FAIL=0
TIMEOUT=""; command -v timeout >/dev/null && TIMEOUT="timeout 30"

# One record per registered command: plugin dir, event, matcher, command, separated by
# the unit separator: a tab is IFS whitespace, so an empty matcher between two tabs
# would vanish and shift the command into it.
records() {
    python3 - "$PLUGINS_ROOT" <<'PY'
import json, pathlib, sys
root = pathlib.Path(sys.argv[1])
for f in sorted(root.glob("*/hooks/hooks.json")):
    for event, groups in json.loads(f.read_text()).get("hooks", {}).items():
        for g in groups:
            for h in g.get("hooks", []):
                if h.get("type", "command") == "command":
                    print("\x1f".join([str(f.parent.parent), event, g.get("matcher", ""), h["command"]]))
PY
}

# payload <root> <event> <tool>
payload() {
    python3 - "$@" <<'PY'
import json, sys
root, event, tool = sys.argv[1:4]
p = {"session_id": "test-hook-roots", "transcript_path": f"{root}/home/t.jsonl",
     "cwd": f"{root}/src", "hook_event_name": event}
note = f"{root}/.workspace/memory/note.md"
inputs = {"Read": {"file_path": note}, "Grep": {"pattern": "x", "path": f"{root}/.workspace/memory"},
          "Bash": {"command": "cat ../.workspace/memory/note.md"},
          "ExitPlanMode": {"plan": "# Plan\n\nbody\n"}}
if event in ("PreToolUse", "PostToolUse"):
    p.update(tool_name=tool, tool_input=inputs.get(tool, {}))
    if event == "PostToolUse":
        p["tool_response"] = {"plan": "# Plan\n\nbody\n"}
elif event in ("PreCompact", "PostCompact"):
    p.update(trigger="manual", custom_instructions="", compact_summary="a summary")
elif event == "SessionStart":
    p["source"] = "startup"
elif event == "SessionEnd":
    p["reason"] = "exit"
elif event in ("Stop", "SubagentStop"):
    p["stop_hook_active"] = False
print(json.dumps(p))
PY
}

newroot() {
    local r; r=$(mktemp -d)
    git init -q "$r"
    mkdir -p "$r/src" "$r/home" "$r/tmp" "$r/plugin-data" "$r/.workspace/memory"
    printf '# Memory Index\n\n## note.md\n- status: active\n' > "$r/.workspace/memory/MEMORY_INDEX.md"
    printf 'a note\n' > "$r/.workspace/memory/note.md"
    echo "$r"
}

while IFS=$'\x1f' read -r plugin event matcher command; do
    [ -n "$command" ] || { echo "  FAIL unreadable record for $plugin $event"; FAIL=$((FAIL+1)); continue; }
    tools="${matcher:-Bash}"
    case "$event" in PreToolUse|PostToolUse) ;; *) tools="-" ;; esac
    for tool in ${tools//|/ }; do
        script=$(printf '%s\n' "$command" | grep -oE '[A-Za-z0-9_.-]+\.(sh|py|mjs)' | head -1)
        label="$(basename "$plugin") $event"
        [ "$tool" = "-" ] || label="$label [$tool]"
        label="$label $script"
        R=$(newroot)
        payload "$R" "$event" "$tool" > "$R/home/payload.json"
        (
            cd "$R/src" &&
            HOME="$R/home" TMPDIR="$R/tmp" CLAUDE_PLUGIN_DATA="$R/plugin-data" \
            CLAUDE_PROJECT_DIR="$R" CLAUDE_PLUGIN_ROOT="$plugin" \
                $TIMEOUT bash -c "$command" < "$R/home/payload.json"
        ) >/dev/null 2>"$R/home/stderr"
        rc=$?
        # A hook that cannot start (missing interpreter or script) proves nothing.
        if [ "$rc" -eq 126 ] || [ "$rc" -eq 127 ] || [ "$rc" -eq 124 ]; then
            echo "  FAIL $label did not run (exit $rc): $(head -c 200 "$R/home/stderr")"
            FAIL=$((FAIL+1)); rm -rf "$R"; continue
        fi
        wrote=$(cd "$R/.workspace" && find . -type f ! -path ./memory/note.md \
            ! -path ./memory/MEMORY_INDEX.md | sort | tr '\n' ' ')
        stray=$(cd "$R/src" && find . -mindepth 1 | sort | head -5 | tr '\n' ' ')
        if [ -z "$stray" ]; then
            echo "  ok   $label (exit $rc${wrote:+; wrote at root: $wrote})"; PASS=$((PASS+1))
        else
            echo "  FAIL $label wrote under src/: $stray"; FAIL=$((FAIL+1))
        fi
        rm -rf "$R"
    done
done < <(records)

[ $((PASS + FAIL)) -gt 0 ] || { echo "  FAIL no registered hook found"; FAIL=1; }
echo "test_hook_roots.sh: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
