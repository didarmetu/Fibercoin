# Fibercoin PQ — Regtest Build

Experimental, valueless test coins only. This branch does not make mainnet
quantum-resistant. See [the protocol notes](../../src/pq/README.md) for scope,
wire format, source provenance, and remaining work.

## Run standalone tests

From the repository root on Linux, with a C/C++ compiler, make, Python 3.9+,
OpenSSL development headers/libraries and Python `cryptography` installed:

```sh
make -C contrib/pq-regtest check
```

For independent interoperability checks, install Python `cryptography>=46`
in a virtual environment, then run:

```sh
make -C contrib/pq-regtest check-interop
```

The helper builds `contrib/pq-regtest/build/libfbc_pq.so`. It uses the same
PQ sources as the daemon. The Python script supports `--library` or the
`FBC_PQ_LIBRARY` environment variable to select another build.

## Run the actual node test

Build this branch's daemon, CLI and C++ tests using Fibercoin's normal build
dependencies. For a disposable CI/test wallet, Berkeley DB 5.x is allowed:

```sh
./autogen.sh
./configure --without-gui --without-miniupnpc --disable-zmq --enable-tests --with-incompatible-bdb
make -j2
src/test/test_fibercoin --run_test=pq_tests --log_level=test_suite
make -C contrib/pq-regtest check
python3 contrib/pq-regtest/test_node.py --daemon src/fibercoind --cli src/fibercoin-cli
```

Stage two adds protected staking. It uses fixed regtest difficulty while
preserving proof and stake-kernel checks, and mock time to age the real stake
modifier through the PoW phase:

```sh
python3 contrib/pq-regtest/test_node.py --daemon src/fibercoind --cli src/fibercoin-cli --staking
```

It checks forged block signatures, coinstake authorization, a valid block at
height 201, immature-output rejection and a tip invalidation/reconsideration.
Seven native cases are selected by `--run_test=pq_tests` in the stage-two build.
The stage-two daemon build and integration test must pass on a machine with
the full dependencies; portable crypto tests alone are insufficient.

The incompatible-BDB option is only for disposable test wallets. It does not
preserve wallet portability to Berkeley DB 4.8 releases. The node test creates
and removes its own fresh temporary datadir, disables P2P networking and
staking, and never attaches to an existing wallet or chain.

## Interactive experiment

Use a fresh dedicated datadir; do not reuse a production or old regtest wallet.
In the commands below replace `/absolute/path/to/fbc-pq-data` with that datadir,
start only the prototype daemon with `-regtest -listen=0 -dnsseed=0 -discover=0
-connect=0 -upnp=0 -staking=0`, and configure localhost RPC authentication as
usual. Mine 40 blocks with `fibercoin-cli -regtest -datadir=... setgenerate true 40`.

From `contrib/pq-regtest`:

```sh
python3 pqwallet.py new --wallet alice.wallet.json
python3 pqwallet.py new --wallet bob.wallet.json
```

Each command prints an experimental `fbc-pq-regtest-v1:...` address. Copy Alice's
printed address into the funding command:

```sh
python3 pqwallet.py --datadir /absolute/path/to/fbc-pq-data fund --to ALICE_PQ_ADDRESS --amount 1 --broadcast
```

The funding output is index `0`. Mine one block, then copy the funding `txid`
and Bob's address into:

```sh
python3 pqwallet.py --datadir /absolute/path/to/fbc-pq-data spend --wallet alice.wallet.json --txid FUNDING_TXID --vout 0 --to BOB_PQ_ADDRESS --broadcast
```

Mine another block to confirm. Both commands default to a fee of 0.01 test FBC.
Omit `--broadcast` to print the signed raw transaction without submitting it.
The helper refuses nodes whose `getblockchaininfo` response does not say regtest.
Legacy node RPCs and the GUI do not understand the new address string; use this
helper. It tracks no balance history: spending selects an explicit txid/vout.

New CLI wallet files are encrypted and created with mode 0600. The helper
refuses unsafe file types/permissions and mismatched keys. Legacy plaintext
files remain readable for explicit conversion; see the encrypted-wallet section
below. `wallet.dat` does not contain these external keys. Preserve both encrypted
backups and their passphrase. Python cannot reliably erase every unlocked secret
copy from memory. Use only valueless private-regtest coins.


## Stage three: protected masternode messages

This extends the validated stage-two private regtest checkout. Keep production
wallets and chains separate. Run the native suites and both disposable tests:

```sh
make -C contrib/pq-regtest check-interop
src/test/test_fibercoin --run_test=pq_tests,pq_masternode_tests --log_level=test_suite
python3 contrib/pq-regtest/test_node.py --daemon src/fibercoind --cli src/fibercoin-cli --staking
python3 contrib/pq-regtest/test_masternode.py --daemon src/fibercoind --cli src/fibercoin-cli
```

Expect 22 standalone cases and 10 native cases. The masternode test starts two
isolated nodes with distinct authenticated localhost RPC ports and disables
P2P networking. It creates separate owner/operator wallet files, funds a mature
10,000-test-FBC PQ collateral output, forwards complete native serialized
registrations/pings/payment votes to a second node, tests forged messages and
interleaved payment replays, rotates A-to-B-to-A operator keys, and spends the
collateral to test revocation on both nodes. It reports `result: PASS` only if
all assertions complete. New native and daemon results are pending until run
on a full build.

The `pqmnauth` RPC accepts a JSON **string** with `action` (`prepare`, `verify`,
`submit`, `status`), `kind` (`registration`, `ping`, `payment`, `budget`, `final`,
`swift`) and the required native fields. `prepare` returns serialized `hex`,
32 raw `digest` bytes and a numeric domain; registrations also return a
`ping_digest`. Complete signed wire messages can be forwarded unchanged.
Neither RPC nor configuration receives PQ private keys.

For manual use in an isolated regtest datadir, create two wallets with
`pqwallet.py new`, fund the owner with exactly 10,000 test FBC, then mine at
least seven confirmations. From the repository root:

```sh
python3 contrib/pq-regtest/pqmasternode.py \
  --cli src/fibercoin-cli --datadir /absolute/path/to/fresh-pq-regtest \
  --kind registration --owner-wallet owner.wallet.json \
  --operator-wallet operator.wallet.json --txid COLLATERAL_TXID --vout 0 \
  --address 127.0.0.1:26942 --submit
```

The signer defaults to verification only; `--submit` applies a native message.
Use `--kind ping` after the native interval. Payment votes need `--height` and
native rank/height eligibility. Budget/final votes need `--target`; proposals
must already exist for submission. `--kind swift` also needs `--height` and is
verification-only. Signer keys are separate files; use the encrypted-wallet
commands below for encrypted storage and backups. The signer trusts the local
node's prepared digest.

A passing authentication test does not establish P2P relay, governance vote
counting, quorum formation, automatic masternode operation, block reward
receipt or production quantum resistance. Sporks and legacy output types
still use legacy authentication. See `src/pq/README.md` for encodings and scope.


## Stage four: actual localhost P2P and lifecycle tests

After rebuilding the stage-four source, run all earlier checks and then:

```sh
python3 contrib/pq-regtest/test_p2p_masternode.py --daemon src/fibercoind --cli src/fibercoin-cli
```

The new test uses two fresh, disposable regtest data directories. Each node
binds P2P to `127.0.0.1` on a random port, disables DNS seeds, discovery, Tor,
UPnP, automatic outgoing connections and staking, and uses a separate
authenticated localhost RPC port. It connects only the two daemons and a
loopback test peer. Existing production processes/data directories are not
used. Startup allows up to 180 seconds; message/state waits are bounded.

Expected final JSON includes `result: PASS`, `p2p_relay_tested: true`,
`native_message_rpc_submissions: 0`, restart and tip-disconnection results.
Registrations, pings, payment votes and operator rotations must reach node B
over native P2P. Bootstrap blocks use RPC before the connection; the later
collateral spend block must arrive over P2P. Restart persistence is inspected
before reconnecting node B, so a peer cannot repopulate the cache first.

Protected spent proofs remain cached until normal ping expiry so a restored
confirmed UTXO can reactivate the registration. A disconnected spend can be
in the mempool: eligibility deliberately follows confirmed chain state.
Retained expired/removed proofs and deeper competing-chain behavior are not
covered. Governance vote counting, SwiftTX quorums and actual reward receipt
remain outside this test. The optional `height` in `pqmnauth status` returns
`cached_payment_votes_at_height`, a raw cache count rather than an effective
quorum count. `status` refreshes protected masternode eligibility.

There are now 27 standalone cases (including five bounded P2P framing tests)
and the same ten native cases. New daemon/P2P results require running on your
full build. Use `src/pq/README.md` for behavior and limits.


## Stage five: native governance and SwiftTX counts

Build the stage-five source on a separate experimental branch and run all
previous tests, then:

```sh
python3 contrib/pq-regtest/test_quorum.py --daemon src/fibercoind --cli src/fibercoin-cli
```

The test creates two disposable nodes and seven independent PQ collateral
owners/operators. Both daemons use random loopback P2P/RPC ports. It starts
mock time 110 minutes behind wall time so bootstrap ends near wall time;
there is no daemon restart in this test. Bootstrap blocks before connection
use RPC; later blocks and native votes use P2P.

Real confirmed native 50-FBC fees back the proposal and finalized budget.
Missing and unconfirmed final fees must fail admission. The proposal's payment
start is 288, beyond regtest's PoW phase. No superblock payment is executed.
Votes go through native admission and count methods, not a test-only counter.
The test sends a normal signed legacy-wallet transaction through `ix` and
native `txlvote` messages; one vote per collateral, five insufficient versus
six sufficient votes, wrong signatures/heights, conflicting unaccepted
requests, operator rotation, a spare seventh voter and collateral spending are
checked on both nodes. It reports `result: PASS` only if all assertions complete.

`pqmnauth quorum_status` returns current governance counts, stored vote counts,
the accepted SwiftTX request's native height, effective/stored signatures,
required threshold, active lock and active input mappings. `final_template`
returns a public finalized-budget definition/hash for a valid known proposal.
`final_submit` takes its hex and a real confirmed `fee` transaction hash and
performs full native object/fee admission. No private keys, validity override,
synthetic counts or SwiftTX submission shortcut are accepted.

Regtest quorums use dynamic current authorization: rotating a registration or
spending collateral can lower existing effective counts and deactivate input
locks. Cached historical entries are retained. Native rank checks remain at
admission and governance's one-hour replacement interval remains in effect.
This policy requires review and historical-membership design before public
activation. Ordinary legacy networks are unchanged. SwiftTX requests in this
test use legacy transaction signatures; PQ authorization protects the voters.
Superblock reward execution, partition/Byzantine scenarios, deep reorgs and
crash recovery are not established by this test.

Expected suites: 30 portable cases and 12 native cases. New full-daemon results
remain pending until the stage-five Mac/CI run succeeds.


## Encrypted external wallets — wallet integration, part 1

The complete project plan is in `doc/post-quantum-roadmap.md`. This milestone
adds encrypted files and local CLI workflows, not native wallet.dat or GUI
integration. Work continues on `post-quantum`.

Run these from the repository root after the standalone library is built.
Wallet-only commands do not require a running daemon:

```sh
python3 contrib/pq-regtest/pqwallet.py new --wallet alice.wallet.json
python3 contrib/pq-regtest/pqwallet.py info --wallet alice.wallet.json
python3 contrib/pq-regtest/pqwallet.py backup --wallet alice.wallet.json --out alice.backup.wallet.json
python3 contrib/pq-regtest/pqwallet.py restore --wallet alice.backup.wallet.json --out alice.restored.wallet.json
python3 contrib/pq-regtest/pqwallet.py rekey --wallet alice.wallet.json --out alice.rekeyed.wallet.json
```

Every encrypted-key operation prompts locally for the passphrase. New/rekeyed
files require confirmation of the new passphrase. Use a long unique random
passphrase (at least 12 characters); no passphrase flags, environment-based
unlocking or piped stdin are accepted. The JSON result contains public data,
never a private key. Secret copies in Python memory cannot all be guaranteed
to be erased. Choose private storage and keep keys/backups out of source control;
`*.wallet.json` and private temporary names are ignored in this tool directory.

Convert a legacy plaintext file explicitly, preserving its original:

```sh
python3 contrib/pq-regtest/pqwallet.py encrypt --wallet legacy.wallet.json --out encrypted.wallet.json
```

Conversion/rekeying never changes the address or key pair. The original remains
usable; conversion does not erase the plaintext original, and rekeying does not
invalidate older backups/passwords. Handle those copies deliberately. There is
no forgotten-password recovery mechanism. Existing destination files are never
overwritten. Backups/restores must be encrypted and are authenticated and checked
for key consistency before writing. All newly published files are mode 0600.
The helper refuses symlinks, hard links, unsafe permissions, FIFOs, oversized
files and unknown/enormous KDF policies. POSIX Mac/Linux access is required.

Existing `spend` and `stake` commands load encrypted files and prompt before
local signing. `pqmasternode.py` likewise prompts for separate owner/operator
files; signatures/public fields alone reach RPC. Programmatic test APIs can
supply passphrases directly; old valueless fixtures can still use the legacy
plaintext API. There is no persistent unlock cache or automatic background
staking added by this milestone.

Run the new full encrypted transfer/backup/recovery/staking check:

```sh
make -C contrib/pq-regtest check-interop
python3 contrib/pq-regtest/test_node.py --daemon src/fibercoind --cli src/fibercoin-cli --staking --encrypted
```

The extended node test restores Bob to a separate file before his spend and
Alice to a separate file before staking. It rejects an incorrect restore
password before an output file is created, and retains earlier signature,
kernel, maturity and tip-reorganization checks. It uses a fresh isolated chain.
Full daemon results require your build; local portable success alone does not
establish them. Native protocol/consensus code is unchanged in this update.
