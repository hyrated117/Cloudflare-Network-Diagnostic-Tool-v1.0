#!/usr/bin/env python3
"""Self-test for the rules in Tools/check-actionlint-image.py, offline and both ways.

The image check needs the network, so its one fragile half — trusting what a registry
sends — is pinned here instead: a pin is found only on a real `uses:` line and only with
a 64-hex digest, two different pins are refused while one pin repeated in two files is
not, the `linux/amd64` entry is taken from an index that also carries buildx
attestations under `unknown`, a layer whose bytes do not hash to its digest is refused,
and extraction keeps only the two programs, refusing a path that escapes the directory
and refusing two layers that disagree. The retries are pinned here too, since they only
earn their keep on a bad day: a transient status or a dropped connection is tried again
with a doubling pause, a definite answer like 404 is not, the attempts are bounded and
the last failure comes back unchanged, and `fetch` is wired to all of that rather than
around it. The window itself is pinned too, both ends: the shed that turned `lint` red
outlasted the six seconds three attempts from two seconds covered, so the pauses must add
up to more than that and still not hold the job. `Validate` runs this as
`Self-test the image check`; the image itself is a 25 MiB download, so it stays out of CI.

    python3 Tools/test_check_actionlint_image.py

Stdlib only.
"""

import hashlib
import importlib.util
import io
import pathlib
import stat
import tarfile
import tempfile
import unittest
import urllib.error
from unittest import mock

TOOL = pathlib.Path(__file__).resolve().parent / "check-actionlint-image.py"
SPEC = importlib.util.spec_from_file_location("check_actionlint_image", TOOL)
check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check)

DIGEST = "d" * 64


def layer(files, mode=0o755):
    """One gzipped layer tarball holding the given name → bytes entries."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, payload in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            info.mode = mode
            archive.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


class Parsing(unittest.TestCase):
    def test_finds_the_pin_and_its_digest(self):
        found = check.docker_references(
            "      - uses: docker://rhysd/actionlint@sha256:" + DIGEST + "\n"
        )
        self.assertEqual(found, [("rhysd/actionlint", "sha256:" + DIGEST)])

    def test_commented_out_pin_is_ignored(self):
        found = check.docker_references(
            "#      - uses: docker://rhysd/actionlint@sha256:" + DIGEST + "\n"
            "      - uses: docker://rhysd/actionlint@sha256:" + DIGEST + "\n"
        )
        self.assertEqual(found, [("rhysd/actionlint", "sha256:" + DIGEST)])

    def test_tag_only_reference_is_refused(self):
        with self.assertRaisesRegex(LookupError, "is not docker://image@sha256"):
            check.docker_references("      - uses: docker://rhysd/actionlint:1.7.12\n")

    def test_short_digest_is_refused(self):
        with self.assertRaisesRegex(LookupError, "is not docker://image@sha256"):
            check.docker_references("      - uses: docker://rhysd/actionlint@sha256:abc\n")

    def test_action_pins_are_not_mistaken_for_images(self):
        self.assertEqual(
            check.docker_references("      - uses: actions/checkout@" + "a" * 40 + "\n"),
            [],
        )


class PinnedImage(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = pathlib.Path(self.temporary.name)

    def test_one_pin_is_returned(self):
        (self.directory / "ci.yml").write_text(
            "- uses: docker://rhysd/actionlint@sha256:" + DIGEST + "\n", encoding="utf-8"
        )
        self.assertEqual(
            check.pinned_image(self.directory), ("rhysd/actionlint", "sha256:" + DIGEST)
        )

    def test_the_same_pin_in_two_files_is_one_pin(self):
        for name in ("ci.yml", "extra.yaml"):
            (self.directory / name).write_text(
                "- uses: docker://rhysd/actionlint@sha256:" + DIGEST + "\n",
                encoding="utf-8",
            )
        self.assertEqual(
            check.pinned_image(self.directory), ("rhysd/actionlint", "sha256:" + DIGEST)
        )

    def test_no_pin_fails(self):
        (self.directory / "ci.yml").write_text("- uses: actions/checkout@" + "a" * 40 + "\n")
        with self.assertRaisesRegex(LookupError, "no docker://"):
            check.pinned_image(self.directory)

    def test_two_different_pins_fail_and_name_both(self):
        (self.directory / "ci.yml").write_text(
            "- uses: docker://rhysd/actionlint@sha256:" + DIGEST + "\n"
            "- uses: docker://example/tool@sha256:" + "e" * 64 + "\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(LookupError, "more than one image"):
            check.pinned_image(self.directory)


class Platform(unittest.TestCase):
    def test_amd64_manifest_is_selected_and_attestations_skipped(self):
        index = {
            "manifests": [
                {"platform": {"os": "unknown", "architecture": "unknown"}, "digest": "sha256:aa"},
                {"platform": {"os": "linux", "architecture": "arm64"}, "digest": "sha256:bb"},
                {"platform": {"os": "linux", "architecture": "amd64"}, "digest": "sha256:cc"},
            ]
        }
        self.assertEqual(check.select_platform(index), {"platform": {"os": "linux", "architecture": "amd64"}, "digest": "sha256:cc"})

    def test_missing_platform_fails(self):
        with self.assertRaisesRegex(LookupError, "no linux/amd64 manifest"):
            check.select_platform({"manifests": [{"platform": {"os": "linux", "architecture": "arm64"}}]})


class Digests(unittest.TestCase):
    def test_matching_digest_is_returned(self):
        data = b"layer bytes"
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        self.assertIs(check.verify_digest(data, digest), data)

    def test_mismatched_digest_fails(self):
        with self.assertRaisesRegex(LookupError, "hashes to"):
            check.verify_digest(b"layer bytes", "sha256:" + "f" * 64)


class Extraction(unittest.TestCase):
    def test_both_programs_come_out_of_their_layers(self):
        layers = [
            layer({"usr/local/bin/actionlint": b"actionlint"}),
            layer({"usr/local/bin/shellcheck": b"shellcheck"}),
            layer({"etc/alpine-release": b"3.22"}),
        ]
        self.assertEqual(
            check.extract_programs(layers),
            {"actionlint": b"actionlint", "shellcheck": b"shellcheck"},
        )

    def test_other_files_are_ignored(self):
        found = check.extract_programs(
            [
                layer(
                    {
                        "usr/local/bin/actionlint.bak": b"backup",
                        "usr/local/bin/actionlint": b"actionlint",
                    }
                )
            ],
            programs=("actionlint",),
        )
        self.assertEqual(found, {"actionlint": b"actionlint"})

    def test_path_that_escapes_the_directory_is_refused(self):
        with self.assertRaisesRegex(LookupError, "refusing the layer's path"):
            check.extract_programs([layer({"../../bin/actionlint": b"x"})])

    def test_two_layers_that_disagree_are_refused(self):
        with self.assertRaisesRegex(LookupError, "two layers disagree"):
            check.extract_programs(
                [layer({"a/actionlint": b"one"}), layer({"b/actionlint": b"two"})]
            )

    def test_missing_program_fails(self):
        with self.assertRaisesRegex(LookupError, "contains no shellcheck"):
            check.extract_programs([layer({"usr/local/bin/actionlint": b"x"})])


class Versions(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = pathlib.Path(self.temporary.name)

    def script(self, name, body):
        path = self.directory / name
        path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return path

    def test_actionlint_version_is_its_first_line(self):
        binary = self.script("actionlint", 'echo 1.7.12; echo "built with go1.26.1"')
        self.assertEqual(check.version_of(binary, {"PATH": "/usr/bin:/bin"}), "1.7.12")

    def test_shellcheck_version_is_the_version_line(self):
        binary = self.script("shellcheck", 'echo "ShellCheck - shell script analysis tool"; echo "version: 0.11.0"')
        self.assertEqual(check.shellcheck_version(binary, {"PATH": "/usr/bin:/bin"}), "0.11.0")

    def test_unknown_shellcheck_is_named(self):
        binary = self.script("shellcheck", "exit 0")
        self.assertEqual(check.shellcheck_version(binary, {"PATH": "/usr/bin:/bin"}), "unknown")


def http_error(code):
    return urllib.error.HTTPError("https://registry-1.docker.io/v2/", code, "error", {}, None)


def connection_error(reason="connection refused"):
    return urllib.error.URLError(OSError(reason))


class Retries(unittest.TestCase):
    """A registry that fails once is asked again; one that answers plainly is believed."""

    def setUp(self):
        self.calls = 0
        self.slept = []
        self.addCleanup(mock.patch.stopall)

    def then(self, errors, value=b"body"):
        """An action that raises each of `errors` in turn, then returns `value`."""
        queue = list(errors)

        def action():
            self.calls += 1
            if queue:
                raise queue.pop(0)
            return value

        return action

    def run_retries(self, action, **kwargs):
        return check.with_retries(action, sleep=self.slept.append, **kwargs)

    def test_a_transient_status_is_retried(self):
        self.assertEqual(self.run_retries(self.then([http_error(503)])), b"body")
        self.assertEqual(self.calls, 2)
        self.assertEqual(self.slept, [check.RETRY_DELAY])

    def test_the_rate_limit_and_the_shedding_400_are_retried(self):
        for code in (400, 429):
            with self.subTest(code=code):
                self.calls, self.slept = 0, []
                self.assertEqual(self.run_retries(self.then([http_error(code)])), b"body")
                self.assertEqual(self.calls, 2, code)

    def test_a_plain_answer_is_not_retried(self):
        for code in (401, 403, 404, 416):
            with self.subTest(code=code):
                self.calls, self.slept = 0, []
                with self.assertRaises(urllib.error.HTTPError):
                    self.run_retries(self.then([http_error(code)]))
                self.assertEqual(self.calls, 1, code)
                self.assertEqual(self.slept, [], code)

    def test_a_dropped_connection_is_retried(self):
        self.assertEqual(self.run_retries(self.then([connection_error()])), b"body")
        self.assertEqual(self.calls, 2)

    def test_a_timeout_is_retried(self):
        self.assertEqual(self.run_retries(self.then([TimeoutError("timed out")])), b"body")
        self.assertEqual(self.calls, 2)

    def test_a_body_that_does_not_parse_is_not_retried(self):
        with self.assertRaises(ValueError):
            self.run_retries(self.then([ValueError("not JSON")]))
        self.assertEqual(self.calls, 1)

    def test_the_attempts_are_bounded_and_the_pause_doubles(self):
        error = http_error(503)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.run_retries(self.then([error] * (check.ATTEMPTS + 1)))
        self.assertIs(caught.exception, error)
        self.assertEqual(self.calls, check.ATTEMPTS)
        self.assertEqual(
            self.slept, [check.RETRY_DELAY * 2**n for n in range(check.ATTEMPTS - 1)]
        )

    def test_the_pauses_outlast_the_shedding_window_that_failed_lint(self):
        """The 400 that turned `lint` red came back on every attempt of six seconds."""
        pauses = [check.RETRY_DELAY * 2**n for n in range(check.ATTEMPTS - 1)]
        self.assertGreaterEqual(sum(pauses), 60, pauses)
        self.assertLessEqual(sum(pauses), 120, pauses)

    def test_one_attempt_asks_once(self):
        with self.assertRaises(urllib.error.HTTPError):
            self.run_retries(self.then([http_error(503)]), attempts=1)
        self.assertEqual(self.calls, 1)
        self.assertEqual(self.slept, [])

    def test_fetch_goes_through_the_retries(self):
        responses = [http_error(400), http_error(502)]
        asked = []

        class Body:
            def __init__(self, payload):
                self.payload = payload

            def read(self):
                return self.payload

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def urlopen(request, timeout=None):
            asked.append(request.full_url)
            if responses:
                raise responses.pop(0)
            return Body(b'{"token": "ok"}')

        mock.patch.object(check.urllib.request, "urlopen", urlopen).start()
        mock.patch.object(check.time, "sleep", lambda seconds: None).start()
        self.assertEqual(check.fetch("https://registry-1.docker.io/v2/x", "t"), b'{"token": "ok"}')
        self.assertEqual(len(asked), 3)
        self.assertEqual(check.token_for("rhysd/actionlint"), "ok")


if __name__ == "__main__":
    unittest.main()
