#!/usr/bin/env python3
"""Fail when the ruleset that blocks merges no longer requires the checks `main` pins.

`REQUIRED_CONTEXTS` in `Tools/check-workflows.py` says which checks `ci.yml` must report
on every pull request, and `REVIEW_CHECK` names the pin review the same file pins. The
ruleset is what makes them block, and it is stored in GitHub
rather than in the tree: a context removed from it, or replaced by a name no workflow
reports, leaves every check in this repository green and the merge button back. Nothing
else can see that, because nothing else reads the stored state. This asks the API what
the ruleset requires and compares it with the list.

Two failures are reported for that reason, and they are opposites:

- a context in `REQUIRED_CONTEXTS` that the ruleset no longer requires stops blocking a
  merge, which is the hand edit this exists to catch;
- a context the ruleset requires that `REQUIRED_CONTEXTS` does not name has nothing held
  to report it, so it can wait forever and block every merge instead.

A ruleset that is not `active` — `evaluate` or `disabled` — keeps every context and
enforces none of them, so it is reported too.

The read needs no secret while this repository is public: the endpoint answers an
unauthenticated request, which is how the daily run works, and `GITHUB_TOKEN` is only
passed to lift the unauthenticated quota. A private repository is different: reading a
ruleset needs `Administration: read`, and a workflow cannot request it, because
`administration` is not one of the keys a `permissions:` block accepts. `GITHUB_TOKEN`
would then be refused (a 404, not a 403), and the fix is a fine-grained token with that
permission stored as `RULESET_TOKEN`; the message this script prints for a refused read
says so instead of blaming the ruleset for not existing.

A scheduled failure is a red row in a list nobody watches. `pin-audit.yml` files an issue
for its failures because of it; this run relies on being read beside the other daily runs
until that stops being enough.

Usage:
    python Tools/check-ruleset.py [--repo owner/name] [--ruleset ID]
"""

import argparse
import importlib.util
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKFLOW_RULE = HERE / "check-workflows.py"
# The ruleset this repository keeps `main` behind. The API has no notion of "the one that
# matters", so the id is named here and the workflow passes nothing.
DEFAULT_RULESET = 27486599
API = "https://api.github.com/repos/{repo}/rulesets/{ruleset}"
TIMEOUT = 30


def expected_contexts(tool=WORKFLOW_RULE):
    """The checks `main` pins, from `Tools/check-workflows.py`, in one list.

    That is `REQUIRED_CONTEXTS` — the checks `ci.yml` reports — plus `REVIEW_CHECK`, the
    pin review. The review is required on `main` as well, but its name is held by its own
    rule and by `pin-review.yml`'s job rather than by `REQUIRED_CONTEXTS`, which only
    `ci.yml` can satisfy. The ruleset requires both, so this comparison must too: a
    pin-review check dropped from the ruleset stops blocking merges just as quietly.
    """
    spec = importlib.util.spec_from_file_location("check_workflows", tool)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return tuple(dict.fromkeys((*module.REQUIRED_CONTEXTS, module.REVIEW_CHECK)))


def contexts_in(data):
    """The contexts a ruleset requires, or None when it carries no such rule."""
    for rule in data.get("rules") or []:
        if isinstance(rule, dict) and rule.get("type") == "required_status_checks":
            parameters = rule.get("parameters") or {}
            return [
                entry.get("context")
                for entry in parameters.get("required_status_checks") or []
                if isinstance(entry, dict)
            ]
    return None


def compare(data, required):
    """Every way this ruleset stops `required` from blocking a merge, as messages."""
    messages = []
    enforcement = data.get("enforcement")
    if enforcement != "active":
        messages.append(
            f"the ruleset is {enforcement!r}, not 'active', so it is not enforced and its "
            "required checks block nothing"
        )
    contexts = contexts_in(data)
    if contexts is None:
        messages.append(
            "the ruleset has no required_status_checks rule, so no check blocks a merge"
        )
        return messages
    for context in required:
        if context not in contexts:
            messages.append(
                f"the ruleset does not require {context!r}, so a pull request can merge "
                "without it; a hand edit here silently unblocks a check `main` pins"
            )
    for context in sorted(set(contexts)):
        if context not in required:
            messages.append(
                f"the ruleset requires {context!r}, which no workflow here is held to "
                "report; it can wait forever and block every merge"
            )
    return messages


def refused(code, detail=""):
    """What a refused read means, naming the permission a private repository would need."""
    body = " ".join(str(detail).split())[:200]
    if code in (403, 404):
        return (
            f"HTTP {code} reading the ruleset: {body}. A public repository answers this "
            "read without a token; a private one needs Administration: read, which a "
            "workflow's permissions cannot grant — store a fine-grained token with that "
            "permission as RULESET_TOKEN and pass it here"
        )
    return f"HTTP {code} reading the ruleset: {body}"


def read_ruleset(repo, ruleset, token=None):
    """(the ruleset, None) as the API returns it, or (None, why it could not be read)."""
    request = urllib.request.Request(
        API.format(repo=repo, ruleset=ruleset),
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "ruleset-audit",
        },
    )
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return json.load(response), None
    except urllib.error.HTTPError as error:
        return None, refused(error.code, error.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        return None, f"could not read {request.full_url}: {error}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--repo",
        default=os.environ.get("GITHUB_REPOSITORY"),
        help="owner/name; defaults to $GITHUB_REPOSITORY, which a workflow sets",
    )
    parser.add_argument(
        "--ruleset",
        type=int,
        default=DEFAULT_RULESET,
        help=f"ruleset id (default: {DEFAULT_RULESET})",
    )
    args = parser.parse_args(argv)

    problems = []
    if not args.repo:
        problems.append(
            "no repository: pass --repo owner/name, or set GITHUB_REPOSITORY, which a "
            "workflow already sets"
        )
    else:
        token = os.environ.get("RULESET_TOKEN") or os.environ.get("GITHUB_TOKEN")
        data, problem = read_ruleset(args.repo, args.ruleset, token)
        if problem:
            problems.append(problem)
        else:
            problems.extend(compare(data, expected_contexts()))

    for problem in problems:
        print(f"FAIL: {problem}", file=sys.stderr)
    if problems:
        print(f"{len(problems)} ruleset check(s) failed", file=sys.stderr)
        return 1

    print(
        f"ok ruleset {args.ruleset} on {args.repo} requires exactly the "
        f"{len(expected_contexts())} check(s) main pins, and is enforced"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
