#!/bin/sh
# Cut the output an audit quotes to what an issue body can carry.
#
# GitHub refuses an issue body past 65,536 characters with a 422, and `gh issue create`
# then exits nonzero having filed nothing at all — the silence the audit reporters exist to
# break — while the output they quote is the one input whose size nobody controls: a single
# line can hold a whole HTTP response or a traceback. So the detail is cut here, and the cut
# keeps the finding rather than the file's first page:
#
#   - the first lines are kept while they fit `DETAIL_BYTES`, not until a line count is
#     reached, so an audit that finds something on every check keeps its findings instead of
#     losing the ones past the twentieth to a bound the body could have carried;
#   - the last `TAIL_LINES` lines are kept as well, whatever the budget says, because a
#     traceback's cause and a crash's error are the end of the output, and a caller that
#     appends the line a reader needs — verify-release's digest — puts it last;
#   - a line past `LINE_BYTES` keeps its start and its end, joined by ` [...] `. `FAIL: `
#     names the check at the start and the detail a reader acts on — a URL, a path, a
#     version — is often at the end, so cutting the tail alone threw away the finding while
#     leaving the line that named it.
#
# What is left out is named on a line of its own, rather than letting a short list be read
# as the whole finding:
#
#     ... | sh Tools/cap-issue-body.sh
#
# It reads the detail on stdin and writes the capped detail to stdout. Every reporter that
# quotes a log shares it — `.github/workflows/pin-audit.yml`,
# `.github/workflows/verify-release.yml`, `.github/workflows/verify-release-audit.yml`,
# `Tools/ruleset-audit-issue.sh` and `Tools/main-health-issue.sh` — so one audit's body
# cannot keep a cap another one lost. It exits 0 even when it cuts nothing, because the
# reporters run under `set -o errexit`: an exit status that said "nothing was cut" would
# kill the step and file no issue at all.

set -u

# What the quoted part of a body carries, in bytes, counted as each line is printed rather
# than as it was read: a line past the limit costs its cut form, so one enormous line cannot
# spend the budget on text nobody sees. The worst case is `DETAIL_BYTES` plus the ten kept
# tail lines — a little past 25,000 — well inside the 65,536 GitHub accepts, with room for
# the fixed opening and closing every reporter writes around it.
DETAIL_BYTES=20000
# Kept whatever the budget says, since the end of a log is where a traceback and a crash
# name their cause.
TAIL_LINES=10
# What one line keeps, and how much of it is the line's start. A line at or under this is
# never touched, so a body already inside the bound comes out byte for byte.
LINE_BYTES=500
LINE_HEAD=400

detail=$(cat)

# `LC_ALL=C` is the point of the cut: `awk` then counts `length()` and slices `substr()` in
# bytes rather than characters, so a line of three-byte characters is cut at the same byte
# wherever the runner's locale would put it, and the fixed opening and closing keep the whole
# body under what GitHub accepts. A cut can land inside a multi-byte character; `iconv` below
# drops that incomplete sequence rather than writing it into the body.
compose() {
    printf '%s\n' "$detail" |
        LC_ALL=C awk -v budget="$DETAIL_BYTES" -v tail="$TAIL_LINES" \
            -v limit="$LINE_BYTES" -v head="$LINE_HEAD" '
        function show(i, size) {
            size = length(line[i])
            if (size <= limit) {
                print line[i]
                return
            }
            cut++
            print substr(line[i], 1, head) " [...] " substr(line[i], size - (limit - head) + 1)
        }
        {
            line[++number] = $0
            size = length($0) + 1
            if (size > limit + 8) size = limit + 8 # the cut form and its newline
            if (kept == number - 1 && used + size <= budget) {
                used += size
                kept = number
            }
        }
        END {
            first = number - tail + 1
            if (first < kept + 1) first = kept + 1
            cut = 0
            for (i = 1; i <= kept; i++) show(i)
            for (i = first; i <= number; i++) show(i)
            note = ""
            if (first > kept + 1) note = first - kept - 1 " more line(s)"
            if (cut > 0) note = note (note == "" ? "" : ", and ") cut " line(s) cut short"
            if (note != "") printf "… the output above is cut: %s. The run log has the rest.\n", note
        }
        '
}

if command -v iconv >/dev/null 2>&1; then
    compose | iconv -f UTF-8 -t UTF-8 -c
else
    compose
fi
exit 0
