# Encrypted backup — handoff/, 2026-11-30

`handoff-2026-11-30.tar.xz.enc` and `handoff-2026-11-30.tar.xz.enc4` are two ciphertexts of the
gitignored `handoff/` directory as rebuilt on 2026-11-30, after its backup policy was written: the
five PR descriptions, the runbook, the rollback procedure, the tooling change log and the ten
gate/stack scripts — 13 files, 51,732 bytes of xz.

They are encrypted because this repository is public and `handoff/` is gitignored exactly so that
material never ships. AES-256-CBC, PBKDF2, 600,000 iterations, salted.

- `…tar.xz.enc` — its passphrase **was exchanged in the chat that created this branch, so treat it
  as disclosed**. It still protects against a leak of this repository alone.
- `…tar.xz.enc4` — its passphrase was generated on the machine and never written into this
  repository, a commit or the chat. Only the owner holds it.

| | sha256 |
| --- | --- |
| ciphertext `…tar.xz.enc` | `e83472747d23b716ef1853ef1f395bc8ec7912273dd9930f9fc9d0ec9cc7dcf0` |
| ciphertext `…tar.xz.enc4` | `64bee651a9fdc3fea76d7dd197a56da608cc2ca22c046e4700ef1647a6213d6a` |
| plaintext once decrypted | `cf76e00c08dc5b525972a2d13b93dbe5d4b6209c1df47bbe274944bff00046ff` |

## Restore

```
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 \
  -in handoff-2026-11-30.tar.xz.enc -out handoff-2026-11-30.tar.xz -pass stdin
sha256sum handoff-2026-11-30.tar.xz          # cf76e00c…f00046ff
tar -xJf handoff-2026-11-30.tar.xz           # writes handoff/ and MANIFEST.sha256
cd handoff && sha256sum -c ../MANIFEST.sha256  # 13 files, all OK
```

Swap in `…tar.xz.enc4` and its passphrase for the other copy; the rest is identical.
`MANIFEST.sha256` travels inside the archive, so the restored tree checks itself file by file.

## Check without the passphrase

The ciphertext digests above, and the `.sha256` file beside each one, are enough to know a copy is
intact: `sha256sum -c handoff-2026-11-30.tar.xz.enc.sha256`.
