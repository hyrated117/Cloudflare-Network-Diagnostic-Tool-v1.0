#!/usr/bin/env python3
"""Self-test for the step in `release.yml` that decides whether a release exists.

The step used to ask `gh release view`, whose by-tag lookup is `GET /releases/tags/{tag}`,
documented to return published releases only; the draft that command can also reach comes
from a second lookup inside the CLI, so whether a leftover draft was seen depended on the
`gh` the runner shipped. A draft left by a run that stopped between the create and its
upload could therefore read as absent, and the create that followed was refused because
the tag already had a release: the one state the update branch exists for. The step now
reads the releases list, which holds drafts for a token that can write, and picks one of
three paths from what it finds.

Each path is pinned here by running the workflow's own `run:` block, extracted from
`release.yml` rather than copied, against a fake `gh` on `PATH` that logs every call and
answers with a canned listing: no release at all creates one; a published release is
edited and re-uploaded and is never published again; a draft is edited, uploaded, read back
for its assets and then published last. The break in each case fails: a lookup that errors
ends the step instead of reading as "nothing there", a failed upload never reaches the
publish, a draft missing either asset is left a draft instead of going public, and a failed
create fails the step. The block is also held to not asking `gh release view` at all, since
that lookup is what hid the draft.

Publishing a draft is the one-way door, so the step does not take the upload's exit status
for the assets: before `--draft=false` it reads the draft's own assets from the same list
and fails unless both `mcp-installer-pack.tar.gz` and `SHA256SUMS` are named. A draft left
by a run that stopped between its create and its uploads holds only the files that arrived,
and publishing it would put the pack on the release page with no checksum beside it.

    python3 Tools/test_release_publish.py

Stdlib plus PyYAML to read the workflow, and `bash` to run the block; the tests skip when
either is missing rather than failing for the wrong reason.
"""

import importlib.util
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
STEP = "Create GitHub release"
HAVE_YAML = importlib.util.find_spec("yaml") is not None
HAVE_BASH = shutil.which("bash") is not None

TAG = "v1.2.3"
VERSION = TAG[1:]
ASSETS = f"dist/v{VERSION}"
ARCHIVE_NAME = "mcp-installer-pack.tar.gz"
SUMS_NAME = "SHA256SUMS"
ARCHIVE = f"{ASSETS}/{ARCHIVE_NAME}"
SUMS = f"{ASSETS}/{SUMS_NAME}"
# What the guard must find on the draft before it publishes it.
BOTH_ASSETS = f"{ARCHIVE_NAME}\n{SUMS_NAME}\n"

CREATED = (
    f"release create {TAG} --title {TAG} --notes-file release_notes.md {ARCHIVE} {SUMS}"
)
EDITED = f"release edit {TAG} --notes-file release_notes.md"
UPLOADED = f"release upload {TAG} --clobber {ARCHIVE} {SUMS}"
PUBLISHED = f"release edit {TAG} --draft=false"

# Stands in for `gh`: it logs the call it was given, answers the releases lookup and the
# guard's asset readback with the jq output the step asked for, and fails whichever command
# the scenario says failed.
GH = """#!/usr/bin/env bash
printf '%s\\n' "$*" >>"${GH_CALLS}"
case "$*" in
  api\\ *assets*)
    # The guard's readback. Held to the tag and to `draft`, or a missing asset could be
    # answered with a published release's list and the publish would go ahead.
    if [[ "$*" != *tag_name* || "$*" != *"${RELEASE_TAG}"* || "$*" != *draft* ]]; then
      echo "fake gh: the assets lookup is not the ${RELEASE_TAG} draft's: $*" >&2
      exit 3
    fi
    cat "${GH_ASSETS}"; exit "${GH_ASSETS_EXIT:-0}" ;;
  api\\ *)
    # A lookup that stopped filtering the list to the tag would still match the canned
    # lines, so the fake refuses it rather than passing the step every state.
    if [[ "$*" != *tag_name* || "$*" != *"${RELEASE_TAG}"* ]]; then
      echo "fake gh: the releases lookup is not filtered to ${RELEASE_TAG}: $*" >&2
      exit 3
    fi
    cat "${GH_LISTING}"; exit "${GH_LIST_EXIT:-0}" ;;
  "release upload"*) exit "${GH_UPLOAD_EXIT:-0}" ;;
  "release create"*) exit "${GH_CREATE_EXIT:-0}" ;;
esac
exit 0
"""


def step_script():
    """The publish step's `run:` block, as the workflow ships it."""
    import yaml

    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    for job in data["jobs"].values():
        for step in job.get("steps", []):
            if step.get("name") == STEP:
                return step["run"]
    raise AssertionError(f"{WORKFLOW.name} has no step named {STEP!r}")


@unittest.skipUnless(HAVE_YAML, "PyYAML is not installed, so the step cannot be read")
@unittest.skipUnless(HAVE_BASH, "bash is not installed, so the step cannot be run")
class PublishStep(unittest.TestCase):
    def setUp(self):
        self.work = pathlib.Path(tempfile.mkdtemp(prefix="release-publish."))
        self.addCleanup(shutil.rmtree, self.work, True)

        self.script = self.work / "step.sh"
        self.script.write_text(step_script(), encoding="utf-8")

        (self.work / "release_notes.md").write_text("notes\n", encoding="utf-8")
        (self.work / "dist" / f"v{VERSION}").mkdir(parents=True)
        for asset in (ARCHIVE, SUMS):
            (self.work / asset).write_text("asset\n", encoding="utf-8")

        self.bin = self.work / "bin"
        self.bin.mkdir()
        write = self.bin / "gh"
        write.write_text(GH, encoding="utf-8")
        write.chmod(0o755)

        self.listing = self.work / "releases.txt"
        self.assets = self.work / "assets.txt"
        self.log = self.work / "calls.log"

    def run_step(self, listing="", assets=None, **knobs):
        """Run the step with `listing` as the lookup's answer, and return its calls.

        `listing` is the step's own jq output, one `true`/`false` per matching release, so
        the scenarios are the states the tag can be in rather than raw API JSON. `assets`
        is the guard's answer, one asset name per line, and defaults to the two the release
        ships. The knobs are `GH_LIST_EXIT`, `GH_ASSETS_EXIT`, `GH_UPLOAD_EXIT` and
        `GH_CREATE_EXIT`.
        """
        self.listing.write_text(listing, encoding="utf-8")
        self.assets.write_text(
            BOTH_ASSETS if assets is None else assets, encoding="utf-8"
        )
        self.log.write_text("", encoding="utf-8")
        env = {
            "PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}",
            "HOME": str(self.work),
            "GH_CALLS": str(self.log),
            "GH_LISTING": str(self.listing),
            "GH_ASSETS": str(self.assets),
            "RELEASE_TAG": TAG,
            "VERSION": VERSION,
            "GITHUB_REPOSITORY": "owner/repo",
        }
        env.update(knobs)
        proc = subprocess.run(
            ["bash", "-eo", "pipefail", str(self.script)],
            cwd=self.work,
            env=env,
            capture_output=True,
            encoding="utf-8",
            text=True,
        )
        return proc, self.log.read_text(encoding="utf-8").splitlines()

    def release_calls(self, calls):
        return [call for call in calls if call.startswith("release ")]

    def asset_lookups(self, calls):
        return [
            call
            for call in calls
            if call.startswith("api ") and "assets" in call
        ]

    def test_no_release_creates_one(self):
        proc, calls = self.run_step("")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.release_calls(calls), [CREATED])

    def test_a_published_release_is_updated_and_left_published(self):
        proc, calls = self.run_step("false\n")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.release_calls(calls), [EDITED, UPLOADED])
        self.assertNotIn(PUBLISHED, calls)
        # Nothing is being published, so nothing waits on an asset list.
        self.assertEqual(self.asset_lookups(calls), [])

    def test_a_leftover_draft_is_found_updated_and_published_last(self):
        proc, calls = self.run_step("true\n")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.release_calls(calls), [EDITED, UPLOADED, PUBLISHED])
        # Both assets are read back between the upload and the flip to published.
        lookups = self.asset_lookups(calls)
        self.assertEqual(len(lookups), 1)
        self.assertLess(calls.index(UPLOADED), calls.index(lookups[0]))
        self.assertLess(calls.index(lookups[0]), calls.index(PUBLISHED))

    def test_a_draft_missing_an_asset_is_left_unpublished(self):
        """Either asset alone is a release page the checksum check cannot use."""
        for missing, remaining in (
            (ARCHIVE_NAME, f"{SUMS_NAME}\n"),
            (SUMS_NAME, f"{ARCHIVE_NAME}\n"),
        ):
            with self.subTest(missing=missing):
                proc, calls = self.run_step("true\n", assets=remaining)
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual(self.release_calls(calls), [EDITED, UPLOADED])
                self.assertNotIn(PUBLISHED, calls)
                self.assertIn(
                    f"Draft {TAG} has no {missing}; leaving it unpublished", proc.stderr
                )

    def test_a_draft_with_no_assets_is_left_unpublished(self):
        proc, calls = self.run_step("true\n", assets="")
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn(PUBLISHED, calls)
        self.assertIn(f"Draft {TAG} has no {ARCHIVE_NAME}", proc.stderr)

    def test_a_failed_assets_lookup_never_publishes_the_draft(self):
        proc, calls = self.run_step("true\n", GH_ASSETS_EXIT="1")
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn(PUBLISHED, calls)
        self.assertIn(f"Could not list the assets of the draft {TAG}", proc.stderr)

    def test_a_published_release_outranks_a_draft_with_the_same_tag(self):
        proc, calls = self.run_step("true\nfalse\n")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.release_calls(calls), [EDITED, UPLOADED])
        self.assertNotIn(PUBLISHED, calls)

    def test_a_failed_lookup_fails_the_step_instead_of_creating(self):
        proc, calls = self.run_step("", GH_LIST_EXIT="1")
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(self.release_calls(calls), [])
        self.assertIn(f"Could not list the releases for {TAG}", proc.stderr)

    def test_a_failed_upload_never_publishes_the_draft(self):
        proc, calls = self.run_step("true\n", GH_UPLOAD_EXIT="1")
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(self.release_calls(calls), [EDITED, UPLOADED])

    def test_a_failed_create_fails_the_step(self):
        proc, _ = self.run_step("", GH_CREATE_EXIT="1")
        self.assertNotEqual(proc.returncode, 0)


@unittest.skipUnless(HAVE_YAML, "PyYAML is not installed, so the step cannot be read")
class Lookup(unittest.TestCase):
    def test_the_step_does_not_ask_gh_release_view(self):
        """The by-tag lookup is the one that cannot see a draft, so it must not decide this.

        The comment above the lookup names the command it replaced, so only the commands
        are read: a line kept for the reader is not a call.
        """
        commands = [
            line.strip()
            for line in step_script().splitlines()
            if not line.strip().startswith("#")
        ]
        for command in commands:
            self.assertNotIn("gh release view", command)
            self.assertNotIn("/releases/tags/", command)

    def test_the_step_lists_releases_rather_than_one_by_tag(self):
        self.assertIn("/releases?per_page=", step_script())

    def test_the_lookup_filters_the_list_to_the_release_tag(self):
        """An unfiltered list would let another tag's release decide this one's path."""
        self.assertIn(r'select(.tag_name == \"${RELEASE_TAG}\")', step_script())

    def test_the_assets_are_read_from_the_draft_alone(self):
        """Another release's assets, or a published one's, must not satisfy the guard."""
        script = step_script()
        self.assertIn(".assets[].name", script)
        self.assertIn(r"and .draft)", script)


if __name__ == "__main__":
    unittest.main()
