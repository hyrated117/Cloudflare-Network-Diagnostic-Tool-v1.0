# Encrypted backup — handoff/, 2026-11-30

`handoff-2026-11-30.tar.xz.enc` is the gitignored `handoff/` directory as it stood when the
tooling changelog was split into `LOG.md`: the five PR descriptions, the runbook, the rollback
procedure, the change log and the ten gate/stack scripts — 13 files, 50,880 bytes of xz.

It is encrypted because this repository is public and `handoff/` is gitignored exactly so that
material never ships. AES-256-CBC, PBKDF2, 600,000 iterations, salted.

There are two ciphertexts of the same plaintext, under different passphrases:

- `handoff-2026-11-30.tar.xz.enc` — its passphrase **was exchanged in the chat that created this
  branch, so treat it as disclosed** to anyone who can read that conversation. It still protects
  against a leak of this repository alone.
- `handoff-2026-11-30.tar.xz.enc4` — its passphrase was generated on the machine and never
  written into this repository, a commit, or the chat. Only the owner holds it; without it this
  ciphertext cannot be opened.

| | sha256 |
| --- | --- |
| ciphertext (this file) | `27ef8563fad018acc5fe05e79193aee5ca575922acd4e6d971a1f18b2b9bfd48` |
| plaintext once decrypted | `ff28f0de94868a3876595d1711c22ab8fafc44fee3363a43c49f9e547b49bad2` |
| `…tar.xz.enc4` (owner's passphrase) | `2f81062cff7c730f26ce2e1dee9dd2468fa8c45133b31cfabd346e8ab4219e01` |

## Restore

```
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 \
  -in handoff-2026-11-30.tar.xz.enc -out handoff-2026-11-30.tar.xz -pass stdin
  # or swap in handoff-2026-11-30.tar.xz.enc4 and its passphrase; same commands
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
