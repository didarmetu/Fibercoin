# Experimental ML-DSA transfers on private regtest

This is a first protocol prototype, not a mainnet activation or a claim that
Fibercoin is quantum-resistant. Mainnet and public testnet do not enable its
spending rule. Use a fresh, isolated regtest datadir and valueless test coins.
Do not distribute this branch as a production wallet release.

## Cryptography and provenance

The primitive is ML-DSA-44 from FIPS 204, through PQClean's portable `clean`
implementation. The public key is 1,312 bytes, the secret key 2,560 bytes,
and the signature 2,420 bytes. The choice of parameter set is provisional.
There is no new home-grown signature algorithm.

Vendored sources come from PQClean commit
`0586a824fc0d49df0b6b6e9179d8d15d06d0974f`:
https://github.com/PQClean/PQClean/tree/0586a824fc0d49df0b6b6e9179d8d15d06d0974f

`pqclean/MANIFEST.json` records every upstream path and Git blob hash. The
standalone tests verify these hashes. Upstream license notices are retained.
The upstream `randombytes.c` is not used: `pq/randombytes.c` uses OpenSSL
`RAND_bytes()` and aborts on failure, including in release builds, because the
upstream signing routines do not check the randomness callback's return value.

NIST specification: https://doi.org/10.6028/NIST.FIPS.204

## Experimental encoding

The exact native locking script is 44 bytes:

| Bytes | Meaning |
| --- | --- |
| `00 69 08` | `OP_0 OP_VERIFY PUSH8` |
| `46 42 43 50 51 30 30 31` | ASCII `FBCPQ001` |
| `20` | `PUSH32` |
| 32 bytes | SHA-256 of the ML-DSA public key |

It is retained as a UTXO because it does not begin with `OP_RETURN`. Legacy
script evaluation fails at `OP_VERIFY`; the output is never anyone-can-spend
under the legacy script rules. Unmodified regtest nodes have a separate
pre-height-270,000 CheckInputs bypass, so **do not mix old and new regtest
nodes**. This branch enforces input validation from genesis on regtest.

The spending input's `scriptSig` is a fixed native envelope, not Script:

`01 || public_key[1312] || signature[2420]` (3,733 bytes exactly).

Only exact recognized locking scripts take this validation path. On those
outputs the native envelope is parsed before ordinary Script evaluation.
All legacy script limits and behavior remain in place for other output types.
No new P2SH/multisig encodings are defined.

The signature signs the 32 raw digest bytes returned by Fibercoin's existing
`SignatureHash(locking_script, transaction, input_index, SIGHASH_ALL)`, using
pure ML-DSA with the nonempty context `Fibercoin/regtest/pq-spend/v1`. This
is a domain-separated signature over a transaction digest, not HashML-DSA.
SIGHASH_NONE, SINGLE, and ANYONECANPAY are unsupported. Input index bounds are
checked before hashing. No transaction timestamp is serialized by this codebase.

The context separates this experiment from other signature applications and
networks. A deployment design must additionally settle genesis/network binding,
amount commitments, algorithm agility, parameter selection, and transaction
resource accounting. This legacy digest does not explicitly commit to input
amounts; the node retrieves and checks those amounts from the UTXO set.

## Activation and scope

`CheckInputs()` sets `SCRIPT_VERIFY_EXPERIMENTAL_PQ` only for
`CBaseChainParams::REGTEST`, stripping it on other networks. On regtest it also
enforces input existence, maturity, value/fee checks, and signatures below the
legacy 270,000-height gate, including callers requesting checkpoint shortcuts.
Unknown best-block lookups fail rather than dereferencing an invalid iterator.
Historical height rules on mainnet and public testnet remain as before.

Stage two accepts a PQ coinstake with one input and the same protected owner
script at output 1. It uses `Fibercoin/regtest/pq-stake/v1`, separate from
transfer signatures. `CheckBlockSignature()` accepts a strict 3,733-byte owner
authorization on regtest using `Fibercoin/regtest/pq-block/v1`.
`CheckProofOfStake()` checks ownership, the coinstake signature and the existing
stake kernel. `CheckInputs()` also enforces the owner binding. Block connection
keeps existing reward, maturity and payee checks.

The external wallet signs a single stake through regtest-only `getpqstakeblock`
and `getpqblockdigest` endpoints, then submits it with `submitblock`. The node
receives public keys and signatures only. The digest endpoint checks the active
parent, header time, difficulty, merkle root, unspent input, coinstake signature
and kernel; final block validation still occurs at submission. The external
signer trusts its local node's returned Quark header digest.

For regtest only, `GetNextWorkRequired()` now returns the fixed low regtest
target. Real PoW and stake-kernel checks remain enabled; no proof checks are
bypassed. This avoids expensive DGW mining in short tests and changes regtest
consensus: use a fresh datadir with matched prototype binaries.

Stage three adds owner-delegated masternode message authentication on private
regtest. Automatic/background wallet staking and PQ masternode operation,
native encrypted key storage, spork authentication, GUI/hardware-wallet support,
migration and mainnet activation remain unimplemented. The external Python CLI
now creates encrypted mode-0600 key files separately from `wallet.dat`; legacy
unencrypted files remain readable for explicit conversion and old test fixtures.
Copying only `wallet.dat` does not back up the external PQ keys.

## Stage three: native masternode message authentication

An existing, mature, unspent **10,000 test FBC** output must use the owner's PQ
script. A different ML-DSA operator key authenticates off-chain messages. The
owner signs the collateral outpoint, numeric service address, protocol, public
routing identifiers, timestamp, and both PQ public keys. The proof is carried
in the existing native broadcast `sig` field:

`FBCMNR01 || owner_pk[1312] || operator_pk[1312] || owner_sig[2420]`

This is 5,052 bytes. The embedded native ping and subsequent operator messages
use the existing 3,733-byte authorization envelope. Other wire fields retain
their native serialization. Publicly derivable EC keys fill legacy identifier
fields only; they authenticate nothing and receive no protected rewards.
Native payment destination selection derives the owner's PQ script instead.
Some legacy displays still show the identifier as an address; `pqmnauth status`
returns the actual raw payee script.

Each native message has a distinct ML-DSA context, in addition to the three
transfer/staking/block contexts. All digests commit to the regtest genesis.
Operator digests also commit to the current owner-signed registration digest,
so old messages fail after rotation, including an A-to-B-to-A rotation.

| Domain | ML-DSA context |
| --- | --- |
| 3 | `Fibercoin/regtest/pq-mn-register/v1` |
| 4 | `Fibercoin/regtest/pq-mn-ping/v1` |
| 5 | `Fibercoin/regtest/pq-mn-payment/v1` |
| 6 | `Fibercoin/regtest/pq-mn-budget/v1` |
| 7 | `Fibercoin/regtest/pq-mn-final/v1` |
| 8 | `Fibercoin/regtest/pq-mn-swift/v1` |

Admission and verification use native masternode, payment, governance and
SwiftTX validators. Spent or immature collateral fails validation; missing,
truncated, wrong-domain or legacy signatures cannot authorize a protected
node. Governance's legacy signature-check optimization cannot skip PQ checks.
Protected signatures are checked before P2P seen-cache insertion. Payment
replay checks cover all cached votes for an outpoint/height, including
interleaved heights. Registration timestamps must advance by at least the
native five-minute broadcast interval. The registration proof persists in the
native masternode cache; no independent delegation registry is introduced.

`pqmnauth` is a private-regtest-only laboratory RPC. It prepares public native
messages/digests and verifies or admits complete signatures; private keys
remain in the external `pqmasternode.py` signer. The signer trusts its local
node's digest and does not independently reconstruct it. Submission retains
native collateral, timing, rank and proposal-existence gates. SwiftTX is
verification-only through this endpoint: it cannot create a transaction-lock
quorum. This is manual message authentication, not an autonomous PQ service
node, complete governance/quorum validation or production activation.

## Validation

`contrib/pq-regtest/test_pq.py` runs portable primitive, malformed-input,
transaction mutation, wallet backup/permissions, network refusal, provenance,
and independent OpenSSL interoperability tests. Interoperability is mandatory
with `make check-interop`; normal `make check` skips interoperability tests if the Python
cryptography package lacks ML-DSA support. These are not official NIST ACVP KATs.

`src/test/pq_tests.cpp` exercises the actual `VerifyScript` path and compares a
fixed transaction digest with the Python wallet's serialization. The standalone
tests alone do not establish that the daemon integration builds or works.

`contrib/pq-regtest/test_node.py` starts a new daemon with no P2P networking,
mines 40 blocks, funds a PQ output, checks four invalid spends, confirms a valid
PQ spend, reloads a second wallet, and confirms its spend. It runs below height
270,000 to detect the original validation bypass. Its assertions distinguish
script rejection from unrelated errors. With `--staking`, it mines through
height 200 using mock time to age the real stake modifier, rejects four forged
block signatures and a malformed coinstake, submits a valid protected block at
201, checks immature stake-output rejection, and invalidates/reconsiders the
tip. These tests are added for stage two; full daemon validation must establish
that they pass. Public-peer interoperability and load/DoS tests remain open.

See `contrib/pq-regtest/README.md` for commands. Treat full daemon build and
node-level tests as release blockers for this prototype; independent security
review and substantially broader tests are required before public activation.

`src/test/pq_masternode_tests.cpp` adds three native cases for typed digests,
role/domain separation and the collateral/network gates. The two-node
`test_masternode.py` test forwards blocks and native serialized messages over
localhost RPC, checks registrations, pings, payment vote insertion, operator
rotation and spent-collateral rejection. It verifies budget/final/SwiftTX
authorization but deliberately does not claim counted governance votes,
transaction-lock quorum, actual block reward receipt or P2P transport coverage.
The new native and node tests must pass on a full build; portable tests do not
establish those results. P2P transport, restart/reorg handling of off-chain
caches, quorum behavior, fuzzing, load/resource accounting, encrypted wallets,
sporks and independent security review remain work for later stages.


## Stage four: transport, persistence and collateral restoration

Protected registrations now announce inventory after successful native P2P
admission. A spent protected registration is retained in the native cache
until normal ping expiry/removal instead of being deleted immediately. Its
operator proof is rechecked against the active confirmed UTXO set, allowing a
block disconnection to restore eligibility and block reconsideration to revoke
it again. Legacy networks keep their previous terminal-spent behavior.
Retention is limited by the existing ping expiry policy; registrations removed
by expiry need owner-authorized admission again. A process restart cannot
recover a proof that was already removed from its cache.

The private `pqmnauth status` view refreshes protected eligibility and exposes
registration/ping times, complete public native message hex and, optionally,
the number of cached payment votes for the requested outpoint/height. This
count describes cache entries, not current quorum validity or block rewards.
No private data, admission override or network activation is added.

`contrib/pq-regtest/test_p2p_masternode.py` enables P2P listening only on
loopback with random ports and connects two matched prototype daemons. A
third lightweight loopback test peer injects native registrations, pings and
payment votes into node A. Node B receives these messages through the daemon
P2P path; no message is submitted through RPC on either daemon. RPC is used
for public templates/signature verification, chain bootstrap, mining and
state inspection. The test forwards bootstrap blocks through RPC before
connecting peers; the collateral spend block must subsequently propagate
through P2P. Negative checks use a matching ping/pong barrier to establish
processing of preceding injected messages before inspecting state.

Checks include forged owner/operator envelopes and truncated registrations
followed by valid messages with the same native identity, unchanged state on
replay/conflicting payment votes, A-to-B-to-A operator rotation, restart of
node B before reconnection (registration/operator/payee/payment-cache state),
a post-restart relayed ping, restart while collateral is spent, restoration
without re-registration after tip invalidation and revocation after tip
reconsideration. This is a controlled tip-disconnection test, not a longer
competing-branch test. Governance/SwiftTX quorums, crash recovery, partition
recovery, resource limits and a full audit remain untested. The new full-node
test is pending until executed on a complete daemon build; portable framing
tests are not evidence that native transport integration passed.


## Stage five: effective governance counts and SwiftTX quorum

Private regtest revalidates proposal and finalized-budget votes at admission
and when counting. Stored `fValid` flags alone are not authority. A vote whose
collateral is spent or whose registration epoch was replaced stops contributing
to current counts, while its cached entry remains inspectable. Native
outpoint-keyed maps enforce one current vote per collateral; the existing
one-hour replacement interval is retained. Rotating an operator does not
bypass that interval for a replacement governance vote.

SwiftTX regtest admission requires a real normally accepted lock request,
matching native lock height, native top-ten rank eligibility, valid context-8
authorization and an unexpired lock. Replays are not appended, each collateral
outpoint contributes at most once, and one voter cannot authorize conflicting
accepted requests sharing inputs while its prior authorization remains valid.
A rejected vote is not inserted in the seen cache, so a signed wrong-height
vote cannot poison the identity of a later correct-height vote.

Current regtest counts recheck transaction/height binding, cryptographic
authorization, collateral/registration epoch, expiry and distinct outpoints.
Rank is checked at native vote admission rather than recursively re-entering
masternode/input-lock validation while counting. A cached input mapping is
not enforced on regtest after its effective quorum drops below six. These
are explicitly experimental *dynamic* eligibility rules: operator rotation
or spending collateral can revoke an existing effective lock. They are not a
settled production finality or historical-membership policy. Mainnet and
public testnet retain their existing counting/enforcement behavior.

A verified registration's embedded ping now replaces the cached ping even
when native ping throttling would otherwise leave an old epoch's ping attached.

The `pqmnauth` laboratory RPC adds `quorum_status` (public native count/state
inspection), `final_template` (one payment matching an existing valid proposal)
and `final_submit`. Templates use a placeholder fee identifier only to define
the hash; final admission always checks a real confirmed native 50-FBC fee and
uses `AddFinalizedBudget`. Neither an injected validity flag nor a synthetic
quorum counter is exposed. Existing `preparebudget` / `submitbudget` create
and admit the proposal normally. SwiftTX votes remain verification-only at
`pqmnauth`; the integration test injects actual requests/votes through P2P.

`test_quorum.py` uses two fresh loopback nodes and seven independently funded
10,000-test-FBC owner/operator pairs. It creates a real fee-backed proposal and
finalized budget for future height 288, rejects missing/unconfirmed final fees,
counts six unique P2P governance votes, rejects duplicate and premature vote
replacement, and creates an ordinary legacy-wallet IX transaction below the
native maximum value. It checks five votes do not lock inputs, six distinct
valid votes do, forged/wrong-height votes do not count, and an unaccepted
conflicting request cannot form a lock. Rotation removes old-epoch effective
votes; a seventh voter restores the quorum; a later collateral spend removes
that operator's contributions on both nodes. Crypto key ownership and quorum
membership use PQ signatures; the IX transaction itself uses legacy wallet
inputs/outputs. Protected PQ output scripts in SwiftTX requests are not added
by this stage.

Thirty portable cases and twelve native cases are now defined. Portable fee
encoding/interoperability tests can run without the daemon. The two added
native cases check deduplication and cached-validity rejection; the real
multi-operator assertions require a full daemon run. At packaging, the new
native and node tests have not been built/executed here. Earlier stage-four
Mac/Linux results do not validate the new stage-five changes. Superblock
payment execution, full Byzantine/conflict certificates, crash/partition and
deep competing-branch recovery, resource limits, historical quorum snapshots,
encrypted keys, sporks, migration and independent review remain open.


## Wallet integration, part 1: encrypted external keys

See `doc/post-quantum-roadmap.md` for the complete goal, validated foundation
and remaining wallet/authority/hardening/migration/activation work. All work
continues on `post-quantum`; existing tags are retained as immutable checkpoints.

The new CLI key file format `fibercoin-pq-regtest-encrypted-v1` encrypts the
2,560-byte ML-DSA secret with AES-256-GCM. Authenticated public metadata includes
format/network/algorithm, address/public key, KDF parameters and salt, and
cipher/nonce. Each encryption uses a random 16-byte salt and 12-byte nonce.
Scrypt derives a 32-byte key with fixed N=65536, r=8, p=1 (approximately 64 MiB
working memory). Unsupported parameters, duplicate JSON keys, malformed
encodings and oversized files are rejected before costly derivation.
AES-GCM authentication is required before the plaintext key is used, followed
by the existing ML-DSA public/secret consistency check. There is no cryptographic
fallback on failure or custom encryption primitive.

New CLI wallets prompt for a confirmed passphrase; signing prompts locally for
encrypted files. Passphrases are not accepted as CLI flags, environment-based
unlocking or RPC parameters. Minimum length is an input policy, not an entropy
guarantee: use a long unique randomly generated passphrase and preserve it.
Existing plaintext files require explicit conversion into a new path. Backup
and restore verify the password, authentication and key pairing before writing
a byte-exact encrypted copy. Rekeying writes a new encryption with fresh salt
and nonce; it does not remove the old file or revoke an old backup/password.

Files must be owned regular single-link files, mode 0600 or read-only 0400.
Symlinks, hard links, FIFOs, broad permissions and files over 16 KiB are refused.
Outputs use a flushed private temporary file and atomic create-if-absent hard
link publication; existing targets, including symlinks, are never overwritten.
Temporary names are removed after normal success/failure. File fsync precedes
publication; directory fsync is attempted where supported. Power-loss durability
is not established by unit tests. POSIX Mac/Linux file semantics are required.

The external wallet remains separate from wallet.dat and the GUI. The legacy
`create_wallet(..., passphrase=None)` API remains for valueless existing tests;
new user-facing CLI wallets always supply a passphrase and are encrypted.
Python cannot guarantee wiping all copies of passwords and unlocked keys.
Signing still trusts local node templates where earlier protocol notes state
that limitation. This format and workflow require independent review before
holding real assets or public activation.

The new portable suite includes actual terminal prompts/no-echo behavior,
conversion, rekeying, tamper/wrong-password rejection, bounded KDF/schema checks,
file safety, byte-exact backup/restore and encrypted owner/operator signing.
`test_node.py --staking --encrypted` restores distinct key files before spending
and staking and retains the native negative/block/kernel/maturity/reorg checks.
New encrypted-daemon validation is pending until run on a full build.

Primary API references:
- https://cryptography.io/en/latest/hazmat/primitives/aead/#cryptography.hazmat.primitives.ciphers.aead.AESGCM
- https://cryptography.io/en/latest/hazmat/primitives/key-derivation-functions/#scrypt
