# Fibercoin PQ roadmap

Goal: make Fibercoin ownership and network authorization resistant to quantum
attacks, then develop a safe migration path for existing users.

Current scope: a tested private-regtest build, not a production-ready
quantum-resistant coin. Naming the edition Fibercoin PQ v1.0.0 does not change
that scope, activate PQ rules on public networks or migrate existing balances.
The base client's existing version banner is separate from the PQ edition tag.

## Shared source and checkpoints

Continue all work on `post-quantum`. Do not create a branch per milestone.
Keep historical checkpoint tags; do not move or overwrite released tags.

- `pq-regtest-stage4-validated`: saved stage-four recovery point.
- `pq-v1.0.0`: Fibercoin PQ v1.0.0 — Regtest Build, commit
  `2e20567c61fc2a9f72ea21fff7a9475f5590e163`.
- Stage-five Mac tests passed with the test-peer keepalive fix. The published
  commit passed Linux CI: https://github.com/didarmetu/Fibercoin/actions/runs/47209398863
- New work requires its own validation before the next checkpoint/tag. Passing
  an earlier build does not validate later changes.

## Completed foundation

| Milestone | Implemented and tested scope |
| --- | --- |
| 1: transfers | ML-DSA-44 protected outputs, transfer authorization, external key files, malformed-spend rejection |
| 2: staking | Protected coinstake/block signatures, retained stake-kernel checks, maturity and tip invalidation/reconsideration |
| 3: masternodes | Separate owner/operator delegation, registrations, pings, payment votes, authorization contexts and rotation |
| 4: transport/lifecycle | Actual localhost P2P relay, clean restart persistence, spent collateral, one-tip disconnect/reconsider recovery |
| 5: voting/quorum | Real fee-backed proposal/finalized-budget votes; seven operators; five-insufficient/six-sufficient SwiftTX votes; duplicates, wrong heights, conflicts, rotation and revocation |

These are private-regtest results on the Mac and Linux CI. Stage five uses an
experimental dynamic-current-eligibility policy: spending collateral or
rotating an operator can lower effective existing vote counts and revoke an
input lock. Production historical-membership and finality rules are not settled.
SwiftTX requests in that test still use legacy transaction signatures.
Superblock reward execution was not tested.

## Remaining plan and completion criteria

| Workstream | Next work | Required evidence before calling it complete |
| --- | --- | --- |
| Wallet integration | Encrypted external PQ key files first; then native key management, RPC/GUI address/spend/stake flows, explicit unlock lifecycle, backups and recovery | Wrong-pass/tamper rejection, protected signing, recovery on a fresh instance, operationally usable flows; independent wallet-format review |
| Remaining authority paths | Inventory and redesign sporks and every remaining legacy signature/authority mechanism; settle algorithm agility and parameters | Reviewed authorization inventory, explicit network/role separation, replay/rotation/revocation and recovery tests |
| Hardening and review | Malformed-message fuzzing, resource accounting/limits, crashes, partitions, deep competing branches and quorum conflict scenarios | Reproducible adversarial tests, performance budgets, corrected findings, independent cryptographic and consensus review |
| Migration design | Existing outputs and exposed public keys, staking/masternode transition, exchanges/explorers/wallet compatibility, legacy sunset and recovery rules | Written protocol/operational specification, compatibility test vectors, rehearsed migration and coordinated stakeholder plan |
| Public testnet and activation | Reviewed configuration, public testnet operations, activation/rollback policy and coordinated release | Extended public testnet evidence and reviewed activation decision; not merely a version tag or green CI |

The end is a reviewed, usable release with a defined security scope and a tested
migration/activation plan. Existing legacy outputs do not become protected
merely because nodes upgrade. No mainnet deployment or funds migration is
performed by this work.

## Current milestone: wallet integration, part 1

Encrypted external key files and local CLI workflows are implemented for private
regtest: new wallets, explicit legacy conversion, encrypted backup/restore,
passphrase changes into new files, and local signing for transfers, staking and
masternode roles. New CLI wallets are encrypted by default. The legacy API is
retained for existing valueless test fixtures and explicit conversion.

Encryption uses AES-256-GCM with authenticated public metadata and a fixed,
bounded scrypt policy (N=65536, r=8, p=1, 16-byte salt, 32-byte derived key).
Passphrases are entered through a hidden interactive terminal prompt, not
command-line arguments, environment variables or RPC. A new encrypted file
uses a fresh salt and nonce. Backup/restore authenticate before writing and
never replace an existing path. These files remain separate from wallet.dat.

Portable tests include an actual PTY CLI exercise and local encrypted-role
signing. The extended daemon test uses encrypted wallets, restores separate
files before spending and staking, and retains the existing signature/kernel,
maturity and tip-reorganization checks. The encrypted daemon run passed on the Mac: 49 portable tests, 12 native PQ tests, restored encrypted spending/staking and earlier regressions passed. Linux CI passed for commit c516e6c: https://github.com/didarmetu/Fibercoin/actions/runs/47247080587 . The packaging environment cannot run the
full legacy daemon.

This is not native wallet.dat/GUI integration, hardware-wallet support, a
password-recovery service or an independently audited wallet format. Weak or
lost passphrases, old plaintext files and older backups remain operator
responsibilities. Changing a passphrase does not invalidate an old backup.
Python cannot guarantee wiping every copy of decrypted secrets from memory.
Power-loss/crash durability and restoration across multiple software versions
require further tests and review.

## Wallet integration, part 2: native watch-only tracking

Implemented for private regtest: `pqwatch ADDRESS [status|import|rescan]` validates
PQ address checksums, persists the script in the native wallet watch-only store,
rescans from genesis on explicit request, and returns confirmed, unconfirmed and
immature balances with matching unspent outputs. Every output is explicitly
`spendable: false`: signing keys remain in encrypted external files. `import`
does not recover earlier payments; use `rescan` for restoration. Rescans hold
native wallet/chain locks and may take time. Status reports unspent outputs,
not a complete historical transaction ledger. More than 1,000 matching unspent
outputs fails explicitly rather than returning a partial balance.

CLI `watch --address ADDRESS [--rescan]` and `balance --address ADDRESS` send only
public information and require no signing library or passphrase. Native key
management, automatic coin selection, GUI sending and staking remain open.

Validation: commit c3d0b6a passed Mac checks and Linux CI:
https://github.com/didarmetu/Fibercoin/actions/runs/47551162154 .
The original funding wallet already knew the funding transaction, so its import
need not have a zero balance. Its corrected test checks tracking, balances,
spending and restart persistence, but does not alone prove recovery into a
fresh native wallet. An earlier governance count timeout remains unexplained;
a separate Mac rerun and Linux CI passed without weakening authorization.

## Wallet integration, part 3: fresh recovery and automatic sends

Implemented: local CLI `send` chooses up to 16 confirmed, mature, unlocked PQ
inputs, cross-checks each selected output against gettxout, signs every input
locally and returns protected change to the same PQ address. An explicit fixed
fee is preserved exactly. Small outputs/change below 10,000 satoshis are
rejected rather than silently increasing the fee. Selection uses largest-first
ordering; it is not a fee estimator or privacy optimizer. Broadcast requires
`--broadcast`; inputs are not reserved across concurrent processes.

The new two-node recovery test uses unrelated native wallets. It confirms old
receipts are absent before rescan, restores a separate encrypted key file,
rescans from genesis, receives a later payment, selects two inputs, signs and
confirms a payment with PQ change, verifies the legacy native signer cannot
sign it, and checks the fresh native wallet again after clean restart.

Packaging validation: 66 portable tests passed, including real ML-DSA signing
of multiple inputs, fee/change conservation, mutation rejection, locked and
immature exclusions, stale outputs, wrong passwords and input limits. Fresh-wallet daemon validation passed on the Mac and Linux CI at c0f4281:
https://github.com/didarmetu/Fibercoin/actions/runs/47554900048 . No native
signing-key storage, GUI, public-network activation or migration is included.


## Authority-path inventory

Completed source inventory at c0f4281: 193 pinned source/header files searched,
selected trust/admission/persistence paths traced, with reproducible hashes and
a read-only discovery tool. See post-quantum-authorities.md and
post-quantum-authority-evidence.json. Sporks and default-enabled P2P alerts are
separate legacy central authorities. Spork cache loading does not revalidate
signatures. Legacy user message proofs and merchant identity are also outside
the protected PQ paths. Static findings are not demonstrated exploits.

The next implementation contract is post-quantum-spork-design.md: explicit
regtest-only pinned authority, new contextual domain, canonical fields,
replay/epoch rules, no legacy fallback, validated persistence and real P2P
restart/rotation tests. This inventory does not implement PQ sporks or retire
alerts. Public network policy, native secret-key/GUI work, hardening/review,
migration and activation remain open. Continue on post-quantum and keep tags.

## Working rule

At each milestone: implement on `post-quantum`, run targeted and regression
tests, record exactly what passed and what remains open, then checkpoint/push
and inspect Linux CI. Never disable verification to make a test pass. Keep this
roadmap current rather than treating individual milestones as the whole goal.
