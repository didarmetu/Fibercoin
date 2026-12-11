# Optional tooling release boundary

Confirmed user requirement: optional installation; public-network consensus
unchanged. First deliver encrypted offline keys and backup/recovery tools.

The deliverable is contrib/pq-tools, documentation and a separate CI workflow.
It contains no Fibercoin daemon/wallet binaries, script/consensus changes,
startup configuration, network calls, RPC clients, transaction construction,
transaction signing or fund-migration commands. Existing installed wallets/nodes
continue to use their current rules. It must not be advertised as protecting
existing FBC balances from quantum attacks.

The local recovery self-test uses a dedicated contextual ML-DSA signature that
is immediately verified and never exported. Its purpose is to prove usable key
recovery. Encrypted vault seed storage is separate from wallet.dat and the
regtest expanded-secret-key format. Exported public key metadata is not an
address. This candidate is not an independently audited key-custody release.

The post-quantum development branch still contains experimental native PQ
code. That branch as a whole must not be shipped as the no-consensus-change
public wallet. The optional-tools installer adds only new tooling/doc/CI files
and deliberately neither rewrites nor validates the daemon. Existing dirty
regtest/spork changes must not be accidentally staged with the tools.

Validation: 31 tests passed with cryptography 50.0.0 on Linux. Mac/48.0.1 and
Linux/macOS CI results remain pending. Native consensus source is outside this
package; no full daemon rebuild is required. Independent storage-format and
operational review remains necessary before broader release.

## Continuing TODO

| Work | State |
| --- | --- |
| Optional encrypted offline vault, public export, backup/restore/rekey | Implemented; local tests passed; Mac and CI pending |
| Clear no-consensus-change packaging boundary | Implemented; review before public distribution |
| Native regtest PQ sporks | Mac checks previously passed; checkpoint/Linux CI remain pending unless separately completed |
| Native wallet/GUI, remaining authorities and recovery | Separate experimental work |
| Adversarial hardening and independent review | Open |
| Native on-chain PQ compatibility, migration and activation | Separate research; no promise of unchanged-node support without proof |

Continue on post-quantum. Preserve existing tags, including the historical
pq-v1.0.0 regtest checkpoint. Do not silently move that tag or claim that its
older regtest contents are this standalone public tooling candidate.
