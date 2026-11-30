# Hand-off backup — ciphertext copies (2026-11-30)

Ciphertext only: the 53,320-byte plaintext archive stays in the workspace, because this repository
is public and `handoff/` is gitignored.

| file | bytes | sha256 |
| --- | --- | --- |
| `handoff-2026-11-30.tar.xz.enc` | 53344 | `9ddafb97bc5dd3ff731cf608b7f6e9e8c36d3bea54832b21553bf103d7b54f20` |
| `handoff-2026-11-30.tar.xz.enc4` | 53344 | `54d21f15a625ad9646c173bfb39e4dc85c1d3d6c50ee7a593947eb5fd0237c85` |

Both hold the same archive — 14 files with `MANIFEST.sha256` at the archive root — under
AES-256-CBC with PBKDF2 at 600,000 iterations and salt. `handoff/make-backup.sh` rebuilds them
locally and proves the restore before printing these values; publishing them here is manual, so
this copy is current only until the archive is rebuilt again.

Restore either file:

```
sha256sum -c handoff-2026-11-30.tar.xz.enc.sha256            # says OK
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 \
  -in handoff-2026-11-30.tar.xz.enc -out handoff-2026-11-30.tar.xz -pass stdin
tar -xJf handoff-2026-11-30.tar.xz
cd handoff && sha256sum -c ../MANIFEST.sha256                # 14 files, all OK
```

Passphrases: `enc`'s was exchanged in the chat that created these copies, so treat it as disclosed;
`enc4`'s exists only in the owner's mode-600 file and in no commit or message.
