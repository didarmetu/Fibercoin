#!/usr/bin/env python3
"""Fresh native wallet rescan plus encrypted local multi-input sending.

Two fresh isolated nodes, unrelated legacy wallets, block transport by submitblock.
No existing datadir is read. Never removes or replaces wallet.dat.
"""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
from pqwallet import (Crypto, create_wallet, backup_wallet, restore_wallet, fund,
                      send, deserialize, serialize, satoshis)
from test_masternode import Node, sync_blocks


def run(daemon, cli):
    crypto = Crypto()
    phrase = "disposable fresh-wallet recovery passphrase"
    with tempfile.TemporaryDirectory(prefix="fibercoin-pq-fresh-wallet-") as directory:
        root = Path(directory)
        try:
            with ExitStack() as stack:
                a = stack.enter_context(Node(root / "sender", daemon, cli))
                b = stack.enter_context(Node(root / "fresh", daemon, cli))
                original, backup, restored = [root / n for n in ("owner.json", "backup.json", "restored.json")]
                owner = create_wallet(original, crypto, phrase)
                recipient = create_wallet(root / "recipient.json", crypto, phrase)
                a.rpc.call("setgenerate", True, 40)
                for amount in ("0.6", "0.7"):
                    a.rpc.call("sendrawtransaction", fund(a.rpc, owner, amount, "0.01"))
                a.rpc.call("setgenerate", True, 1)
                sync_blocks(a.rpc, b.rpc)
                assert not b.rpc.call("pqwatch", owner)["watched"]
                assert backup_wallet(original, backup, crypto, phrase) == owner
                assert restore_wallet(backup, restored, crypto, phrase) == owner
                assert backup.read_bytes() == restored.read_bytes()
                # Unlike the original funding wallet, B has never tracked either
                # transaction: import alone cannot make its earlier receipts known.
                imported = b.rpc.call("pqwatch", owner, "import")
                assert imported["watched"] and satoshis_or_zero(imported["confirmed"]) == 0
                recovered = b.rpc.call("pqwatch", owner, "rescan")
                assert satoshis(recovered["confirmed"]) == 130_000_000
                assert len(recovered["outputs"]) == 2 and recovered["spendable"] is False
                assert b.rpc.call("pqwatch", owner, "rescan") == recovered
                b.rpc.call("pqwatch", recipient, "import")
                a.rpc.call("sendrawtransaction", fund(a.rpc, owner, "0.4", "0.01"))
                a.rpc.call("setgenerate", True, 1); sync_blocks(a.rpc, b.rpc)
                assert satoshis(b.rpc.call("pqwatch", owner)["confirmed"]) == 170_000_000
                payment = send(b.rpc, restored, recipient, "1.1", "0.01", crypto, phrase)
                assert payment["inputs"] == 2 and payment["change_satoshis"] == 19_000_000
                tx = deserialize(bytes.fromhex(payment["hex"]))
                for vin in tx["vin"]: vin["script"] = b""
                unsigned = serialize(tx).hex()
                assert a.rpc.call("signrawtransaction", unsigned)["complete"] is False
                assert b.rpc.call("sendrawtransaction", payment["hex"]) == payment["txid"]
                assert a.rpc.call("sendrawtransaction", payment["hex"]) == payment["txid"]
                a.rpc.call("setgenerate", True, 1); sync_blocks(a.rpc, b.rpc)
                balance = b.rpc.call("pqwatch", owner)
                assert satoshis(balance["confirmed"]) == 59_000_000
                assert satoshis(b.rpc.call("pqwatch", recipient)["confirmed"]) == 110_000_000
                b.stop(require_clean=True); b.start()
                assert b.rpc.call("pqwatch", owner) == balance
                assert b.rpc.call("pqwatch", recipient)["watched"]
                print(json.dumps({"result": "PASS", "fresh_native_wallet_rescan": "PASS",
                                  "encrypted_backup_restored_for_signing": "PASS", "automatic_inputs": 2,
                                  "pq_change_satoshis": 19_000_000, "explicit_fee_satoshis": 1_000_000,
                                  "legacy_signer_cannot_sign": True, "restart_persistence": "PASS",
                                  "payment": payment["txid"]}))
        except Exception:
            for name in ("sender", "fresh"):
                log = root / name / "output.log"
                if log.exists(): print(name + " daemon log:\n" + log.read_text(errors="replace")[-8000:])
            raise


def satoshis_or_zero(value): return 0 if value == 0 else satoshis(value)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--daemon", type=Path, required=True)
    parser.add_argument("--cli", type=Path, required=True)
    args = parser.parse_args()
    run(args.daemon, args.cli)
