#!/usr/bin/env python3
"""Fail when the host's `openssl enc` does not produce the archive's ciphertext.

The backup archive is encrypted with

    openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -md sha256 -salt -pass stdin

macOS's `openssl` is LibreSSL, which does not default to SHA-256 for the
key-derivation digest; `-md sha256` is named for that reason. Whether LibreSSL
accepts `-pbkdf2 -iter 600000 -md sha256` at all, and derives the key OpenSSL 3
derives, is a property of the real binary that no fake can settle. A fixed
passphrase, salt and plaintext turn it into a test vector: the ciphertext below
was produced by OpenSSL 3.0.13, so a binary that reproduces these bytes has
derived the same key with the same algorithm.

LibreSSL writes the `Salted__` and salt header even when `-S` names the salt,
where OpenSSL 3 writes only the ciphertext; the check skips that header and
compares the bytes after it, which is the key derivation itself. LibreSSL 3.3.6
on `macos-latest` was measured doing this, and produced the same ciphertext.

`--expect-libressl` also requires `openssl version` to name LibreSSL. The macOS
job passes it, so a runner that stopped shipping LibreSSL fails instead of
passing on an OpenSSL that says nothing about macOS's own binary.

It needs no network, no repository files and no passphrase from the archive.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PASSPHRASE = b"handoff-backup-vector\n"
SALT = "0001020304050607"
PLAINTEXT = b"handoff backup key derivation vector\n"
# openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -md sha256 -S 0001020304050607,
# with the passphrase above, under OpenSSL 3.0.13.
CIPHERTEXT = bytes.fromhex(
    "112ab5e76381333447171b4464da41dd"
    "89e07c6404f96c001f956c21d5307eaf"
    "1216db0fdaaf05fc93d9472f3250c8df"
)
FLAGS = [
    "enc",
    "-aes-256-cbc",
    "-pbkdf2",
    "-iter",
    "600000",
    "-md",
    "sha256",
    "-S",
    SALT,
    "-pass",
    "stdin",
]


def fail(message):
    print(f"problem: {message}", file=sys.stderr)
    return 1


def run(openssl, arguments, stdin=None):
    return subprocess.run(
        [openssl, *arguments],
        input=stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def openssl_version(openssl):
    result = run(openssl, ["version"])
    text = (result.stdout + result.stderr).decode("utf-8", "replace").strip()
    if result.returncode != 0:
        raise SystemExit(f"problem: {openssl} version exited {result.returncode}: {text}")
    return text or "an unnamed openssl"


def describe(result):
    return (result.stderr or result.stdout).decode("utf-8", "replace").strip()


def main():
    parser = argparse.ArgumentParser(
        description="Check the key-derivation test vector with this host's openssl."
    )
    parser.add_argument(
        "--expect-libressl",
        action="store_true",
        help="fail unless openssl reports itself as LibreSSL, as macOS's does",
    )
    parser.add_argument(
        "--openssl",
        metavar="PATH",
        help="binary to test instead of the first openssl on PATH",
    )
    arguments = parser.parse_args()

    openssl = arguments.openssl or shutil.which("openssl")
    if not openssl:
        return fail("openssl is not installed, so the key-derivation vector cannot run")

    reported = openssl_version(openssl)
    if arguments.expect_libressl and "libressl" not in reported.lower():
        return fail(
            f"{reported} is not LibreSSL, so the binary macOS ships went untested; "
            "the job exists to check the system LibreSSL, not another openssl"
        )

    with tempfile.TemporaryDirectory() as work:
        plaintext = Path(work) / "plaintext"
        ciphertext = Path(work) / "ciphertext"
        recovered = Path(work) / "recovered"
        plaintext.write_bytes(PLAINTEXT)

        result = run(
            openssl,
            [*FLAGS, "-in", str(plaintext), "-out", str(ciphertext)],
            PASSPHRASE,
        )
        if result.returncode != 0:
            return fail(
                f"{reported} refused -pbkdf2 -iter 600000 -md sha256: "
                f"{describe(result)}"
            )

        produced = ciphertext.read_bytes()
        payload = produced
        if produced.startswith(b"Salted__"):
            salt = produced[8:16]
            if salt.hex() != SALT:
                return fail(
                    f"{reported} wrote a Salted__ header for salt {salt.hex()}, not {SALT}"
                )
            payload = produced[16:]
        if payload != CIPHERTEXT:
            return fail(
                f"{reported} derived a different key: expected "
                f"{CIPHERTEXT.hex()}, got {payload.hex()}"
            )

        result = run(
            openssl,
            ["enc", "-d", *FLAGS[1:], "-in", str(ciphertext), "-out", str(recovered)],
            PASSPHRASE,
        )
        if result.returncode != 0:
            return fail(f"{reported} could not decrypt its own ciphertext: {describe(result)}")
        if recovered.read_bytes() != PLAINTEXT:
            return fail(f"{reported} decrypted the vector to different plaintext")

    header = " with the Salted__ header" if produced.startswith(b"Salted__") else ""
    print(f"ok  {reported} encrypts the vector to the recorded ciphertext{header}")
    print(f"ok  {reported} decrypts it back to the same plaintext")
    if arguments.expect_libressl:
        print("ok  the binary is the system LibreSSL, not another openssl")
    return 0


if __name__ == "__main__":
    sys.exit(main())
