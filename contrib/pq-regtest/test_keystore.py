"""Encrypted external wallet regression tests; all keys/passwords are valueless fixtures."""
import copy
import errno
import json
import os
from pathlib import Path
import select
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from pqwallet import (Crypto, create_wallet, load_wallet, encrypt_wallet, backup_wallet,
                      restore_wallet, address_for, sha256, spend)
from pqkeystore import (FORMAT, MAX_FILE, seal, unlock, encode, read_document,
                        prompt_passphrase, write_new)

PHRASE = "valueless regtest encryption phrase"
OTHER = "different valueless regtest phrase"


class EncryptedWalletTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.crypto = Crypto()
        cls.pk, cls.sk = cls.crypto.keypair()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)

    def wallet(self, name="wallet.json"):
        path = self.root / name
        write_new(path, encode(seal(self.pk, self.sk, address_for(self.pk), PHRASE)))
        return path

    def test_encrypted_roundtrip_and_all_signature_domains(self):
        path = self.wallet()
        doc = json.loads(path.read_text())
        self.assertEqual(doc["format"], FORMAT)
        self.assertNotIn("secret_key", doc)
        self.assertNotIn(self.sk.hex(), path.read_text())
        pk, sk = load_wallet(path, self.crypto, PHRASE)
        self.assertEqual((pk, sk), (self.pk, self.sk))
        digest = sha256(b"encrypted wallet signing")
        for domain in range(9):
            self.assertTrue(self.crypto.verify(pk, digest, self.crypto.sign(sk, digest, domain), domain))
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(path.stat().st_nlink, 1)

    def test_random_salt_and_nonce_for_repeated_encryption(self):
        a = seal(self.pk, self.sk, address_for(self.pk), PHRASE)
        b = seal(self.pk, self.sk, address_for(self.pk), PHRASE)
        self.assertNotEqual(a["kdf"]["salt"], b["kdf"]["salt"])
        self.assertNotEqual(a["cipher"]["nonce"], b["cipher"]["nonce"])
        self.assertNotEqual(a["ciphertext"], b["ciphertext"])
        self.assertEqual(unlock(a, PHRASE), unlock(b, PHRASE))

    def test_wrong_passphrase_does_not_create_backup_or_restore(self):
        path = self.wallet(); original = path.read_bytes()
        for operation in [backup_wallet, restore_wallet]:
            out = self.root / (operation.__name__ + ".json")
            with self.assertRaisesRegex(ValueError, "Wrong passphrase"):
                operation(path, out, self.crypto, OTHER)
            self.assertFalse(out.exists())
        self.assertEqual(path.read_bytes(), original)

    def test_metadata_nonce_salt_and_ciphertext_are_authenticated(self):
        doc = seal(self.pk, self.sk, address_for(self.pk), PHRASE)
        mutations = [lambda d: d.update(address=d["address"] + "x"),
                     lambda d: d.update(public_key=(bytes([self.pk[0] ^ 1]) + self.pk[1:]).hex()),
                     lambda d: d["cipher"].update(nonce="00" * 12),
                     lambda d: d["kdf"].update(salt="00" * 16),
                     lambda d: d.update(ciphertext=(bytes([int(d["ciphertext"][:2], 16) ^ 1]).hex() + d["ciphertext"][2:]))]
        for mutate in mutations:
            changed = copy.deepcopy(doc); mutate(changed)
            with self.assertRaisesRegex(ValueError, "Wrong passphrase"):
                unlock(changed, PHRASE)

    def test_untrusted_kdf_costs_rejected_before_derivation(self):
        doc = seal(self.pk, self.sk, address_for(self.pk), PHRASE)
        for field, value in [("n", 2 ** 30), ("r", 1024), ("p", True), ("n", 1.0)]:
            changed = copy.deepcopy(doc); changed["kdf"][field] = value
            with patch("pqkeystore._support") as support:
                with self.assertRaises(ValueError): unlock(changed, PHRASE)
                support.assert_not_called()

    def test_schema_and_cipher_bounds_rejected_before_derivation(self):
        doc = seal(self.pk, self.sk, address_for(self.pk), PHRASE)
        for mutate in [lambda d: d.update(secret_key="unexpected"),
                       lambda d: d.update(network="main"),
                       lambda d: d.update(algorithm="other"),
                       lambda d: d["cipher"].update(name="AES-128-GCM"),
                       lambda d: d.update(ciphertext="00"),
                       lambda d: d["kdf"].update(salt="00")]:
            changed = copy.deepcopy(doc); mutate(changed)
            with patch("pqkeystore._support") as support:
                with self.assertRaises(ValueError): unlock(changed, PHRASE)
                support.assert_not_called()

    def test_backup_restore_is_byte_exact_and_recovers_same_keys(self):
        source = self.wallet(); backup, restored = self.root / "backup.json", self.root / "restored.json"
        self.assertEqual(backup_wallet(source, backup, self.crypto, PHRASE), address_for(self.pk))
        self.assertEqual(restore_wallet(backup, restored, self.crypto, PHRASE), address_for(self.pk))
        self.assertEqual(source.read_bytes(), backup.read_bytes())
        self.assertEqual(backup.read_bytes(), restored.read_bytes())
        self.assertEqual(load_wallet(restored, self.crypto, PHRASE), (self.pk, self.sk))
        self.assertEqual(stat.S_IMODE(restored.stat().st_mode), 0o600)

    def test_rekey_preserves_original_and_requires_new_password(self):
        source = self.wallet(); original = source.read_bytes(); out = self.root / "rekeyed.json"
        self.assertEqual(encrypt_wallet(source, out, self.crypto, OTHER, PHRASE), address_for(self.pk))
        self.assertEqual(source.read_bytes(), original)
        self.assertNotEqual(source.read_bytes(), out.read_bytes())
        with self.assertRaises(ValueError): load_wallet(out, self.crypto, PHRASE)
        self.assertEqual(load_wallet(out, self.crypto, OTHER), (self.pk, self.sk))
        self.assertEqual(load_wallet(source, self.crypto, PHRASE), (self.pk, self.sk))

    def test_legacy_conversion_preserves_keys_and_plaintext_original(self):
        source, out = self.root / "legacy.json", self.root / "converted.json"
        create_wallet(source, self.crypto)
        keys = load_wallet(source, self.crypto); original = source.read_bytes()
        self.assertEqual(encrypt_wallet(source, out, self.crypto, PHRASE), address_for(keys[0]))
        self.assertEqual(load_wallet(out, self.crypto, PHRASE), keys)
        self.assertEqual(source.read_bytes(), original)
        with self.assertRaises(ValueError): backup_wallet(source, self.root / "not-encrypted.json", self.crypto)

    def test_encrypted_key_consistency_is_checked(self):
        _, other_sk = self.crypto.keypair()
        path = self.root / "mismatch.json"
        write_new(path, encode(seal(self.pk, other_sk, address_for(self.pk), PHRASE)))
        with self.assertRaisesRegex(ValueError, "do not match"): load_wallet(path, self.crypto, PHRASE)

    def test_destinations_never_overwritten_or_followed(self):
        source = self.wallet(); out = self.root / "existing.json"; out.write_bytes(b"preserve this")
        with self.assertRaises(FileExistsError): backup_wallet(source, out, self.crypto, PHRASE)
        self.assertEqual(out.read_bytes(), b"preserve this")
        destination = self.root / "dangling.json"; referent = self.root / "absent.json"
        destination.symlink_to(referent)
        with self.assertRaises(FileExistsError): backup_wallet(source, destination, self.crypto, PHRASE)
        self.assertFalse(referent.exists())
        self.assertFalse(list(self.root.glob(".pq-wallet-*")))

    def test_source_symlinks_and_hardlinks_rejected(self):
        source = self.wallet(); link = self.root / "link.json"; link.symlink_to(source)
        with self.assertRaises(OSError): load_wallet(link, self.crypto, PHRASE)
        hard = self.root / "hard.json"; os.link(source, hard)
        with self.assertRaisesRegex(ValueError, "hard links"): load_wallet(source, self.crypto, PHRASE)

    def test_file_permissions_size_json_and_fifo_bounds(self):
        source = self.wallet(); source.chmod(0o644)
        with self.assertRaises(ValueError): load_wallet(source, self.crypto, PHRASE)
        source.chmod(0o400)
        self.assertEqual(load_wallet(source, self.crypto, PHRASE), (self.pk, self.sk))
        source.chmod(0o600); source.write_bytes(b"x" * (MAX_FILE + 1))
        with self.assertRaisesRegex(ValueError, "too large"): read_document(source)
        source.write_text('{"format":"a","format":"b"}')
        with self.assertRaisesRegex(ValueError, "Duplicate"): read_document(source)
        fifo = self.root / "fifo"; os.mkfifo(fifo, 0o600)
        with self.assertRaises(ValueError): read_document(fifo)

    def test_password_policy_and_terminal_refusal(self):
        for phrase in ["short", "a" * 1025, None]:
            with self.assertRaises(ValueError): seal(self.pk, self.sk, address_for(self.pk), phrase)
        with patch("pqkeystore.sys.stdin.isatty", return_value=False), patch("pqkeystore.getpass.getpass") as prompt:
            with self.assertRaisesRegex(ValueError, "interactive terminal"): prompt_passphrase()
            prompt.assert_not_called()
        with patch("pqkeystore.sys.stdin.isatty", return_value=True), patch("pqkeystore.getpass.getpass", side_effect=[PHRASE, OTHER]):
            with self.assertRaisesRegex(ValueError, "do not match"): prompt_passphrase(confirm=True)

    def test_wrong_password_prevents_signer_rpc(self):
        source = self.wallet()
        with patch("pqwallet.RPC.call") as rpc:
            with self.assertRaises(ValueError): spend(None, source, "11" * 32, 0, address_for(self.pk), "0.01", self.crypto, OTHER)
            rpc.assert_not_called()

    def test_encrypted_owner_and_operator_are_signed_locally(self):
        from pqmasternode import signed_request
        owner, operator = self.wallet("owner.json"), self.root / "operator.json"
        create_wallet(operator, self.crypto, OTHER); op_pk, _ = load_wallet(operator, self.crypto, OTHER)
        template = {"domain": 3, "hex": "00", "digest": "11" * 32, "ping_digest": "22" * 32}
        with patch("pqmasternode.call", return_value=template):
            result = signed_request(None, "registration", {}, operator, self.crypto, owner, OTHER, PHRASE)
        self.assertTrue(self.crypto.verify(self.pk, bytes.fromhex(template["digest"]), bytes.fromhex(result["signature"]), 3))
        self.assertTrue(self.crypto.verify(op_pk, bytes.fromhex(template["ping_digest"]), bytes.fromhex(result["ping_signature"]), 4))
        for name in ["secret_key", "passphrase", "password"]: self.assertNotIn(name, result)

    def cli_tty(self, arguments, answers):
        import pty
        pid, fd = pty.fork()
        if pid == 0:
            os.execv(sys.executable, [sys.executable, str(Path(__file__).with_name("pqwallet.py")), *arguments])
        output, sent, status, done, cursor = b"", 0, None, False, 0
        deadline = time.monotonic() + 20
        try:
            while time.monotonic() < deadline:
                ready, _, _ = select.select([fd], [], [], 0.1)
                if ready:
                    try: chunk = os.read(fd, 65536)
                    except OSError as error:
                        if error.errno == errno.EIO: break
                        raise
                    if not chunk: break
                    output += chunk
                    while sent < len(answers):
                        position = output.find(answers[sent][0], cursor)
                        if position < 0: break
                        cursor = position + len(answers[sent][0])
                        os.write(fd, answers[sent][1].encode() + b"\n"); sent += 1
            while time.monotonic() < deadline:
                reaped, status = os.waitpid(pid, os.WNOHANG)
                if reaped: done = True; break
                time.sleep(0.01)
            self.assertTrue(done, "Wallet CLI timed out")
            self.assertEqual(os.waitstatus_to_exitcode(status), 0, output.decode(errors="replace"))
            self.assertEqual(sent, len(answers))
            return output.decode()
        finally:
            os.close(fd)
            if not done:
                os.kill(pid, signal.SIGKILL); os.waitpid(pid, 0)

    def test_cli_new_and_info_use_hidden_terminal_input(self):
        path = self.root / "cli.json"
        output = self.cli_tty(["new", "--wallet", str(path)],
                              [(b"Wallet passphrase: ", PHRASE), (b"Confirm wallet passphrase: ", PHRASE)])
        self.assertNotIn(PHRASE, output)
        self.assertEqual(json.loads(path.read_text())["format"], FORMAT)
        output = self.cli_tty(["info", "--wallet", str(path)], [(b"Wallet passphrase: ", PHRASE)])
        self.assertNotIn(PHRASE, output)
        self.assertIn('"encrypted": true', output)
        self.assertNotIn('"secret_key"', output)

    def test_cli_encrypt_backup_restore_and_rekey(self):
        legacy, encrypted = self.root / "legacy-cli.json", self.root / "encrypted-cli.json"
        backup, restored, rekeyed = self.root / "backup-cli.json", self.root / "restored-cli.json", self.root / "rekeyed-cli.json"
        create_wallet(legacy, self.crypto)
        keys = load_wallet(legacy, self.crypto)
        for command, source, target, answers in [
            ("encrypt", legacy, encrypted, [(b"Wallet passphrase: ", PHRASE), (b"Confirm wallet passphrase: ", PHRASE)]),
            ("backup", encrypted, backup, [(b"Wallet passphrase: ", PHRASE)]),
            ("restore", backup, restored, [(b"Wallet passphrase: ", PHRASE)]),
            ("rekey", restored, rekeyed, [(b"Wallet passphrase: ", PHRASE), (b"Wallet passphrase: ", OTHER),
                                         (b"Confirm wallet passphrase: ", OTHER)])]:
            output = self.cli_tty([command, "--wallet", str(source), "--out", str(target)], answers)
            self.assertNotIn(PHRASE, output); self.assertNotIn(OTHER, output)
            self.assertIn('"encrypted": true', output)
        self.assertEqual(load_wallet(rekeyed, self.crypto, OTHER), keys)
        self.assertEqual(load_wallet(legacy, self.crypto), keys)

    def test_cli_new_refuses_piped_passphrase(self):
        out = self.root / "piped.json"
        result = subprocess.run([sys.executable, str(Path(__file__).with_name("pqwallet.py")), "new", "--wallet", str(out)],
                                input=PHRASE + "\n", capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("interactive terminal", result.stderr)
        self.assertNotIn(PHRASE, result.stdout + result.stderr)
        self.assertFalse(out.exists())
