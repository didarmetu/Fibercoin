# Fibercoin PQ optional offline tools — release candidate

Optional encrypted ML-DSA-44 key storage and backup/recovery tooling for macOS
and Linux. This folder is self-contained: it does not import regtest tooling,
load a native PQ library, connect to a node, or construct/sign FBC transactions.

**These keys do not control FBC. Their fingerprints/public keys are not FBC
addresses. Existing coins receive no on-chain PQ protection from this tool.**
It is not a wallet.dat backup tool or a production custody release. The native
PQ features elsewhere in post-quantum remain separate regtest experiments.

## Install and test

Use a Python virtual environment (Python 3.11+). From the repository root:

```bash
python3 -m venv .venv-pq-tools
source .venv-pq-tools/bin/activate
python3 -m pip install -r contrib/pq-tools/requirements.txt
python3 -m unittest discover -s contrib/pq-tools -p 'test_*.py' -v
```

An existing compatible virtual environment, including .venv-pq, can be used
instead. No daemon rebuild, node shutdown, wallet migration or network activation
is needed. Dependency installation needs internet; vault operations run locally.
The dependency must have an ML-DSA-capable backend. Do not install into the
system interpreter merely for this tool.

## Create and back up

Choose a trusted private directory. Do not put the vault inside your Git checkout.
The example uses a new private directory and valueless keys:

```bash
mkdir -m 700 "$HOME/Fibercoin-PQ-Keys"
python3 contrib/pq-tools/pqvault.py new --vault "$HOME/Fibercoin-PQ-Keys/key.json"
python3 contrib/pq-tools/pqvault.py backup --vault "$HOME/Fibercoin-PQ-Keys/key.json" --out "$HOME/Fibercoin-PQ-Keys/key.backup.json"
python3 contrib/pq-tools/pqvault.py verify-backup --backup "$HOME/Fibercoin-PQ-Keys/key.backup.json"
```

Passphrases are entered using a hidden interactive terminal prompt. New vaults
and passphrase changes require confirmation. There are no passphrase flags,
environment-variable options or piped-password input. Use a strong unique
passphrase, keep it separately, and retain more than one encrypted backup on
independent storage. The adjacent backup above demonstrates the command; it
is not sufficient protection against losing the device.

## Recover into a separate file

```bash
python3 contrib/pq-tools/pqvault.py restore --backup "$HOME/Fibercoin-PQ-Keys/key.backup.json" --out "$HOME/Fibercoin-PQ-Keys/key.restored.json"
python3 contrib/pq-tools/pqvault.py info --vault "$HOME/Fibercoin-PQ-Keys/key.restored.json"
```

Restore verifies authentication, derives the matching public key, performs a
local signing/verification check, and publishes a byte-exact encrypted copy.
Compare key_id with a separately recorded trusted fingerprint. Verification
proves this key can be recovered, not that it belongs to any blockchain account.
No plaintext seed or usable signature is exported by recovery checks.

## Export public metadata and change the passphrase

```bash
python3 contrib/pq-tools/pqvault.py export-public --vault "$HOME/Fibercoin-PQ-Keys/key.json" --out "$HOME/Fibercoin-PQ-Keys/key.public.json"
python3 contrib/pq-tools/pqvault.py rekey --vault "$HOME/Fibercoin-PQ-Keys/key.json" --out "$HOME/Fibercoin-PQ-Keys/key.new-password.json"
```

Rekey asks for the old passphrase, then the new passphrase twice. It preserves
the key identity and original file. It does not revoke old encrypted copies or
change their passwords. Keep required historical backups secure. A lost
passphrase has no recovery bypass. Public export authenticates before writing;
it is not a blockchain address, wallet backup, or enrollment transaction.

## Storage boundary

The independent format is fibercoin-pq-offline-keyvault-v1, scope
offline-key-storage-only. A 32-byte ML-DSA-44 seed is encrypted with AES-256-GCM.
The public key, SHA-256 key_id, algorithm/encoding and KDF/cipher metadata are
authenticated. Scrypt is fixed at N=65536, r=8, p=1 (about 64 MiB), with a fresh
16-byte salt; AES uses a fresh 12-byte nonce. The exact encoded file is bounded
to 8 KiB. Wrong passwords or tampering fail before a backup/restore is written.
Unknown formats and unbounded KDF parameters are refused before KDF execution.

Vault input must be an owned, regular file, mode 0600 or 0400, without symlinks
or hard links. New outputs are mode 0600 and use atomic create-if-absent;
existing files and symlinks are not overwritten. File/directory synchronization
is attempted, but complete power-loss fault testing and independent review
remain open. Keep parent directories trusted. Python cannot guarantee wiping
all copies of decrypted seeds/passwords from memory. Malware running as the
same user can compromise an unlocked vault. Windows file-safety support is not
implemented.

This format intentionally does not import regtest expanded-secret-key files or
wallet.dat. Future protocol adoption of these keys is not promised; native PQ
formats and migration remain separate research. Do not send coins to a key_id.

## Validation and release boundary

31 tests passed on Linux with cryptography 50.0.0, including actual terminal
prompts, no password echo, byte-exact recovery, authenticated metadata,
passphrase changes, fixed KDF limits, bad JSON, unsafe paths, no overwrite,
and operation with sockets/child-process creation blocked. Those 31 vault tests
also passed on the user's Mac with Python 3.15.2 and cryptography 48.0.1.
Linux/48.0.1 CI for source commit d25346f passed; the macOS/50.0.0 job was still
queued at the release-preparation check:
https://github.com/didarmetu/Fibercoin/actions/runs/48806566441 .

Seven additional release-builder tests pass locally, bringing this candidate
to 38 development tests. The standalone runtime bundle includes the original
31 vault tests; the seven builder tests stay in the development checkout. Its new packaging tests and documentation changes still require
Mac validation and a subsequent CI run; an earlier CI pass does not validate
later changes.

A separate CI workflow tests this folder on Linux/48.0.1 and macOS/50.0.0 without
building Fibercoin. It is enabled on the published branch. The existing
regtest workflow may also run on a branch push independently.

A public no-consensus-change package must contain only these tools and their
reviewed dependencies/docs, not an experimental daemon from post-quantum.
Installing optional tools does not certify the rest of the development branch
as a consensus-unchanged release. Preserve the historical pq-v1.0.0 tag; this
package assigns no new release tag and performs no public activation.

## Build a tools-only release candidate (development checkout only)

After reviewed changes are committed, export from an explicit commit:

```bash
mkdir -p /path/to/release-candidates
python3 contrib/pq-tools/build_release.py --ref FULL_COMMIT_ID --out /path/to/release-candidates/Fibercoin-PQ-optional-tools-candidate.zip
```

The builder reads only committed Git objects for six allowlisted source files:
the runtime, vault tests, README, requirements, release scope and repository
COPYING. It adds MANIFEST.json with the full source commit and per-file hashes,
and writes a ZIP plus SHA-256 sidecar. It never collects a directory, includes
untracked key files, or reads dirty native experiments. The builder and CI
workflow themselves are development tools and are not included in the runtime
bundle. Read release-scope documentation before distributing any candidate.

Local edits to allowlisted files are also excluded. Commit the intended tools
and docs first; exporting an older commit deliberately exports its older text.
Use new output names: existing ZIP/checksum files and symlinks are refused.
For the same commit and same Python/zlib toolchain the output bytes are
repeatable. Different compression library versions need not produce identical
ZIP bytes; the per-file manifest supports independent source comparison.

From the output directory, check transport integrity on macOS:

```bash
shasum -a 256 -c Fibercoin-PQ-optional-tools-candidate.zip.sha256
```

Checksums detect changed bytes; they do not authenticate the publisher. Compare
the source commit/manifest through a separately trusted channel. Publication,
release signing, dependency review and independent custody review remain open.
No Git tag, GitHub Release, installation or network activation is performed by
the builder. Do not publish the full post-quantum development tree as this bundle.
