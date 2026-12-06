#!/usr/bin/env bash
# Behavioral test: two compactions in one project within the same second leave two
# transition files, each with its own summary. The hook used to write both to HHMMSS.md,
# so the second summary replaced the first. `date` is stubbed on PATH to a fixed time.
set -uo pipefail

HOOKS="$(cd "$(dirname "${BASH_SOURCE[0]}")/../hooks" && pwd)"
PASS=0; FAIL=0
ok()  { echo "  ok   $1"; PASS=$((PASS+1)); }
bad() { echo "  FAIL $1"; FAIL=$((FAIL+1)); }

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/bin" "$WORK/root/.workspace"
# A fixed clock for every `date +FORMAT` the hook runs; portable to BSD date.
cat > "$WORK/bin/date" <<'STUB'
#!/usr/bin/env bash
for arg in "$@"; do
  case "$arg" in
    +*) exec python3 -c 'import datetime, sys
print(datetime.datetime(2026, 12, 6, 15, 4, 5).strftime(sys.argv[1]))' "${arg#+}" ;;
  esac
done
exec python3 -c 'print("Sun Dec  6 15:04:05 2026")'
STUB
chmod +x "$WORK/bin/date"

compact() {  # compact <summary>
    printf '{"trigger":"auto","compact_summary":"%s"}' "$1" |
        PATH="$WORK/bin:$PATH" CLAUDE_PROJECT_DIR="$WORK/root" bash "$HOOKS/post-compact.sh"
}

echo "test_same_second_compactions_keep_both"
DAY="$WORK/root/.workspace/transitions/2026-12-06"
compact "first summary"
compact "second summary"
compact "third summary"
files=$(cd "$DAY" 2>/dev/null && LC_ALL=C ls | tr '\n' ' ')
[ "$files" = "150405-2.md 150405-3.md 150405.md " ] \
    && ok "three files: 150405.md, 150405-2.md, 150405-3.md" \
    || bad "three files: 150405.md, 150405-2.md, 150405-3.md (got: $files)"
grep -q "first summary" "$DAY/150405.md" 2>/dev/null \
    && ok "the first of the second keeps the name HHMMSS.md and its summary" \
    || bad "the first of the second keeps the name HHMMSS.md and its summary"
grep -q "second summary" "$DAY/150405-2.md" 2>/dev/null \
    && ok "the second summary is in HHMMSS-2.md" || bad "the second summary is in HHMMSS-2.md"
grep -q "third summary" "$DAY/150405-3.md" 2>/dev/null \
    && ok "the third summary is in HHMMSS-3.md" || bad "the third summary is in HHMMSS-3.md"

echo "test_racing_compactions_get_distinct_files"
rm -rf "$DAY"
for i in 1 2 3 4 5 6 7 8; do compact "racer $i" & done
wait
n=$(ls "$DAY" | wc -l | tr -d ' ')
[ "$n" = 8 ] && ok "eight concurrent runs leave eight files" \
    || bad "eight concurrent runs leave eight files (got $n)"
for i in 1 2 3 4 5 6 7 8; do
    [ "$(grep -l "racer $i\$" "$DAY"/*.md | wc -l | tr -d ' ')" = 1 ] || bad "racer $i in exactly one file"
done

echo "$PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
