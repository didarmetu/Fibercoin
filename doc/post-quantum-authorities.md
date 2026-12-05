# Fibercoin PQ: signing-authority inventory

Reviewed checkpoint: `c0f4281a9bd3ab80400ba6671e91639f4cc71a69` on `post-quantum`.
This is a source inventory and implementation specification, not a completed
PQ spork upgrade or independent security audit. Existing network behavior is
unchanged. Prior wallet/send milestone passed Mac validation and Linux CI:
https://github.com/didarmetu/Fibercoin/actions/runs/47554900048 .

## Scope and reproducibility

193 source/header files were mechanically searched, with selected authorization
and persistence paths manually traced. The exact files, SHA-256 digests, Git
blob IDs and pinned source URLs are in post-quantum-authority-evidence.json.
The scope covers root src, primitives/script, four native PQ files and six
selected Qt files. Other Qt files, dependencies, build tooling, release signing,
TLS library internals, exchanges and hardware wallets are not fully reviewed.
A search result is not proof that an authorization path is reachable or safe.

Run from a full checkout (no daemon or secrets required):

```bash
python3 contrib/pq-regtest/audit_authorities.py --verify
```

Verification checks only the 193 reviewed files; a mismatch means the inventory
needs review against changed source. The broader discovery scan also searches
tracked first-party C/C++ files, including other Qt files, while excluding test
and vendor directories. It emits API names/locations, not source literals.
Comments/declarations can appear; indirect/dynamically loaded calls can be missed.

## Authorization map

| Path | Trust root and mechanism | Present PQ scope | Remaining work |
| --- | --- | --- | --- |
| Transfers / legacy P2PKH, P2SH and multisig | Script public keys, secp256k1 ECDSA | Explicit regtest PQ outputs use ML-DSA-44, domain 0 | Legacy outputs remain vulnerable; migration and activation required |
| Coinstake / block authorization | Stake owner script and block signature | Protected regtest stakes and blocks use domains 1/2; kernel checks retained | Legacy stakes/blocks retain EC authorization |
| Masternode ownership/operator delegation | Collateral plus owner/operator keys | Protected regtest collateral uses owner delegation and domains 3/4 | Legacy registrations/pings remain; native operator tooling and migration |
| Payment votes | Eligible masternode operator | Protected participants use domain 5 | Legacy participant branch remains |
| Proposal/finalized-budget votes | Eligible masternode operator | Protected participants use domains 6/7 | Superblock reward execution and historical membership/finality remain open |
| SwiftTX votes / requests | Operator votes plus transaction input owners | Protected operator votes use domain 8 | Tested requests still have legacy input signatures; payment/lock migration remains |
| Sporks | Chain-parameter EC public key; compact signed message | **No PQ spork authority** | Canonical PQ authority, replay/rotation, persistence and policy bounds |
| P2P alerts | Separate chain-parameter EC public key; ECDSA over serialized payload | **No PQ alert authority; default reception enabled** | Explicit retire-or-replace policy and notification tests |
| User signmessage/verifymessage, including Qt | User legacy address/key; compact message signature | **No PQ user-message format** | Separate contextual PQ proof format; external consumer compatibility |
| Qt payment request merchant identity | X.509 chain and EVP signature verification (SHA-256/SHA-1 dispatch) | **No PQ merchant identity** | Assess deprecation/replacement; not a consensus signature |
| RPC/HTTPS and other TLS | Configured transport and library certificate mechanisms | Outside current ownership upgrade | Separate transport review and algorithm-agility plan |
| Hardcoded checkpoints | Source-distributed block hashes | No dynamic signed-checkpoint authority found in scoped files | Release/distribution trust and checkpoint policy, not merely a new signature function |

Core paths: [src/script/interpreter.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/script/interpreter.cpp#L1061),
[src/kernel.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/kernel.cpp#L375), [src/primitives/block.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/primitives/block.cpp#L220),
[src/pq/masternode_auth.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/pq/masternode_auth.cpp#L17),
[src/masternode-helpers.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/masternode-helpers.cpp#L96), [src/checkpoints.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/checkpoints.cpp#L1).
Existing legacy calls inside PQ-capable modules do not by themselves prove a PQ
bypass: collateral/envelope/network dispatch must be traced for each path.

## Sporks: concrete findings

1. Incoming known sporks are compared by nTimeSigned, verified through
   CheckSignature, then placed in active/seen maps, relayed and written to DB.
   Signature failure precedes those state updates. See
   [src/spork.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/spork.cpp#L58).
2. CheckSignature uses Params().SporkKey() and the shared compact-message helper.
   Its signed text concatenates decimal ID, value and time without a typed
   field encoding, genesis hash, explicit spork role or authority epoch. The
   message inventory hash uses a raw member-memory range. A replacement needs
   explicit canonical serialization rather than copying either construction.
   See [src/spork.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/spork.cpp#L195) and [src/spork.h](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/spork.h#L85).
3. LoadSporksFromDB accepts a record for a recognized ID directly into maps
   without calling CheckSignature. This is a cache trust boundary, not proof of
   remote cache modification. A PQ loader must validate under the current
   authority and replay rules before applying state. See [src/spork.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/spork.cpp#L31).
4. Timestamp ordering alone is not a complete replay policy. No future-time
   bound or per-ID value-range policy is visible in this receiver. These are
   static review gaps, not demonstrated exploits. Define ordering, allowable
   values and clock-skew behavior before implementing the new receiver.
5. The -sporkkey startup option and spork RPC use the EC signer. They must not
   receive PQ secrets. A PQ operator signs locally from encrypted storage;
   nodes receive only signed public envelopes. See [src/init.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/init.cpp#L953)
   and [src/rpcmisc.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/rpcmisc.cpp#L259).

### Spork IDs and actual consumers

| ID | Name | Observed behavior / status |
| --- | --- | --- |
| 10001 | SPORK_2_SWIFTTX | SwiftTX processing and wallet use |
| 10002 | SPORK_3_SWIFTTX_BLOCK_FILTERING | Input-lock filtering during block checks |
| 10004 | SPORK_5_MAX_VALUE | SwiftTX maximum value in FBC; value, not an activation timestamp |
| 10006 | SPORK_7_MASTERNODE_SCANNING | Deprecated; forced OFF by getters |
| 10007 | SPORK_8_MASTERNODE_PAYMENT_ENFORCEMENT | Payment checks, eligibility/synchronization paths |
| 10008 | SPORK_9_MASTERNODE_BUDGET_ENFORCEMENT | Budget-payment enforcement |
| 10009 | SPORK_10_MASTERNODE_PAY_UPDATED_NODES | Payment protocol eligibility |
| 10010 | SPORK_11_RESET_BUDGET | Deprecated; forced OFF by getters |
| 10011 | SPORK_12_RECONSIDER_BLOCKS | Deprecated; forced OFF by getters |
| 10012 | SPORK_13_ENABLE_SUPERBLOCKS | Budget/superblock payment checks |
| 10013 | SPORK_14_NEW_PROTOCOL_ENFORCEMENT | Defined; ActiveProtocol call is commented out |
| 10014 | SPORK_15_NEW_PROTOCOL_ENFORCEMENT_2 | ActiveProtocol minimum-peer-version choice |
| 10015 | SPORK_16_MN_WINNER_MINIMUM_AGE | Masternode age in seconds; value, not timestamp |

There are 13 defined IDs, including three deprecated IDs. This does not mean
all other ten definitions have active consumers. Keep reserved IDs reserved.
Sources: [src/spork.h](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/spork.h#L26), [src/spork.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/spork.cpp#L112),
[src/main.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/main.cpp#L5455), [src/swifttx.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/swifttx.cpp#L204),
[src/masternodeman.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/masternodeman.cpp#L355), [src/masternode-payments.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/masternode-payments.cpp#L209).

## Alerts are a separate authority

DEFAULT_ALERTS is true and startup honors -alerts. Incoming alerts pass
CAlert::CheckSignature, which verifies against Params().AlertKey(), then
process expiry/cancellation rules, UI notification and configured -alertnotify.
The notification text is sanitized and quoted; this inventory does **not**
establish arbitrary remote command execution. It establishes that the alert
trust root can trigger a locally configured notification action.

Regtest inherits testnet parameters, including the legacy alert and spork keys,
unless separately overridden. Packet magic separates transport, but does not
provide cryptographic domain separation inside either signed message format.
Replacing sporks alone therefore does not close the alert authority path.

Sources: [src/main.h](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/main.h#L65), [src/init.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/init.cpp#L899),
[src/main.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/main.cpp#L5342), [src/alert.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/alert.cpp#L146),
[src/alert.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/alert.cpp#L235), [src/chainparams.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/chainparams.cpp#L271).

User proofs: [src/rpcwallet.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/rpcwallet.cpp#L490), [src/rpcmisc.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/rpcmisc.cpp#L476),
[src/qt/signverifymessagedialog.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/qt/signverifymessagedialog.cpp#L140).
Merchant identity: [src/qt/paymentrequestplus.cpp](https://github.com/didarmetu/Fibercoin/blob/c0f4281a9bd3ab80400ba6671e91639f4cc71a69/src/qt/paymentrequestplus.cpp#L67).

## Next implementation

Implement the separate regtest PQ-spork design in post-quantum-spork-design.md,
then validate actual two-node relay, restart, malformed inputs, replay and
fallback rejection. Do not label that milestone complete on signature-unit
tests alone. Keep the existing public network configuration unchanged.

After sporks: explicit alert retirement/replacement, user PQ proofs and an
updated migration/transport inventory. Wallet GUI/native key lifecycle,
adversarial hardening, independent review, migration rehearsals and public
activation remain open. pq-v1.0.0 remains unchanged.
