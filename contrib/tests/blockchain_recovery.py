#!/usr/bin/env python3

import hashlib
import base64
import json
import socket
import urllib.request
import urllib.error
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path


DAEMON = Path(
    os.environ.get("FIBERCOIND", "src/fibercoind")
).resolve()


class BlockchainRecoveryTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(
            prefix="fibercoin-recovery-test-"
        )
        self.addCleanup(self.temp.cleanup)

        self.data = Path(self.temp.name)

        self.pending = (
            self.data /
            "blockchain-reconstruction.pending"
        )

        self.marker = (
            self.data /
            "blockchain-integrity.failed"
        )

        self.archive = (
            self.data /
            "blockchain-recovery-archive"
        )

    def run_daemon(self, *extra):
        result = subprocess.run(
            [
                str(DAEMON),
                "-datadir=" + str(self.data),
                "-daemon=0",
                "-server=0",
                "-listen=0",
                "-connect=0",
                "-dnsseed=0", "-discover=0", "-upnp=0",
                "-disablewallet",
                "-printtoconsole",
                *extra
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=60
        )

        log = self.data / "debug.log"

        output = result.stdout

        if log.exists():
            output += log.read_text(errors="replace")

        return result.returncode, output

    def wait_for_restricted_startup(self, *extra):
        # No external peers: recovery must not clear its marker merely
        # because fresh blockchain storage was successfully initialized.
        with (self.data / "test-console.log").open("w+") as console:
            proc = subprocess.Popen(
                [str(DAEMON), "-datadir=" + str(self.data),
                 "-daemon=0", "-server=0", "-listen=0", "-connect=0",
                 "-dnsseed=0", "-discover=0", "-upnp=0", "-listenonion=0", "-disablewallet",
                 "-printtoconsole", *extra],
                stdout=console, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline:
                    console.seek(0)
                    output = console.read()
                    if "Restricted blockchain recovery verification started" in output:
                        self.assertIsNone(proc.poll(), output)
                        self.assertTrue(self.marker.is_file())
                        return
                    if proc.poll() is not None:
                        self.fail("Daemon exited before restricted startup: " + output)
                    time.sleep(0.2)
                self.fail("Restricted startup timed out: " + output)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()

    def digest(self, path):
        return hashlib.sha256(
            path.read_bytes()
        ).hexdigest()

    def prepare_interrupted_recovery(self):
        self.pending.write_bytes(
            b"Blockchain reconstruction in progress\n"
        )

        self.marker.write_text(
            "Interrupted recovery test\n"
        )

        archived = self.archive / "blocks"
        archived.mkdir(parents=True)

        evidence = archived / "blk00000.dat"
        evidence.write_bytes(
            bytes.fromhex("a2abb1ac") +
            b"preserved-block-evidence"
        )

        return evidence

    def test_interrupted_reconstruction_blocks_startup(self):
        evidence = self.prepare_interrupted_recovery()
        before = self.digest(evidence)

        status, output = self.run_daemon()

        self.assertNotEqual(status, 0)
        self.assertIn(
            "Interrupted blockchain reconstruction detected",
            output
        )

        self.assertTrue(self.pending.exists())
        self.assertTrue(self.marker.exists())
        self.assertEqual(self.digest(evidence), before)

    def test_interrupted_completion_without_integrity_marker(self):
        # Simulate a crash after removing the integrity marker but before
        # committing the final completion journal removal.
        evidence = self.prepare_interrupted_recovery()
        self.pending.write_bytes(b"Verified recovery completion pending\n")
        self.marker.unlink()
        before = self.digest(evidence)
        status, output = self.run_daemon()
        self.assertNotEqual(status, 0)
        self.assertIn("Interrupted blockchain reconstruction detected", output)
        self.assertTrue(self.pending.is_file())
        self.assertEqual(self.digest(evidence), before)

    def test_resync_cannot_bypass_interrupted_recovery(self):
        evidence = self.prepare_interrupted_recovery()
        before = self.digest(evidence)

        status, output = self.run_daemon("-resync=1")

        self.assertNotEqual(status, 0)
        self.assertIn(
            "Interrupted blockchain reconstruction detected",
            output
        )

        self.assertTrue(self.pending.exists())
        self.assertTrue(self.marker.exists())
        self.assertEqual(self.digest(evidence), before)

    def test_unsafe_integrity_marker_rejected(self):
        self.marker.mkdir()

        status, output = self.run_daemon()

        self.assertNotEqual(status, 0)
        self.assertIn(
            "Cannot determine blockchain recovery state",
            output
        )

        self.assertTrue(self.marker.is_dir())

    def test_automatic_reconstruction_preserves_evidence(self):
        self.marker.write_text("Synthetic integrity failure\n")
        blocks = self.data / "blocks"
        blocks.mkdir()
        evidence = blocks / "blk00000.dat"
        evidence.write_bytes(b"synthetic damaged blockchain evidence")
        before = self.digest(evidence)
        self.wait_for_restricted_startup()
        self.assertEqual(self.digest(self.archive / "blocks" / evidence.name), before)
        self.assertFalse(self.pending.exists())
        self.assertTrue(self.marker.is_file())

    def test_reconstruction_restart_preserves_archive(self):
        self.marker.write_text("Synthetic integrity failure\n")
        blocks = self.data / "blocks"
        blocks.mkdir()
        evidence = blocks / "blk00000.dat"
        evidence.write_bytes(b"original damaged blockchain")
        before = self.digest(evidence)
        self.wait_for_restricted_startup()
        archived = self.archive / "blocks" / evidence.name
        self.assertEqual(self.digest(archived), before)
        self.wait_for_restricted_startup()
        self.assertEqual(self.digest(archived), before)
        self.assertTrue(self.marker.is_file())
        self.assertFalse(self.pending.exists())

    def test_disabled_automatic_reconstruction_retains_marker(self):
        self.marker.write_text("Synthetic integrity failure\n")
        self.wait_for_restricted_startup("-autorecovery=0")
        self.assertFalse(self.archive.exists())
        self.assertTrue(self.marker.is_file())

    def test_symlink_integrity_marker_rejected(self):
        target = self.data / "marker-target"
        target.write_text("unchanged evidence")
        self.marker.symlink_to(target)
        status, output = self.run_daemon()
        self.assertNotEqual(status, 0)
        self.assertIn("Cannot determine blockchain recovery state", output)
        self.assertEqual(target.read_text(), "unchanged evidence")

    def test_conflicting_reconstruction_options_preserve_storage(self):
        blocks = self.data / "blocks"
        blocks.mkdir()
        evidence = blocks / "blk00000.dat"
        evidence.write_bytes(b"original blockchain evidence")
        before = self.digest(evidence)
        status, output = self.run_daemon("-resync=1", "-reindex=1")
        self.assertNotEqual(status, 0)
        self.assertIn("Use either -resync or -reindex, not both", output)
        self.assertEqual(self.digest(evidence), before)
        self.assertFalse(self.archive.exists())
        self.assertFalse(self.pending.exists())

    def test_reconstruction_preserves_wallet_file(self):
        self.marker.write_text("Synthetic integrity failure\n")
        wallet = self.data / "wallet.dat"
        wallet.write_bytes(b"synthetic wallet evidence; never load this wallet")
        before = self.digest(wallet)
        self.wait_for_restricted_startup()
        self.assertEqual(self.digest(wallet), before)
        self.assertFalse((self.archive / "wallet.dat").exists())
        self.assertTrue(self.marker.is_file())

    def test_versioned_reconstruction_resumes_partial_move(self):
        evidence = self.prepare_interrupted_recovery()
        before = self.digest(evidence)

        chainstate = self.data / "chainstate"
        chainstate.mkdir()

        state = chainstate / "original-state.dat"
        state.write_bytes(b"preserved chainstate evidence")
        state_before = self.digest(state)

        self.pending.write_bytes(
            b"FBC-RECONSTRUCTION-V2:110\n"
        )

        self.wait_for_restricted_startup()

        self.assertEqual(self.digest(evidence), before)
        self.assertEqual(
            self.digest(
                self.archive / "chainstate" / state.name
            ),
            state_before
        )
        self.assertFalse(self.pending.exists())
        self.assertTrue(self.marker.is_file())

    def test_versioned_reconstruction_rejects_missing_evidence(self):
        evidence = self.prepare_interrupted_recovery()
        before = self.digest(evidence)

        self.pending.write_bytes(
            b"FBC-RECONSTRUCTION-V2:110\n"
        )

        status, output = self.run_daemon()

        self.assertNotEqual(status, 0)
        self.assertIn(
            "Reconstruction inventory mismatch", output
        )
        self.assertTrue(self.pending.is_file())
        self.assertTrue(self.marker.is_file())
        self.assertEqual(self.digest(evidence), before)

    def test_versioned_reconstruction_rejects_conflicting_storage(self):
        evidence = self.prepare_interrupted_recovery()
        before = self.digest(evidence)

        blocks = self.data / "blocks"
        blocks.mkdir()

        duplicate = blocks / "blk00000.dat"
        duplicate.write_bytes(b"conflicting block evidence")
        duplicate_before = self.digest(duplicate)

        self.pending.write_bytes(
            b"FBC-RECONSTRUCTION-V2:100\n"
        )

        status, output = self.run_daemon()

        self.assertNotEqual(status, 0)
        self.assertIn(
            "Reconstruction inventory mismatch", output
        )
        self.assertEqual(self.digest(evidence), before)
        self.assertEqual(
            self.digest(duplicate), duplicate_before
        )
        self.assertTrue(self.pending.is_file())
        self.assertTrue(self.marker.is_file())

    def test_versioned_reconstruction_rejects_invalid_inventory(self):
        evidence = self.prepare_interrupted_recovery()
        before = self.digest(evidence)

        self.pending.write_bytes(
            b"FBC-RECONSTRUCTION-V2:1X0\n"
        )

        status, output = self.run_daemon()

        self.assertNotEqual(status, 0)
        self.assertIn(
            "Invalid reconstruction inventory", output
        )
        self.assertEqual(self.digest(evidence), before)
        self.assertTrue(self.pending.is_file())
        self.assertTrue(self.marker.is_file())

    def test_interrupted_completion_resumes_restricted_verification(self):
        self.marker.write_text("Synthetic integrity failure\n")

        blocks = self.data / "blocks"
        blocks.mkdir()

        evidence = blocks / "blk00000.dat"
        evidence.write_bytes(b"original blockchain evidence")
        before = self.digest(evidence)

        self.wait_for_restricted_startup()

        archived = self.archive / "blocks" / evidence.name

        self.pending.write_bytes(
            b"Verified recovery completion pending\n"
        )
        self.marker.unlink()

        self.wait_for_restricted_startup()

        self.assertTrue(self.marker.is_file())
        self.assertFalse(self.pending.exists())
        self.assertEqual(self.digest(archived), before)

    def test_interrupted_completion_respects_disabled_recovery(self):
        self.marker.write_text("Synthetic integrity failure\n")

        blocks = self.data / "blocks"
        blocks.mkdir()

        evidence = blocks / "blk00000.dat"
        evidence.write_bytes(b"original blockchain evidence")
        before = self.digest(evidence)

        self.wait_for_restricted_startup()

        archived = self.archive / "blocks" / evidence.name

        self.pending.write_bytes(
            b"Verified recovery completion pending\n"
        )

        self.marker.unlink()

        status, output = self.run_daemon("-autorecovery=0")

        self.assertNotEqual(status, 0)
        self.assertIn(
            "Interrupted recovery completion requires verification",
            output
        )

        self.assertTrue(self.pending.is_file())
        self.assertEqual(self.digest(archived), before)

    def test_versioned_reconstruction_missing_original_storage(self):
        self.marker.write_text("Synthetic integrity failure\n")

        self.pending.write_bytes(
            b"FBC-RECONSTRUCTION-V2:110\n"
        )

        status, output = self.run_daemon()

        self.assertNotEqual(status, 0)
        self.assertIn(
            "Reconstruction inventory mismatch",
            output
        )

        self.assertTrue(self.marker.is_file())
        self.assertTrue(self.pending.is_file())
        self.assertFalse(self.archive.exists())

    def test_versioned_reconstruction_respects_disabled_recovery(self):
        evidence = self.prepare_interrupted_recovery()
        before = self.digest(evidence)

        self.pending.write_bytes(
            b"FBC-RECONSTRUCTION-V2:100\n"
        )

        status, output = self.run_daemon("-autorecovery=0")

        self.assertNotEqual(status, 0)
        self.assertIn(
            "Interrupted reconstruction requires recovery authorization",
            output
        )

        self.assertTrue(self.marker.is_file())
        self.assertTrue(self.pending.is_file())
        self.assertEqual(self.digest(evidence), before)


    def test_persistent_recovery_restricts_financial_rpc(self):
        self.marker.write_text(
            "Persistent financial recovery test\n"
        )

        marker_before = self.digest(self.marker)

        # Select a temporary loopback RPC port.
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]

        username = "recovery-test"
        password = os.urandom(24).hex()

        authorization = base64.b64encode(
            (username + ":" + password).encode()
        ).decode()

        def rpc(method, params=None):
            payload = json.dumps({
                "jsonrpc": "1.0",
                "id": "recovery-test",
                "method": method,
                "params": params or []
            }).encode()

            request = urllib.request.Request(
                "http://127.0.0.1:" + str(port),
                data=payload,
                headers={
                    "Authorization": "Basic " + authorization,
                    "Content-Type": "application/json"
                }
            )

            try:
                with urllib.request.urlopen(
                    request, timeout=5
                ) as response:
                    return json.loads(response.read())
            except urllib.error.HTTPError as error:
                return json.loads(error.read())

        with (self.data / "rpc-test-console.log").open("w+") as console:
            proc = subprocess.Popen(
                [
                    str(DAEMON),
                    "-datadir=" + str(self.data),
                    "-daemon=0",
                    "-server=1",
                    "-rpcuser=" + username,
                    "-rpcpassword=" + password,
                    "-rpcport=" + str(port),
                    "-rpcbind=127.0.0.1",
                    "-rpcallowip=127.0.0.1",
                    "-listen=0",
                    "-connect=0",
                    "-dnsseed=0",
                    "-discover=0",
                    "-upnp=0",
                    "-listenonion=0",
                    "-disablewallet",
                    "-autorecovery=0",
                    "-printtoconsole"
                ],
                stdout=console,
                stderr=subprocess.STDOUT
            )

            try:
                deadline = time.monotonic() + 60

                while time.monotonic() < deadline:
                    console.seek(0)
                    output = console.read()

                    if proc.poll() is not None:
                        self.fail(
                            "Restricted RPC daemon exited: " + output
                        )

                    if (
                        "Restricted blockchain recovery "
                        "verification started" in output
                    ):
                        try:
                            result = rpc("getblockcount")

                            if result.get("error") is None:
                                break
                        except (
                            OSError,
                            ValueError,
                            urllib.error.URLError
                        ):
                            pass

                    time.sleep(0.2)
                else:
                    self.fail(
                        "Restricted RPC startup timed out: " + output
                    )

                self.assertTrue(self.marker.is_file())

                # Only explicitly permitted diagnostic RPCs
                # remain available during persistent recovery.
                for method in (
                    "getblockchaininfo",
                    "getblockcount",
                    "getbestblockhash",
                    "getconnectioncount",
                    "getnetworkinfo",
                    "getpeerinfo"
                ):
                    result = rpc(method)
                    self.assertIsNone(result["error"], result)

                # These operations are deliberately excluded
                # from the persistent recovery RPC allowlist.
                restricted = [
                    ("getrawmempool", []),
                    ("createrawtransaction", [[], {}]),
                    ("sendrawtransaction", ["01000000000000000000",
                                            False, False]),
                    ("sendrawtransaction", ["01000000000000000000",
                                            False, True])
                ]

                for method, params in restricted:
                    result = rpc(method, params)

                    self.assertIsNone(result["result"], result)
                    self.assertIsNotNone(result["error"], result)

                    self.assertEqual(
                        result["error"]["code"], -1, result
                    )

                    self.assertEqual(
                        result["error"]["message"],
                        "Blockchain recovery required; RPC restricted",
                        result
                    )

                self.assertTrue(self.marker.is_file())
                self.assertEqual(
                    self.digest(self.marker), marker_before
                )

                self.assertFalse(
                    (self.data / "wallet.dat").exists()
                )

            finally:
                if proc.poll() is None:
                    proc.terminate()

                    try:
                        proc.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()

        self.assertTrue(self.marker.is_file())
        self.assertEqual(
            self.digest(self.marker), marker_before
        )

    def test_existing_archive_preserved(self):
        self.archive.mkdir()

        evidence = self.archive / "evidence.dat"
        evidence.write_bytes(b"original recovery evidence")

        before = self.digest(evidence)

        status, output = self.run_daemon("-resync=1")

        self.assertNotEqual(status, 0)
        self.assertIn(
            "Recovery archive already exists",
            output
        )

        self.assertEqual(self.digest(evidence), before)


if __name__ == "__main__":
    if not DAEMON.is_file():
        raise SystemExit(
            "Compiled Fibercoin daemon required: " +
            str(DAEMON)
        )

    unittest.main(verbosity=2)
