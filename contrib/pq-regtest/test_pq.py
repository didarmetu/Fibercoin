import copy
import ctypes
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from pqwallet import (Crypto, PREFIX, CONTEXT, STAKE_CONTEXT, BLOCK_CONTEXT, PK_SIZE, SK_SIZE, SIG_SIZE, address_for,
                      script_for, signature_hash, sign_input, serialize, sha256,
                      create_wallet, load_wallet, satoshis, RPC, deserialize, assemble_stake_block)


class PeerFramingTests(unittest.TestCase):
    class Socket:
        def __init__(self, data): self.data = bytearray(data)
        def recv(self, count):
            count = min(count, 3)
            out = bytes(self.data[:count]); del self.data[:count]; return out

    def test_fragmented_and_consecutive_frames(self):
        from pqpeer import frame, receive
        import time
        wire = frame("mnb", bytes(range(256))) + frame("verack", b"")
        sock = self.Socket(wire)
        self.assertEqual(receive(sock, time.monotonic() + 1), ("mnb", bytes(range(256))))
        self.assertEqual(receive(sock, time.monotonic() + 1), ("verack", b""))

    def test_invalid_frame_headers_and_checksum(self):
        from pqpeer import frame, receive, MAX_PAYLOAD
        import struct, time
        good = frame("mnp", b"abc")
        invalid = [b"bad!" + good[4:], good[:20] + b"bad!" + good[24:],
                   good[:4] + b"mnp\x00junk".ljust(12, b"\x00") + good[16:],
                   good[:16] + struct.pack("<I", MAX_PAYLOAD + 1) + good[20:24]]
        for data in invalid:
            with self.assertRaises(ValueError): receive(self.Socket(data), time.monotonic() + 1)

    def test_truncated_stream_and_command_bounds(self):
        from pqpeer import frame, receive, MAX_PAYLOAD
        import time
        for data in [b"", frame("mnb", b"abc")[:-1]]:
            with self.assertRaises(ConnectionError): receive(self.Socket(data), time.monotonic() + 1)
        for command in ["", "x" * 13, "bad\x00command"]:
            with self.assertRaises(ValueError): frame(command, b"")
        with self.assertRaises(ValueError): frame("mnb", b"x" * (MAX_PAYLOAD + 1))

    def test_peer_refuses_non_loopback(self):
        from pqpeer import Peer
        with patch("pqpeer.socket.create_connection") as connect:
            with self.assertRaises(ValueError): Peer(26942, 150, 1800000000, host="192.0.2.1")
            connect.assert_not_called()

    def test_version_message_legacy_wire_contract(self):
        from pqpeer import version_payload
        import struct
        data = version_payload(26942, 150, 1800000000)
        self.assertEqual(struct.unpack("<iQq", data[:20]), (70970, 0, 1800000000))
        self.assertEqual(data[28:44], bytes.fromhex("00000000000000000000ffff7f000001"))
        self.assertEqual(struct.unpack(">H", data[44:46])[0], 26942)
        self.assertEqual(struct.unpack("<i?", data[-5:]), (150, False))
        self.assertEqual(data[81:81 + data[80]], b"/FibercoinPQStage4:0.1/")


class GovernanceFeeTests(unittest.TestCase):
    def test_native_fee_commitment_and_exact_amount(self):
        from test_quorum import fee_transaction
        commitment = bytes(range(32)).hex()
        raw = []
        class FakeRPC:
            def call(self, method, *args):
                if method == "listunspent": return [{"txid": "11" * 32, "vout": 2, "amount": "50.01", "spendable": True}]
                if method == "signrawtransaction":
                    raw.append(args[0]); return {"complete": True, "hex": args[0]}
                if method == "sendrawtransaction": return "22" * 32
                raise AssertionError(method)
        self.assertEqual(fee_transaction(FakeRPC(), commitment), "22" * 32)
        tx = deserialize(bytes.fromhex(raw[0]))
        self.assertEqual(len(tx["vout"]), 1)
        self.assertEqual(tx["vout"][0]["value"], 50 * 100_000_000)
        self.assertEqual(tx["vout"][0]["script"], b"\x6a\x20" + bytes(range(32))[::-1])

    def test_fee_requires_mature_available_funds(self):
        from test_quorum import fee_transaction
        class FakeRPC:
            def call(self, method, *args):
                if method == "listunspent": return [{"txid": "11" * 32, "vout": 0, "amount": "49"}]
                raise AssertionError("Signing must not occur without funds")
        with self.assertRaises(ValueError): fee_transaction(FakeRPC(), "11" * 32)

    def test_fee_rejects_malformed_target_before_rpc(self):
        from test_quorum import fee_transaction
        class FakeRPC:
            def call(self, *args): raise AssertionError("Malformed commitment must not reach RPC")
        for target in ["11", "zz" * 32]:
            with self.assertRaises(ValueError): fee_transaction(FakeRPC(), target)


class PQTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.crypto = Crypto()
        cls.pk, cls.sk = cls.crypto.keypair()
        cls.script = cls.crypto.script(cls.pk)

    def transaction(self):
        return {"version": 1, "vin": [{"txid": "00" * 31 + "01", "vout": 0}],
                "vout": [{"value": 100_000_000, "script": b"\x51"}]}

    def test_key_sizes_and_public_key_commitment(self):
        self.assertEqual((len(self.pk), len(self.sk)), (PK_SIZE, SK_SIZE))
        self.assertEqual(self.script, PREFIX + sha256(self.pk))
        self.assertEqual(len(self.script), 44)

    def test_valid_spend(self):
        tx = self.transaction()
        sign_input(tx, 0, self.pk, self.sk, self.crypto)
        self.assertTrue(self.crypto.check(self.script, tx["vin"][0]["script"], signature_hash(tx, 0, self.script)))
        self.assertGreater(len(serialize(tx)), 3733)

    def test_fixed_sighash_vector_shared_with_core_tests(self):
        script = PREFIX + bytes(range(32))
        self.assertEqual(signature_hash(self.transaction(), 0, script).hex(),
                         "e1dd6e4e0b86527437e20aa88315e62520c61ca561e9f1c2331a2542f11beba0")

    def test_tampered_transaction_fields_rejected(self):
        tx = self.transaction()
        sign_input(tx, 0, self.pk, self.sk, self.crypto)
        auth = tx["vin"][0]["script"]
        mutations = [lambda t: t.update(version=2), lambda t: t.update(locktime=1),
                     lambda t: t["vout"][0].update(value=99_999_999),
                     lambda t: t["vout"][0].update(script=b"\x00"),
                     lambda t: t["vin"][0].update(vout=1),
                     lambda t: t["vin"][0].update(txid="02" * 32),
                     lambda t: t["vin"][0].update(sequence=0xfffffffe)]
        for change in mutations:
            other = copy.deepcopy(tx)
            change(other)
            self.assertFalse(self.crypto.check(self.script, auth, signature_hash(other, 0, self.script)))

    def test_wrong_key_and_altered_signature_rejected(self):
        digest = sha256(b"message")
        pk, sk = self.crypto.keypair()
        signature = self.crypto.sign(sk, digest)
        self.assertFalse(self.crypto.check(self.script, b"\x01" + pk + signature, digest))
        signature = bytearray(self.crypto.sign(self.sk, digest))
        signature[300] ^= 1
        self.assertFalse(self.crypto.verify(self.pk, digest, bytes(signature)))

    def test_strict_authorization_encoding(self):
        digest = sha256(b"message")
        auth = b"\x01" + self.pk + self.crypto.sign(self.sk, digest)
        for bad in [b"", auth[:-1], auth + b"\0", b"\0" + auth[1:], b"\2" + auth[1:]]:
            self.assertFalse(self.crypto.check(self.script, bad, digest))
        for script in [b"", self.script[:-1], self.script + b"\0", b"\1" + self.script[1:]]:
            self.assertFalse(self.crypto.check(script, auth, digest))

    def test_invalid_crypto_sizes_and_null_pointers(self):
        digest = sha256(b"message")
        sig = self.crypto.sign(self.sk, digest)
        for pk, message, signature in [(self.pk[:-1], digest, sig), (self.pk, digest[:-1], sig),
                                        (self.pk, digest, sig[:-1]), (self.pk, digest, sig + b"\0")]:
            self.assertFalse(self.crypto.verify(pk, message, signature))
        self.assertEqual(self.crypto.lib.fbc_pq_keypair(None, PK_SIZE, None, SK_SIZE), 0)
        self.assertEqual(self.crypto.lib.fbc_pq_verify(None, PK_SIZE, None, 32, None, SIG_SIZE), 0)
        with self.assertRaises(ValueError):
            self.crypto.sign(self.sk[:-1], digest)

    def test_address_checksum_and_network(self):
        address = address_for(self.pk)
        self.assertEqual(script_for(address), self.script)
        for bad in [address[:-1], address + "0", address.replace("regtest", "main"), "FBC123"]:
            with self.assertRaises(ValueError):
                script_for(bad)

    def test_wallet_recovery_and_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.wallet.json"
            address = create_wallet(path, self.crypto)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            pk, sk = load_wallet(path, self.crypto)
            self.assertEqual(address_for(pk), address)
            self.assertTrue(self.crypto.verify(pk, b"0" * 32, self.crypto.sign(sk, b"0" * 32)))
            with self.assertRaises(FileExistsError):
                create_wallet(path, self.crypto)
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                load_wallet(path, self.crypto)

    def test_wallet_rejects_symlinks_and_mismatched_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "key.wallet.json"
            create_wallet(path, self.crypto)
            link = Path(directory) / "link.wallet.json"
            link.symlink_to(path)
            with self.assertRaises(OSError):
                load_wallet(link, self.crypto)
            doc = json.loads(path.read_text())
            doc["secret_key"] = self.sk.hex()
            path.write_text(json.dumps(doc))
            with self.assertRaises(ValueError):
                load_wallet(path, self.crypto)

    def test_rpc_refuses_other_networks(self):
        for chain in ["main", "test"]:
            with patch.object(RPC, "call", return_value={"chain": chain}):
                with self.assertRaises(ValueError):
                    RPC("fibercoin-cli", "/tmp/unused")

    def test_rpc_cli_null_output_and_other_results(self):
        rpc = object.__new__(RPC)
        rpc.command = ["fibercoin-cli", "-regtest"]
        for method, output, expected in [
            ("gettxout", "", None), ("gettxout", " \n", None),
            ("gettxout", "null\n", None),
            ("gettxout", '{"confirmations": 1}\n', {"confirmations": 1}),
            ("getblockcount", "42\n", 42),
            ("getnewaddress", "gExampleAddress\n", "gExampleAddress"),
            ("other_string_method", "", "")
        ]:
            with patch("pqwallet.subprocess.run", return_value=subprocess.CompletedProcess(
                    [], 0, stdout=output, stderr="")):
                self.assertEqual(rpc.call(method), expected)
        with patch("pqwallet.subprocess.run", side_effect=subprocess.CalledProcessError(
                1, ["fibercoin-cli"], stderr="connection refused")):
            with self.assertRaises(subprocess.CalledProcessError):
                rpc.call("gettxout")

    def test_amount_precision(self):
        self.assertEqual(satoshis("1.00000001"), 100000001)
        for amount in ["0", "-1", "NaN", "Infinity", "0.000000001", "21000001"]:
            with self.assertRaises(ValueError):
                satoshis(amount)

    def test_vendor_files_match_pinned_git_blobs(self):
        root = Path(__file__).resolve().parents[2] / "src/pq/pqclean"
        manifest = json.loads((root / "MANIFEST.json").read_text())
        for item in manifest["files"]:
            content = (root / item["path"]).read_bytes()
            actual = hashlib.sha1(b"blob " + str(len(content)).encode() + b"\0" + content).hexdigest()
            self.assertEqual(actual, item["git_blob_sha1"], item["path"])

    def test_openssl_interoperability_and_domain_separation(self):
        try:
            from cryptography.hazmat.primitives.asymmetric import mldsa
            from cryptography.exceptions import InvalidSignature
        except ImportError:
            if os.environ.get("FBC_PQ_REQUIRE_INTEROP"):
                self.fail("Install cryptography>=46 for mandatory interoperability checks")
            self.skipTest("cryptography with ML-DSA support is optional locally")
        digest = sha256(b"independent implementation interoperability")
        public = mldsa.MLDSA44PublicKey.from_public_bytes(self.pk)
        signature = self.crypto.sign(self.sk, digest)
        public.verify(signature, digest, context=CONTEXT)
        for context in [None, b"Fibercoin/main/pq-spend/v1", b"Fibercoin/test/pq-spend/v1"]:
            with self.assertRaises(InvalidSignature):
                public.verify(signature, digest, context=context)
        private = mldsa.MLDSA44PrivateKey.generate()
        pk = private.public_key().public_bytes_raw()
        signature = private.sign(digest, context=CONTEXT)
        self.assertTrue(self.crypto.verify(pk, digest, signature))
        self.assertFalse(self.crypto.verify(pk, digest, private.sign(digest)))

    def test_three_signature_domains_are_not_interchangeable(self):
        digest = sha256(b"same digest in different applications")
        for domain in range(3):
            signature = self.crypto.sign(self.sk, digest, domain)
            auth = b"\1" + self.pk + signature
            for other in range(3):
                self.assertEqual(self.crypto.verify(self.pk, digest, signature, other), domain == other)
                self.assertEqual(self.crypto.check(self.script, auth, digest, other), domain == other)
        with self.assertRaises(ValueError):
            self.crypto.sign(self.sk, digest, 99)
        self.assertFalse(self.crypto.verify(self.pk, digest, signature, 99))

    def test_stake_transaction_roundtrip_and_tampering(self):
        tx = self.transaction()
        tx["vout"] = [{"value": 0, "script": b""}, {"value": 500000000, "script": self.script}]
        sign_input(tx, 0, self.pk, self.sk, self.crypto, domain=1)
        raw = serialize(tx)
        self.assertEqual(serialize(deserialize(raw)), raw)
        auth = tx["vin"][0]["script"]
        digest = signature_hash(tx, 0, self.script)
        self.assertTrue(self.crypto.check(self.script, auth, digest, 1))
        self.assertFalse(self.crypto.check(self.script, auth, digest, 0))
        tx["vout"][1]["value"] += 1
        self.assertFalse(self.crypto.check(self.script, auth, signature_hash(tx, 0, self.script), 1))
        for bad in [b"", raw[:-1], raw + b"\0", raw[:4] + b"\xfd\x01\x00" + raw[5:]]:
            with self.assertRaises(ValueError):
                deserialize(bad)

    def test_block_merkle_root_and_authorization_encoding(self):
        cb = serialize(self.transaction())
        tx = self.transaction()
        tx["vout"][0]["value"] -= 1
        cs = serialize(tx)
        auth = b"\1" + self.pk + self.crypto.sign(self.sk, sha256(b"block"), 2)
        raw = assemble_stake_block(bytes(80), cb, cs, auth)
        from pqwallet import hash256, compact_size
        self.assertEqual(raw[36:68], hash256(hash256(cb) + hash256(cs)))
        self.assertTrue(raw.endswith(compact_size(len(auth)) + auth))
        self.assertEqual(raw[80], 2)

    def test_stake_and_block_openssl_interoperability(self):
        try:
            from cryptography.hazmat.primitives.asymmetric import mldsa
        except ImportError:
            if os.environ.get("FBC_PQ_REQUIRE_INTEROP"):
                self.fail("Install cryptography with ML-DSA support")
            self.skipTest("ML-DSA interoperability unavailable")
        digest = sha256(b"stake/block interoperability")
        public = mldsa.MLDSA44PublicKey.from_public_bytes(self.pk)
        private = mldsa.MLDSA44PrivateKey.generate()
        for domain, context in [(1, STAKE_CONTEXT), (2, BLOCK_CONTEXT)]:
            public.verify(self.crypto.sign(self.sk, digest, domain), digest, context=context)
            self.assertTrue(self.crypto.verify(private.public_key().public_bytes_raw(), digest,
                                               private.sign(digest, context=context), domain))

    def test_all_nine_domains_are_separate(self):
        digest = sha256(b"same bytes, nine different authorities")
        for domain in range(9):
            signature = self.crypto.sign(self.sk, digest, domain)
            for other in range(9):
                self.assertEqual(self.crypto.verify(self.pk, digest, signature, other), domain == other)

    def test_masternode_domains_openssl_interoperability(self):
        try:
            from cryptography.hazmat.primitives.asymmetric import mldsa
        except ImportError:
            if os.environ.get("FBC_PQ_REQUIRE_INTEROP"): self.fail("ML-DSA interoperability required")
            self.skipTest("ML-DSA interoperability unavailable")
        contexts = [b"register", b"ping", b"payment", b"budget", b"final", b"swift"]
        digest = sha256(b"native masternode authorization")
        public = mldsa.MLDSA44PublicKey.from_public_bytes(self.pk)
        private = mldsa.MLDSA44PrivateKey.generate()
        for domain, name in enumerate(contexts, 3):
            context = b"Fibercoin/regtest/pq-mn-" + name + b"/v1"
            public.verify(self.crypto.sign(self.sk, digest, domain), digest, context=context)
            self.assertTrue(self.crypto.verify(private.public_key().public_bytes_raw(), digest,
                                               private.sign(digest, context=context), domain))

    def test_external_masternode_owner_and_operator_roles(self):
        from pqmasternode import signed_request
        digest, ping = sha256(b"registration"), sha256(b"embedded ping")
        with tempfile.TemporaryDirectory() as directory:
            owner, operator = Path(directory) / "owner", Path(directory) / "operator"
            create_wallet(owner, self.crypto); create_wallet(operator, self.crypto)
            owner_pk, _ = load_wallet(owner, self.crypto)
            op_pk, _ = load_wallet(operator, self.crypto)
            response = {"domain": 3, "digest": digest.hex(), "ping_digest": ping.hex(), "hex": "00"}
            with patch("pqmasternode.call", return_value=response):
                result = signed_request(None, "registration", {}, operator, self.crypto, owner)
            self.assertTrue(self.crypto.verify(owner_pk, digest, bytes.fromhex(result["signature"]), 3))
            self.assertFalse(self.crypto.verify(op_pk, digest, bytes.fromhex(result["signature"]), 3))
            self.assertTrue(self.crypto.verify(op_pk, ping, bytes.fromhex(result["ping_signature"]), 4))
            self.assertFalse(self.crypto.verify(owner_pk, ping, bytes.fromhex(result["ping_signature"]), 4))
            self.assertNotIn("secret_key", json.dumps(result))
            with self.assertRaises(ValueError):
                signed_request(None, "registration", {}, operator, self.crypto)
            with patch("pqmasternode.call", return_value={**response, "domain": 4}):
                with self.assertRaises(ValueError):
                    signed_request(None, "registration", {}, operator, self.crypto, owner)


if __name__ == "__main__":
    unittest.main()
