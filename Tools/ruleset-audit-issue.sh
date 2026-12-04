#!/bin/sh
# Compose the body of the issue `.github/workflows/ruleset-audit.yml` opens when the
# ruleset audit fails.
#
# The body has four shapes, one per way the run can end, and only the last happens on its
# own: a drilled run, a run that left no log at all, a run whose output named no check, and
# a run that found something. The four drills exercise those shapes on purpose, so those
# branches used to be exercised only when someone dispatched one. They live here instead of in the workflow's
# `run:` block so `Tools/test_ruleset_audit_issue.py` can feed this script a fake log and
# check the body for all four shapes, which means `Tools/run-tests.py` exercises every
# branch on every run; `Tools/check-workflows.py` then holds each drill to the branch that
# reaches it, and the sentence saying the failure was asked for to sitting inside that
# branch rather than anywhere in the body.
#
#     sh Tools/ruleset-audit-issue.sh --log PATH --run-url URL
#         [--simulate_failure BOOL] [--simulate_drift BOOL]
#         [--simulate_silence BOOL] [--simulate_traceback BOOL]
#
# Each `--simulate_…` flag is the dispatch input of the same name. It is `true` on the run
# that asked for that drill and `false` — or empty, which is what an input renders to on a
# schedule — on every other, so nothing here decides anything on a real failure. The body
# goes to stdout. Nothing here reads GitHub or the tree.
#
# The body is capped at what GitHub accepts. An issue body past 65,536 characters is refused
# with a 422, and `gh issue create` then exits nonzero having filed nothing at all — the
# silence this reporter exists to break — while the log is the one input whose size nobody
# controls: a single line can hold a whole HTTP response. So the output quoted here keeps
# its first lines, each cut to a line, and says what it left out, rather than letting a
# short list be read as the whole finding.

set -u

# `cut -c` counts characters, but under the C locale it counts bytes and can split a
# multi-byte character, leaving the issue body with a broken sequence. The body is UTF-8,
# so it is cut in a UTF-8 locale; a runner without C.UTF-8 falls back to the old
# byte-counting, which still bounds the body.
export LC_ALL=C.UTF-8

log=''
run_url=''
simulate_failure=false
simulate_drift=false
simulate_silence=false
simulate_traceback=false

usage() {
    printf 'usage: %s --log PATH --run-url URL [--simulate_failure BOOL] [--simulate_drift BOOL] [--simulate_silence BOOL] [--simulate_traceback BOOL]\n' "${0##*/}" >&2
    exit 2
}

while [ "$#" -gt 0 ]; do
    option=$1
    shift
    [ "$#" -gt 0 ] || usage
    option_value=$1
    shift
    case $option in
        --log)
            log=$option_value
            ;;
        --run-url)
            run_url=$option_value
            ;;
        --simulate_failure)
            simulate_failure=$option_value
            ;;
        --simulate_drift)
            simulate_drift=$option_value
            ;;
        --simulate_silence)
            simulate_silence=$option_value
            ;;
        --simulate_traceback)
            simulate_traceback=$option_value
            ;;
        *)
            usage
            ;;
    esac
done

[ -n "$log" ] || usage
[ -n "$run_url" ] || usage

# A drill's value is the input a dispatch renders, so anything else is a mistake in the
# workflow rather than a false: reading `trueish` as off would file a drilled run's issue as
# a real fault, which is the one thing the drills exist to prevent. Two drills in one
# dispatch are not refused: the chain below takes the first branch that matches, the way it
# always has, and refusing would leave a failing run with no issue at all.
for value in "$simulate_failure" "$simulate_drift" "$simulate_silence" "$simulate_traceback"; do
    case $value in
        true | false | '') ;;
        *)
            printf '%s: a drill flag takes true, false or an empty value, not %s\n' "${0##*/}" "$value" >&2
            exit 2
            ;;
    esac
done

# What an issue body can carry: 65,536 characters, past which GitHub refuses it with a 422
# and nothing is filed. Twenty lines of 500 characters leave the fixed opening and closing
# far inside that. The lines are read from the start — a finding is named near the top of an
# audit's output, and the branch for output that named no check already quotes from the end.
DETAIL_LINES=20
DETAIL_CHARS=500

# The detail as the body carries it, with what was left out named on a line of its own.
# `cut -c` is POSIX and counts characters, so a cut lands between them rather than inside
# one, and anything left past the budget means a line was cut.
fit_detail() {
    kept=$(printf '%s\n' "$1" | cut -c "1-$DETAIL_CHARS" | head -n "$DETAIL_LINES")
    printf '%s\n' "$kept"
    note=''
    lines=$(printf '%s\n' "$1" | grep -c '')
    if [ "$lines" -gt "$DETAIL_LINES" ]; then
        note="$((lines - DETAIL_LINES)) more line(s)"
    fi
    if printf '%s\n' "$1" | cut -c "$((DETAIL_CHARS + 1))-" | grep -q .; then
        note="${note:+$note, and }cut at $DETAIL_CHARS characters a line"
    fi
    if [ -n "$note" ]; then
        printf '… the output above is cut: %s. The run log has the rest.\n' "$note"
    fi
}

# The audit may never have run: a failed checkout fails this job with no log at all, and a
# missing file is the same shape as an empty one here — no output, so no check was named.
output=$(cat "$log" 2>/dev/null || true)
failures=$(printf '%s\n' "$output" | grep '^FAIL' || true)
count=$(printf '%s\n' "$failures" | grep -c '^FAIL' || true)

if [ "$simulate_failure" = true ]; then
    # A drilled run is not a drift, so it must not read like one: this branch comes first,
    # before any branch that claims the audit found something, and says that nothing was
    # judged.
    opening=$(printf 'The ruleset audit was drilled on run %s by workflow_dispatch (simulate_failure). No ruleset check was judged, so the stored ruleset is not known to be wrong: this issue exists to exercise these steps, and the next run without the input closes it.' "$run_url")
    detail=$failures
    closing='This run asked for the drill by setting simulate_failure, so there is nothing to fix. The next run without it closes this issue.'
elif [ -z "$output" ]; then
    opening=$(printf 'The scheduled ruleset audit failed on run %s before it printed anything, so it stopped in a step ahead of the audit and no ruleset check was judged.' "$run_url")
    detail='no audit output: the job failed before the audit step ran'
    closing='The failure is in a step ahead of the audit, so the run log names it: checkout or the workflow itself.'
    # The silence drill reaches this branch on purpose, and its issue has to say the failure
    # was asked for before it says anything else: a missing log is exactly what a real
    # checkout failure leaves. The sentence is prefixed to the wording above rather than
    # given a branch of its own, which would leave that wording unexercised.
    if [ "$simulate_silence" = true ]; then
        opening=$(printf 'The ruleset audit was drilled with no audit log at all on run %s by workflow_dispatch (simulate_silence). No ruleset check was judged, so the stored ruleset is not known to be wrong: the failure below was asked for, and the audit never ran.\n\n%s' "$run_url" "$opening")
        closing='This run asked for the silence drill by setting simulate_silence, so there is nothing to fix. The next run without it closes this issue.'
    fi
elif [ "$count" = '0' ]; then
    opening=$(printf 'The scheduled ruleset audit failed on run %s before it could judge the ruleset; the tail of its output is below.' "$run_url")
    detail=$(printf '%s\n' "$output" | tail -20)
    closing='The audit stopped without naming a check, so the run log and the output above are where the cause is.'
    # The traceback drill reaches this branch on purpose, and its issue opens by saying so,
    # for the same reason as the two above: an audit that died and a drilled one leave the
    # same output.
    if [ "$simulate_traceback" = true ]; then
        opening=$(printf 'The ruleset audit was drilled with traceback output on run %s by workflow_dispatch (simulate_traceback). No ruleset check was judged, so the stored ruleset is not known to be wrong: the failure below was asked for, and nothing was read from the stored ruleset.\n\n%s' "$run_url" "$opening")
        closing='This run asked for the traceback drill by setting simulate_traceback, so there is nothing to fix. The next run without it closes this issue.'
    fi
else
    opening=$(printf 'The scheduled ruleset audit failed on run %s: %s ruleset check(s) failed.' "$run_url" "$count")
    detail=$failures
    closing='Each line names what the stored ruleset does differently from the checks main pins: a context it dropped (it no longer blocks), a context it carries that nothing pins (it can wait forever), a missing required_status_checks or pull_request rule, a ruleset that is not active, one whose target is not branches (it then enforces on tags while main is blocked by nothing), a bypass actor, or a ref_name condition that no longer covers the default branch. Fix the ruleset, then re-run the audit with workflow_dispatch.'
    # The drift drill reaches this branch on purpose, so the sentence above is the one that
    # gets exercised. Its issue still opens by saying the failure was asked for, which is
    # why this check sits after that sentence and adds to it instead of taking a branch of
    # its own: a branch of its own would never reach the wording the drill exists to
    # exercise.
    if [ "$simulate_drift" = true ]; then
        opening=$(printf 'The ruleset audit was drilled with drift-shaped output on run %s by workflow_dispatch (simulate_drift). No ruleset check was judged, so the stored ruleset is not known to be wrong: the failure below was asked for, and nothing was read from the stored ruleset.\n\n%s' "$run_url" "$opening")
        closing='This run asked for the drift drill by setting simulate_drift, so there is nothing to fix. The next run without it closes this issue.'
    fi
fi

# Cut to fit the issue before it is printed, so a log whose size nobody controls cannot
# turn the report into the 422 that files nothing.
detail=$(fit_detail "$detail")

printf '%s\n\n' "$opening"
printf '%s\n' "$detail" | sed 's/^/    /'
printf '\n%s\n' "$closing"
