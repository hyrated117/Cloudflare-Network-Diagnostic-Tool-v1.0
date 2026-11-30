# Encrypted backup — handoff/, 2026-11-30

`handoff-2026-11-30.tar.xz.enc` is the gitignored `handoff/` directory as it stood when the
tooling changelog was split into `LOG.md`: the five PR descriptions, the runbook, the rollback
procedure, the change log and the ten gate/stack scripts — 13 files, 50,880 bytes of xz.

It is encrypted because this repository is public and `handoff/` is gitignored exactly so that
material never ships. AES-256-CBC, PBKDF2, 600,000 iterations, salted. The passphrase is not in
this repository; it was given in the chat that created this branch.

| | sha256 |
| --- | --- |
| ciphertext (this file) | `27ef8563fad018acc5fe05e79193aee5ca575922acd4e6d971a1f18b2b9bfd48` |
| plaintext once decrypted | `ff28f0de94868a3876595d1711c22ab8fafc44fee3363a43c49f9e547b49bad2` |

## Restore

```
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 \
  -in handoff-2026-11-30.tar.xz.enc -out handoff-2026-11-30.tar.xz -pass stdin
sha256sum handoff-2026-11-30.tar.xz          # ff28f0de…b49bad2
tar -xJf handoff-2026-11-30.tar.xz           # writes handoff/ and MANIFEST.sha256
cd handoff && sha256sum -c ../MANIFEST.sha256  # 13 files, all OK
```

`MANIFEST.sha256` travels inside the archive, so the restored tree checks itself file by file.
Inside a clone of the repository, `bash handoff/preflight.sh` then ends
`PRE-FLIGHT: PASS (4/4, 1 skipped)` on a machine with shellcheck 0.11.0 and no `gh`.

## Check without the passphrase

The ciphertext digest above is enough to know this copy is intact:
`sha256sum handoff-2026-11-30.tar.xz.enc`.
