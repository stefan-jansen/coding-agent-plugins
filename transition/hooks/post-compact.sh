#!/bin/bash
# PostCompact hook: save the compact summary to a transition file
#
# Receives JSON on stdin with:
#   { "trigger": "manual"|"auto", "compact_summary": "..." }
#
# Writes the summary to <transitions>/YYYY-MM-DD/<name>, where <transitions> is
# $CLAUDE_TRANSITIONS_DIR or .workspace/transitions/ and <name> is the first free of
# HHMMSS.md, HHMMSS-2.md, HHMMSS-3.md, ..., created exclusively, so a summary never
# replaces another one written in the same second.
# The hook script does the file I/O — no Claude permissions needed.
#
# Exit 0: stdout shown to user (we stay silent)

INPUT=$(cat)

# Extract fields
# Drop the <analysis> scratch block: Claude Code strips it before the model sees
# the summary, so storing it only adds bytes (~15% of summary files measured).
SUMMARY=$(echo "$INPUT" | python3 -c "
import re, sys, json
try:
    data = json.loads(sys.stdin.read())
    s = data.get('compact_summary', '')
    print(re.sub(r'<analysis>.*?</analysis>\\s*', '', s, flags=re.S).strip())
except: pass
" 2>/dev/null)

TRIGGER=$(echo "$INPUT" | python3 -c "
import sys, json
try:
    data = json.loads(sys.stdin.read())
    print(data.get('trigger', 'unknown'))
except: print('unknown')
" 2>/dev/null)

# Skip if no summary
[ -z "$SUMMARY" ] && exit 0

# Write to a timestamped transition file under the transitions directory: one
# file per event, no hour-based grouping.
PROJECT_ROOT="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}"
TODAY=$(date +%Y-%m-%d)
STAMP=$(date +%H%M%S)
NOW=$(date +%H:%M:%S)
# Resolve the transitions directory: $CLAUDE_TRANSITIONS_DIR (absolute, or
# relative to the project root), then the conventional `.workspace/transitions/`.
# Mirrors memory/bin/memory_dir.py's $CLAUDE_MEMORY_DIR rule; kept inline so
# each hook stands alone (no sourcing).
if [ -n "${CLAUDE_TRANSITIONS_DIR:-}" ]; then
    case "$CLAUDE_TRANSITIONS_DIR" in
        /*) TRANSITIONS_DIR="$CLAUDE_TRANSITIONS_DIR" ;;
        *)  TRANSITIONS_DIR="$PROJECT_ROOT/$CLAUDE_TRANSITIONS_DIR" ;;
    esac
else
    TRANSITIONS_DIR="$PROJECT_ROOT/.workspace/transitions"
fi

DIR="$TRANSITIONS_DIR/$TODAY"
mkdir -p "$DIR" || exit 0

# The naming rule, shared with /handoff (coding-agent-toolkit skills/handoff/
# transition_path.py, which uses the UTC clock where this hook uses local time): the
# first free of HHMMSS.md, HHMMSS-2.md, HHMMSS-3.md, ... Each name is created with
# noclobber, which opens with O_EXCL, so of two writers racing for one name exactly one
# gets it and the other moves to the next. The cap stops a loop on an unwritable
# directory.
FILE=""
for k in $(seq 1 1000); do
    if [ "$k" -eq 1 ]; then name="${STAMP}.md"; else name="${STAMP}-${k}.md"; fi
    if ( set -C; : > "$DIR/$name" ) 2>/dev/null; then
        FILE="$DIR/$name"
        break
    fi
done
[ -z "$FILE" ] && { echo "post-compact: no free transition name in $DIR" >&2; exit 0; }

cat > "$FILE" << EOF
# Compact summary ($TRIGGER) - $TODAY $NOW

$SUMMARY
EOF

exit 0
