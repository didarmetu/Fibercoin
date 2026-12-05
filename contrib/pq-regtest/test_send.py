"""Coin selection and authorization tests against the real ML-DSA implementation."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from pqwallet import (Crypto, COIN, MAX_SEND_INPUTS, create_wallet, load_wallet,
                      address_for, script_for, send, deserialize, signature_hash)

PHRASE = "disposable regtest sending passphrase"


class SendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.crypto = Crypto()
        cls.directory = tempfile.TemporaryDirectory()
        cls.wallet = Path(cls.directory.name) / "owner.json"
        cls.owner = create_wallet(cls.wallet, cls.crypto, PHRASE)
        cls.pk, cls.sk = load_wallet(cls.wallet, cls.crypto, PHRASE)
        cls.recipient = address_for(cls.crypto.keypair()[0])

    @classmethod
    def tearDownClass(cls): cls.directory.cleanup()

    def setUp(self):
        self.outputs = []
        self.utxos = {}
        self.locked = []
        self.tip_calls = 0
        self.change_tip = False
        self.watched = True
        self.calls = []

    def output(self, n, amount, confirmations=2, immature=False):
        txid = f"{n:064x}"
        self.outputs.append(dict(txid=txid, vout=0, amount=amount,
                                 confirmations=confirmations, immature=immature, spendable=False))
        self.utxos[txid] = dict(value=amount, confirmations=confirmations,
                               scriptPubKey={"hex": script_for(self.owner).hex()})
        return txid

    def call(self, method, *args):
        self.calls.append((method, args))
        if method == "getbestblockhash":
            self.tip_calls += 1
            return "changed" if self.change_tip and self.tip_calls > 1 else "tip"
        if method == "pqwatch": return dict(address=self.owner, watched=self.watched, outputs=self.outputs)
        if method == "listlockunspent": return self.locked
        if method == "gettxout": return self.utxos.get(args[0])
        raise AssertionError("Unexpected RPC (including any broadcast): " + method)

    def payment(self, amount="1", fee="0.01"):
        return send(self, self.wallet, self.recipient, amount, fee, self.crypto, PHRASE)

    def test_multiple_inputs_exact_fee_and_protected_change(self):
        self.output(1, "0.6"); self.output(2, "0.7"); self.output(3, "0.4")
        result = self.payment("1.1")
        self.assertEqual((result["inputs"], result["change_satoshis"], result["fee_satoshis"]), (2, 19_000_000, 1_000_000))
        tx = deserialize(bytes.fromhex(result["hex"]))
        self.assertEqual(tx["vout"], [{"value": 110_000_000, "script": script_for(self.recipient)},
                                      {"value": 19_000_000, "script": script_for(self.owner)}])
        for index, vin in enumerate(tx["vin"]):
            self.assertTrue(self.crypto.check(script_for(self.owner), vin["script"], signature_hash(tx, index, script_for(self.owner))))
        mutated = copy.deepcopy(tx); mutated["vout"][0]["value"] -= 1
        self.assertFalse(self.crypto.check(script_for(self.owner), tx["vin"][0]["script"], signature_hash(mutated, 0, script_for(self.owner))))

    def test_exact_match_has_no_change(self):
        self.output(1, "1.01")
        result = self.payment()
        self.assertEqual(result["change_satoshis"], 0)
        self.assertEqual(len(deserialize(bytes.fromhex(result["hex"]))["vout"]), 1)

    def test_unconfirmed_immature_and_locked_are_excluded(self):
        self.output(1, "5", confirmations=0); self.output(2, "5", immature=True)
        locked = self.output(3, "5"); self.locked = [dict(txid=locked, vout=0)]
        self.output(4, "1.01")
        tx = deserialize(bytes.fromhex(self.payment()["hex"]))
        self.assertEqual(tx["vin"][0]["txid"], f"{4:064x}")

    def test_missing_watch_requires_explicit_rescan(self):
        self.watched = False
        with self.assertRaisesRegex(ValueError, "watch --rescan"): self.payment()

    def test_insufficient_funds_and_input_limit(self):
        for n in range(MAX_SEND_INPUTS + 1): self.output(n, "0.01")
        with self.assertRaisesRegex(ValueError, "maximum 16 inputs"): self.payment("0.16")

    def test_stale_spent_and_foreign_outputs_rejected(self):
        txid = self.output(1, "1.01")
        for wrong in (None, dict(value="1.02", confirmations=2, scriptPubKey={"hex": script_for(self.owner).hex()}),
                      dict(value="1.01", confirmations=2, scriptPubKey={"hex": script_for(self.recipient).hex()})):
            self.utxos[txid] = wrong
            with self.assertRaisesRegex(ValueError, "Watched output changed"): self.payment()

    def test_duplicate_outpoints_rejected(self):
        self.output(1, "1.01"); self.outputs *= 2
        with self.assertRaisesRegex(ValueError, "duplicate"): self.payment()

    def test_chain_tip_change_rejected(self):
        self.output(1, "1.01"); self.change_tip = True
        with self.assertRaisesRegex(ValueError, "Chain tip changed"): self.payment()

    def test_dust_change_is_not_added_to_fee(self):
        self.output(1, "1.01000001")
        with self.assertRaisesRegex(ValueError, "Change is below"): self.payment()

    def test_extra_input_can_make_change_usable(self):
        self.output(1, "1.01000001"); self.output(2, "0.001")
        self.assertEqual(self.payment()["change_satoshis"], 100001)

    def test_bad_amount_address_and_fee_before_rpc(self):
        for address, amount, fee in ((self.recipient, "0", ".01"), (self.recipient, "1", "-1"),
                                     (self.recipient, "nan", ".01"), ("invalid", "1", ".01"),
                                     (self.recipient, "0.00000001", ".01")):
            with self.assertRaises(ValueError): send(self, self.wallet, address, amount, fee, self.crypto, PHRASE)
        self.assertEqual(self.calls, [])

    def test_wrong_passphrase_before_rpc_or_signature(self):
        with self.assertRaises(ValueError):
            send(self, self.wallet, self.recipient, "1", ".01", self.crypto, "wrong password")
        self.assertEqual(self.calls, [])


if __name__ == "__main__": unittest.main()
