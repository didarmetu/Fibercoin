#!/usr/bin/env python3
"""End-to-end test against a compiled prototype daemon in a fresh private chain.

Never attaches to an existing datadir. Never opens a P2P listener.
"""
import argparse
import copy
import json
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import time

from pqwallet import (Crypto, RPC, create_wallet, fund, spend, load_wallet,
                      script_for, sign_input, serialize, satoshis, stake, deserialize,
                      assemble_stake_block, compact_size, backup_wallet, restore_wallet)


def rejected(rpc, raw):
    try:
        rpc.call("sendrawtransaction", raw)
    except subprocess.CalledProcessError as error:
        # A connection error, missing RPC, or a fee policy failure must not
        # masquerade as successful signature enforcement.
        text = error.stderr.lower()
        if "script-verify" not in text and "script verification" not in text:
            raise AssertionError("Expected signature rejection, got: " + error.stderr) from error
        return
    raise AssertionError("Node accepted an invalid PQ spend")


def staking_checks(rpc, alice, recovered, crypto, passphrase=None):
    clock = int(time.time()) + 600
    while rpc.call("getblockcount") < 200:
        clock += 240
        rpc.call("setmocktime", clock)
        rpc.call("setgenerate", True, 1)
        height = rpc.call("getblockcount")
        if height % 25 == 0:
            print("Regtest staking setup: height", height, flush=True)
    candidate = stake(rpc, alice, recovered, 0, crypto, passphrase)
    raw = bytes.fromhex(candidate["hex"])
    tip = rpc.call("getbestblockhash")

    def reject_block(block):
        response = rpc.call("submitblock", block.hex())
        if response != "bad-block-signature":
            raise AssertionError("Expected block-signature rejection, got: " + str(response))
        assert rpc.call("getbestblockhash") == tip

    bad = bytearray(raw)
    bad[-1] ^= 1
    reject_block(bytes(bad))
    pk, sk = load_wallet(alice, crypto, passphrase)
    digest = bytes.fromhex(candidate["hash"])[::-1]
    auth_size = 1 + 1312 + 2420
    auth = b"\1" + pk + crypto.sign(sk, digest, domain=1)  # wrong signature domain
    reject_block(raw[:-auth_size] + auth)
    other_pk, other_sk = crypto.keypair()
    auth = b"\1" + other_pk + crypto.sign(other_sk, digest, domain=2)
    reject_block(raw[:-auth_size] + auth)
    bad = bytearray(raw)
    bad[76] ^= 1  # changed header nonce with the original signature
    reject_block(bytes(bad))

    # Verify coinstake failure independently from the block-signature checks.
    request = json.dumps({"txid": recovered, "vout": 0, "public_key": pk.hex()})
    template = rpc.call("getpqstakeblock", request)
    tx = deserialize(bytes.fromhex(template["coinstake"]))
    sign_input(tx, 0, pk, sk, crypto, domain=1)
    altered = bytearray(tx["vin"][0]["script"])
    altered[-1] ^= 1
    tx["vin"][0]["script"] = bytes(altered)
    invalid = assemble_stake_block(bytes.fromhex(template["header"]),
                                   bytes.fromhex(template["coinbase"]), serialize(tx))
    try:
        rpc.call("getpqblockdigest", invalid.hex())
    except subprocess.CalledProcessError as error:
        if "invalid protected coinstake signature or kernel" not in error.stderr.lower():
            raise AssertionError(error.stderr) from error
    else:
        raise AssertionError("Node accepted an invalid protected coinstake for block signing")

    response = rpc.call("submitblock", candidate["hex"])
    assert response in (None, ""), response
    assert rpc.call("getbestblockhash") == candidate["hash"]
    assert rpc.call("getblockcount") == 201
    assert rpc.call("gettxout", recovered, 0) is None
    assert rpc.call("gettxout", candidate["coinstake_txid"], 1)["confirmations"] == 1
    immature = spend(rpc, alice, candidate["coinstake_txid"], 1,
                     create_wallet(alice.with_name("stake-recipient.wallet.json"), crypto, passphrase), "0.01", crypto, passphrase)
    try:
        rpc.call("sendrawtransaction", immature)
    except subprocess.CalledProcessError as error:
        if "premature" not in error.stderr.lower():
            raise AssertionError("Expected immature stake rejection: " + error.stderr) from error
    else:
        raise AssertionError("Node accepted an immature coinstake output")
    rpc.call("invalidateblock", candidate["hash"])
    assert rpc.call("getblockcount") == 200
    assert rpc.call("gettxout", recovered, 0) is not None
    rpc.call("reconsiderblock", candidate["hash"])
    assert rpc.call("getbestblockhash") == candidate["hash"]
    assert rpc.call("gettxout", recovered, 0) is None
    return {"staking": "PASS", "stake_block": candidate["hash"], "height": 201,
            "forged_blocks_rejected": 4, "invalid_coinstake_rejected": 1,
            "immature_spend_rejected": True, "tip_reorganization": "PASS"}


def run(daemon, cli, test_staking=False, encrypted=False, watch=False):
    crypto = Crypto()
    passphrase = "regtest-only encrypted wallet passphrase" if encrypted else None
    with tempfile.TemporaryDirectory(prefix="fibercoin-pq-regtest-") as directory:
        root = Path(directory)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            rpc_port = sock.getsockname()[1]
        config = root / "fibercoin.conf"
        config.write_text("\n".join(["regtest=1", "server=1", "listen=0", "dnsseed=0", "discover=0",
                                    "connect=0", "upnp=0", "staking=0", "checkpoints=0", "txindex=1",
                                    "rpcbind=127.0.0.1", "rpcallowip=127.0.0.1", "rpcuser=pqregtest",
                                    "rpcpassword=" + secrets.token_hex(32), "rpcport=" + str(rpc_port), ""]))
        config.chmod(0o600)
        with (root / "node-output.log").open("w+") as log:
            node = subprocess.Popen([str(daemon.resolve()), "-datadir=" + str(root), "-regtest", "-keypool=100", "-printtoconsole"],
                                    stdout=log, stderr=subprocess.STDOUT)
            rpc = None
            try:
                deadline = time.monotonic() + 180
                while time.monotonic() < deadline:
                    if node.poll() is not None:
                        raise RuntimeError("Daemon exited before RPC was ready")
                    try:
                        rpc = RPC(cli, root)
                        break
                    except subprocess.CalledProcessError:
                        time.sleep(0.2)
                if rpc is None:
                    raise RuntimeError("Daemon RPC did not become ready")
                rpc.call("setgenerate", True, 40)
                assert rpc.call("getblockcount") == 40  # below the old 270,000 gate
                alice, bob = root / "alice.wallet.json", root / "bob.wallet.json"
                a = create_wallet(alice, crypto, passphrase)
                b = create_wallet(bob, crypto, passphrase)
                funding = rpc.call("sendrawtransaction", fund(rpc, a, "1", "0.01"))
                rpc.call("setgenerate", True, 1)
                utxo = rpc.call("gettxout", funding, 0)
                assert utxo["scriptPubKey"]["hex"] == script_for(a).hex()
                if watch:
                    assert not rpc.call("pqwatch", a)["watched"]
                    imported = rpc.call("pqwatch", a, "import")
                    assert imported["watched"] and imported["spendable"] is False
                    tracked = rpc.call("pqwatch", a, "rescan")
                    assert tracked["watched"] and tracked["spendable"] is False
                    assert satoshis(tracked["confirmed"]) == satoshis("1")
                    assert tracked["outputs"][0]["txid"] == funding
                    assert tracked["outputs"][0]["spendable"] is False
                    assert rpc.call("pqwatch", a, "rescan") == tracked
                    for invalid in (a[:-1] + ("0" if a[-1] != "0" else "1"), a.upper(), "mainnet:" + a):
                        try:
                            rpc.call("pqwatch", invalid, "import")
                        except subprocess.CalledProcessError as error:
                            assert "Invalid PQ" in error.stderr
                        else:
                            raise AssertionError("Invalid PQ address imported")
                    assert rpc.call("pqwatch", a) == tracked
                    rpc.call("pqwatch", b, "import")
                pk, sk = load_wallet(alice, crypto, passphrase)
                base = {"version": 1, "vin": [{"txid": funding, "vout": 0}],
                        "vout": [{"value": satoshis("0.99"), "script": script_for(b)}]}
                sign_input(base, 0, pk, sk, crypto)
                bad = copy.deepcopy(base)
                auth = bytearray(bad["vin"][0]["script"])
                auth[-1] ^= 1
                bad["vin"][0]["script"] = bytes(auth)
                rejected(rpc, serialize(bad).hex())
                bad = copy.deepcopy(base)
                bad["vout"][0]["value"] -= 1
                rejected(rpc, serialize(bad).hex())
                bad = copy.deepcopy(base)
                bad["vin"][0]["script"] += b"\0"
                rejected(rpc, serialize(bad).hex())
                wrong_pk, wrong_sk = crypto.keypair()
                bad = copy.deepcopy(base)
                sign_input(bad, 0, wrong_pk, wrong_sk, crypto)
                rejected(rpc, serialize(bad).hex())
                valid = spend(rpc, alice, funding, 0, b, "0.01", crypto, passphrase)
                payment = rpc.call("sendrawtransaction", valid)
                rpc.call("setgenerate", True, 1)
                assert rpc.call("gettxout", funding, 0) is None
                received = rpc.call("gettxout", payment, 0)
                assert received["scriptPubKey"]["hex"] == script_for(b).hex()
                assert satoshis(received["value"]) == satoshis("0.99")
                # In encrypted mode, actually restore to a separate key file
                # before spending: recovery must not silently reuse the original.
                recovered_wallet = bob
                if encrypted:
                    backup = root / "bob.backup.json"
                    recovered_wallet = root / "bob.restored.json"
                    assert backup_wallet(bob, backup, crypto, passphrase) == b
                    try:
                        restore_wallet(backup, recovered_wallet, crypto, "incorrect wallet passphrase")
                    except ValueError:
                        assert not recovered_wallet.exists()
                    else:
                        raise AssertionError("Wrong passphrase restored an encrypted backup")
                    assert restore_wallet(backup, recovered_wallet, crypto, passphrase) == b
                    assert recovered_wallet.read_bytes() == backup.read_bytes() == bob.read_bytes()
                if watch:
                    assert rpc.call("pqwatch", a)["outputs"] == []
                    tracked_b = rpc.call("pqwatch", b)
                    assert satoshis(tracked_b["confirmed"]) == satoshis("0.99")
                    assert tracked_b["outputs"][0]["txid"] == payment
                recovery = spend(rpc, recovered_wallet, payment, 0, a, "0.01", crypto, passphrase)
                recovered = rpc.call("sendrawtransaction", recovery)
                rpc.call("setgenerate", True, 1)
                assert rpc.call("gettxout", recovered, 0)["confirmations"] == 1
                result = {"result": "PASS", "height": rpc.call("getblockcount"),
                                  "funding": funding, "payment": payment, "recovered_payment": recovered,
                                  "invalid_spends_rejected": 4, "encrypted_wallets": encrypted}
                if encrypted:
                    result["encrypted_backup_restore"] = "PASS"
                if watch:
                    assert rpc.call("pqwatch", b)["outputs"] == []
                    before_restart = rpc.call("pqwatch", a)
                    assert satoshis(before_restart["confirmed"]) == satoshis("0.98")
                    rpc.call("stop")
                    node.wait(timeout=30)
                    node = subprocess.Popen([str(daemon.resolve()), "-datadir=" + str(root), "-regtest", "-keypool=100", "-printtoconsole"], stdout=log, stderr=subprocess.STDOUT)
                    deadline = time.monotonic() + 180
                    while True:
                        try:
                            rpc = RPC(cli, root)
                            break
                        except subprocess.CalledProcessError:
                            if node.poll() is not None or time.monotonic() >= deadline:
                                raise RuntimeError("Restart failed")
                            time.sleep(0.2)
                    assert rpc.call("pqwatch", a) == before_restart
                    assert rpc.call("pqwatch", b)["watched"]
                    result["native_watch_rescan_balance_restart"] = "PASS"
                if test_staking:
                    stake_wallet = alice
                    if encrypted:
                        alice_backup = root / "alice.backup.json"
                        stake_wallet = root / "alice.restored.json"
                        assert backup_wallet(alice, alice_backup, crypto, passphrase) == a
                        assert restore_wallet(alice_backup, stake_wallet, crypto, passphrase) == a
                    result.update(staking_checks(rpc, stake_wallet, recovered, crypto, passphrase))
                    if encrypted: result["encrypted_staking_from_restored_wallet"] = "PASS"
                print(json.dumps(result))
            except Exception:
                log.flush()
                log.seek(0)
                print(log.read()[-16000:])
                raise
            finally:
                if node.poll() is None:
                    if rpc is not None:
                        try:
                            rpc.call("stop")
                        except subprocess.SubprocessError:
                            pass
                    else:
                        node.terminate()
                    try:
                        node.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        node.kill()
                        node.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--daemon", type=Path, required=True)
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--staking", action="store_true", help="Also test protected staking at height 201")
    parser.add_argument("--encrypted", action="store_true", help="Use encrypted wallets and restore before spending")
    parser.add_argument("--watch", action="store_true", help="Test native PQ watch-only tracking and restart")
    args = parser.parse_args()
    run(args.daemon, args.cli, args.staking, args.encrypted, args.watch)
