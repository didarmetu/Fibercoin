# PQ spork implementation specification — private regtest

Status: proposed implementation contract; no PQ spork code is installed by
this inventory. Production activation, governance and key custody are open.

## Trust and scope

Use a dedicated ML-DSA-44 spork authority, distinct from wallet owners and MN
operators. Nodes must pin its public key/commitment and authority epoch through
explicit regtest startup configuration. A public key supplied by an incoming
envelope cannot authorize itself. Never embed a private key in source, fixtures
published as real authorities, RPC, flags or environment variables. Disposable
test keys can be generated locally by the test harness.

PQ mode must be explicit and restricted to regtest. Once enabled, every spork
admission, active-value lookup and cache load uses PQ authorization with no EC
fallback. A malformed PQ message must not be retried as a legacy message.
Reject PQ configuration outside regtest. Behavior of mainnet/testnet remains
unchanged until a separate migration/activation design is approved.

Do not let mixing PQ and legacy authority modes silently merge caches or
active state. Keep mode/authority/epoch metadata with the persisted state.
There is no automatic claim that mixed-mode nodes share the same rules.

## Signed payload and envelope

Define one canonical byte format and fixed test vectors shared by Python/C++.
Allocate a new, distinct ML-DSA domain (proposed domain 9, subject to collision
check at implementation). Proposed context: Fibercoin/regtest/pq-spork/v1.
Include schema version, genesis hash, authority key commitment, pinned epoch,
spork ID, signed value, issuance timestamp and a monotonic per-ID sequence.
Specify all integer widths, signedness, little-endian encoding and overflow
rules. Do not sign decimal concatenation or raw C++ object memory. Bind every
field, including epoch and sequence. Require exact public-key/signature sizes,
version and full consumption; reject trailing bytes and noncanonical encodings.

Specify a fixed maximum envelope size before allocation/verification. Keep
message identity separate from padding and nondeterministic signatures, with
explicit canonical hashing. Update serialization, inventory/getdata, decoding,
relay and persistence as a single tested change; do not merely patch Sign().

## Admission and replay

Validate mode/network, pinned key and epoch, fixed sizes, schema, ID whitelist,
per-ID value constraints and signature before changing seen maps, counters,
active values or disk state. Unknown/deprecated IDs fail without re-enabling
reserved features. Timestamp-type sporks and numeric-value sporks require
different bounds; maximum amount and minimum-age values are not dates.

Use monotonic sequence ordering per authority epoch and ID, with a durable
high-water mark. Identical replay is idempotent; lower sequences and conflicting
same-sequence values fail. Failed authorization must not poison seen-message
caches and prevent a later valid message. Define a bounded future clock skew;
timestamps must not replace the monotonic ordering rule.

Define atomic persistence behavior for accepted value plus replay high-water
mark. Restart revalidates cached envelopes and their key/epoch/mode before
using values. Invalid/truncated/old-mode records must not become authority.
Specify fail-closed or explicit recovery behavior; silently restoring defaults
may change enforcement and is not automatically safe.

## Rotation and operator flow

For the first regtest experiment, prefer explicit offline authority/epoch
configuration over inventing an unreviewed network rotation protocol. Require
both nodes to use the same pinned configuration. A key rotation is a trust-root
operation, not an ordinary spork. Do not let changing config or restoring an
old DB silently reset replay guarantees. Define how current values migrate to
the new epoch and test A-to-B-to-A with distinct epochs.

Key loss/revocation, emergency recovery, stale backup restoration and authority
threshold governance remain separate production decisions. A single PQ key
removes the specific EC signature dependence; it does not decentralize sporks.

The operator uses a separate encrypted external key file and hidden terminal
unlock. RPC prepares/checks/submits public envelopes only. Dry-run is default;
broadcast is explicit. No reuse of legacy -sporkkey for PQ secrets. An operator
must see ID/value/epoch/sequence before authorizing an update.

## Required evidence

1. Native/Python canonical vectors agree; valid ML-DSA verification works.
2. Mutating each signed field, wrong key/genesis/epoch/domain, malformed sizes,
   trailing bytes, overflow, unknown IDs and deprecated IDs fail.
3. Two connected regtest nodes learn an update by actual P2P relay, including
   late-peer getsporks synchronization, without receiver-side RPC submission.
4. A harmless numeric spork change affects the intended getter, while the
   complete existing wallet/staking/MN/quorum tests retain their checks.
5. Duplicate/older/conflicting sequences, excessive future timestamps and EC
   fallback fail without state mutation, cache poisoning or counter advances.
6. Clean restart retains accepted state and replay protection. Invalid cache,
   wrong key/epoch, old DB restore and interrupted write behavior are tested.
7. Offline epoch/key rotation excludes the previous epoch, including A-B-A.
8. PQ mode configuration is rejected on mainnet/testnet before any state change.
9. Verification/memory limits and concurrency lock order have explicit tests.

Do not exercise destructive block-reconsideration or retired budget-reset
sporks to prove basic cryptography. This milestone still does not establish
superblock reward correctness, full authority coverage, public migration or
production readiness. Independent cryptographic/consensus review remains open.
