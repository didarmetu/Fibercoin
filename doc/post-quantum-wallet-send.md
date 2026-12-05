# PQ wallet recovery and sending — private regtest

Continue on `post-quantum`. Keys remain in encrypted external JSON files;
wallet.dat stores public watched scripts. Use only disposable regtest funds.

## Restore and recover history

Restore an encrypted backup into a new file (never replaces an existing path):

```bash
python3 contrib/pq-regtest/pqwallet.py restore --wallet /path/owner.backup.json --out /path/owner.restored.json
python3 contrib/pq-regtest/pqwallet.py --datadir /path/disposable-regtest watch --address YOUR_PQ_ADDRESS --rescan
python3 contrib/pq-regtest/pqwallet.py --datadir /path/disposable-regtest balance --address YOUR_PQ_ADDRESS
```

Restore asks for the passphrase through the terminal. Watching uses only the
public address. A fresh native wallet needs an explicit rescan for earlier
receipts. Import alone can show old payments when that wallet already knew
their transactions. Status provides unspent outputs, not a full history ledger.

## Select inputs and return change

Build a signed payment without broadcasting:

```bash
python3 contrib/pq-regtest/pqwallet.py --datadir /path/disposable-regtest send --wallet /path/owner.restored.json --to RECIPIENT_PQ_ADDRESS --amount 1.1 --fee 0.01
```

Add `--broadcast` to build and submit in one invocation. The output JSON
contains signed transaction hex, txid, input count, and amount, fee and change
in integer satoshis. The default fixed fee is 0.01 FBC; it is not dynamically
estimated. Every selected input must belong to this external key, have at
least one confirmation, be mature and not be locked with native lockunspent.
The native `spendable: false` flag remains correct: its legacy signer has no
PQ private key. The external signer can authorize those outputs.

Selection is deterministic, largest-first, capped at 16 inputs. Every input is
cross-checked with gettxout and the chain tip must remain unchanged during
selection. No automatic import or expensive rescan occurs during sending.
Change returns to the same PQ key. A conservative 0.0001-FBC minimum output
and change floor applies. If change is too small, adjust amount/fee; it is never
silently paid as an extra fee. More funds may be selected to make valid change.
Amounts and fees must be positive, within the current wallet bound, with at
most eight decimals. Exact-match transactions have no change output.

Inputs are not reserved: simultaneous sends or a later competing spend can
invalidate a constructed transaction. Confirmation and policy are decided by
the daemon. A signed preview can still be broadcast by someone who receives
it. Passphrases and private keys are never included in RPC or result JSON.

## Validation

Portable tests include real multi-input authorization and reject mutations,
stale/mismatched outputs, duplicate outpoints, tip changes, wrong passwords,
small change and insufficient funds/input limits.

```bash
make -C contrib/pq-regtest check-interop
python3 contrib/pq-regtest/test_wallet_recovery.py --daemon src/fibercoind --cli src/fibercoin-cli
```

The daemon test starts two temporary nodes and never opens production data.
Fresh-native-wallet recovery and native transaction admission remain pending
until this new test passes on the Mac and Linux CI. Earlier watch-only,
staking, masternode, P2P and quorum checks remain in the regression script.
