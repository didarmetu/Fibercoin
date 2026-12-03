#!/usr/bin/env python3
"""Native PQ masternode authentication on two isolated disposable regtest nodes.

Blocks and native wire messages are forwarded through authenticated localhost
RPC. This does not test the P2P inventory/relay transport or a voting quorum.
"""
import argparse
from contextlib import ExitStack
import copy
import json
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import time

from pqwallet import Crypto, RPC, create_wallet, fund, spend, load_wallet, script_for
from pqmasternode import call, signed_request


class Node:
    def __init__(self, root, daemon, cli, p2p=False):
        self.root, self.daemon, self.cli = root, daemon, cli
        self.p2p, self.port = p2p, None
        self.rpc = self.process = self.log = None

    def __enter__(self):
        return self.start()

    def start(self, clock=None):
        self.rpc = None
        self.root.mkdir(exist_ok=True)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]
        conf = self.root / "fibercoin.conf"
        network = ["listen=0"]
        if self.p2p:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0)); self.port = sock.getsockname()[1]
            while self.port == port:
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1", 0)); self.port = sock.getsockname()[1]
            network = ["listen=1", "listenonion=0", "bind=127.0.0.1:" + str(self.port), "port=" + str(self.port)]
        conf.write_text("\n".join(network + ["regtest=1", "server=1", "dnsseed=0", "discover=0", "connect=0",
                                  "staking=0", "upnp=0", "txindex=1", "keypool=100", "checkpoints=0",
                                  "rpcbind=127.0.0.1", "rpcallowip=127.0.0.1", "rpcuser=pqmn",
                                  "rpcpassword=" + secrets.token_hex(32), "rpcport=" + str(port), ""]))
        conf.chmod(0o600)
        self.log = (self.root / "output.log").open("a+")
        self.process = subprocess.Popen([str(self.daemon.resolve()), "-regtest", "-datadir=" + str(self.root), "-printtoconsole"],
                                        stdout=self.log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                if self.process.poll() is not None: raise RuntimeError("Daemon exited during startup")
                try:
                    self.rpc = RPC(self.cli, self.root)
                    if clock is not None: self.rpc.call("setmocktime", clock)
                    return self
                except subprocess.CalledProcessError:
                    time.sleep(0.2)
            raise RuntimeError("Daemon RPC startup timed out")
        except Exception:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *args):
        self.stop()

    def stop(self, require_clean=False):
        forced = False
        if self.process and self.process.poll() is None:
            if self.rpc:
                try: self.rpc.call("stop")
                except subprocess.SubprocessError: pass
            else:
                forced = True
                self.process.terminate()
            try: self.process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                forced = True
                self.process.kill(); self.process.wait(timeout=10)
        if self.log: self.log.close()
        if require_clean and (forced or not self.process or self.process.returncode != 0):
            raise RuntimeError("Clean daemon shutdown failed; persistence was not established")


def sync_blocks(source, destination):
    height = destination.call("getblockcount")
    target = source.call("getblockcount")
    while height < target:
        height += 1
        raw = source.call("getblock", source.call("getblockhash", height), False)
        result = destination.call("submitblock", raw)
        assert result in (None, ""), result
    assert destination.call("getbestblockhash") == source.call("getbestblockhash")


def run(daemon, cli):
    crypto = Crypto()
    with tempfile.TemporaryDirectory(prefix="fibercoin-pq-masternode-") as directory:
        root = Path(directory)
        nodes = []
        try:
            with ExitStack() as stack:
                a = stack.enter_context(Node(root / "node-a", daemon, cli)); nodes.append(a)
                b = stack.enter_context(Node(root / "node-b", daemon, cli)); nodes.append(b)
                rpc, peer = a.rpc, b.rpc
                owner, operator, replacement = root / "owner.wallet.json", root / "operator.wallet.json", root / "replacement.wallet.json"
                owner_addr = create_wallet(owner, crypto)
                create_wallet(operator, crypto); create_wallet(replacement, crypto)
                clock = int(time.time()) + 600

                def set_time(value):
                    rpc.call("setmocktime", value); peer.call("setmocktime", value)

                set_time(clock)
                rpc.call("setgenerate", True, 40)
                funding = rpc.call("sendrawtransaction", fund(rpc, owner_addr, "10000", "0.01"))
                for _ in range(8):
                    clock += 60; set_time(clock); rpc.call("setgenerate", True, 1)
                sync_blocks(rpc, peer)
                fields = {"txid": funding, "vout": 0, "address": "127.0.0.1:26942"}
                rejected_count = 0

                def reject(request, node=rpc, expected=None):
                    nonlocal rejected_count
                    try: call(node, request)
                    except subprocess.CalledProcessError as error:
                        text = error.stderr.lower()
                        if "error" not in text or (expected and expected.lower() not in text):
                            raise AssertionError("Unexpected failure: " + error.stderr) from error
                        rejected_count += 1
                        return
                    raise AssertionError("Invalid native masternode message was accepted")

                def submit_both(request):
                    request = {**request, "action": "submit"}
                    result = call(rpc, request)
                    assert result["verified"] and result["applied"]
                    forwarded = {"action": "submit", "kind": request["kind"], "hex": result["hex"]}
                    copied = call(peer, forwarded)
                    assert copied["verified"] and copied["applied"]
                    return result

                registration = signed_request(rpc, "registration", fields, operator, crypto, owner)
                bad = {**registration, "action": "submit"}
                bad["signature"] = "00" * 2420
                reject(bad, expected="registration authorization")
                bad = {**registration, "action": "submit", "ping_signature": "00" * 2420}
                reject(bad, expected="registration authorization")
                reject({**registration, "action": "submit", "signature": "00" * 65}, expected="signature size")
                status_request = {**fields, "action": "status"}
                assert not call(rpc, status_request)["registered"]
                accepted = submit_both(registration)
                reject({"action": "submit", "kind": "registration", "hex": accepted["hex"]}, expected="replay")
                status = call(rpc, status_request)
                assert status["live"] and status["payee"] == script_for(owner_addr).hex()
                assert status["operator"] == load_wallet(operator, crypto)[0].hex()

                clock += 2400; set_time(clock)
                ping = signed_request(rpc, "ping", fields, operator, crypto)
                bad = {**ping, "action": "submit", "signature": "00" * 65}
                reject(bad, expected="signature size")
                ping_result = submit_both(ping)
                reject({"action": "submit", "kind": "ping", "hex": ping_result["hex"]}, expected="replay")
                last_ping = clock
                while rpc.call("getblockcount") < 150:
                    clock += 60; set_time(clock); rpc.call("setgenerate", True, 1)
                    if rpc.call("getblockcount") % 10 == 0:
                        sync_blocks(rpc, peer)
                        if clock - last_ping >= 540:
                            submit_both(signed_request(rpc, "ping", fields, operator, crypto)); last_ping = clock
                sync_blocks(rpc, peer)
                print("Two-node masternode setup: height 150", flush=True)
                payment_fields = {**fields, "height": 151}
                payment = signed_request(rpc, "payment", payment_fields, operator, crypto)
                wrong_key = signed_request(rpc, "payment", payment_fields, replacement, crypto)
                reject({**wrong_key, "action": "verify"}, expected="payment authorization")
                payment_result = submit_both(payment)
                submit_both(signed_request(rpc, "payment", {**fields, "height": 152}, operator, crypto))
                alternate_payee = create_wallet(root / "other-payee.wallet.json", crypto)
                alternate = signed_request(rpc, "payment", {**payment_fields, "payee": script_for(alternate_payee).hex()}, operator, crypto)
                reject({**alternate, "action": "submit"}, expected="duplicate-height")

                verified_kinds = []
                for kind, extra in [("budget", {"target": "11" * 32, "vote": 1}),
                                    ("final", {"target": "22" * 32}),
                                    ("swift", {"target": "33" * 32, "height": 150})]:
                    request = signed_request(rpc, kind, {**fields, **extra}, operator, crypto)
                    assert call(rpc, request)["verified"] and not call(peer, request)["applied"]
                    verified_kinds.append(kind)
                    reject({**request, "signature": "00" * 2420, "skip_legacy_check": True}, expected="authorization")
                    if kind != "swift":
                        reject({**request, "action": "submit"}, expected="unknown")

                # Owner-authorized A -> B -> A rotations change the signed epoch.
                for new_operator in [replacement, operator]:
                    clock += 601; set_time(clock)
                    updated = signed_request(rpc, "registration", fields, new_operator, crypto, owner)
                    submit_both(updated)
                    reject({"action": "verify", "kind": "payment", "hex": payment_result["hex"]}, expected="payment authorization")
                    fresh = signed_request(rpc, "payment", payment_fields, new_operator, crypto)
                    assert call(rpc, fresh)["verified"] and not call(peer, fresh)["applied"]

                fresh_requests = []
                for kind, extra in [("ping", {}), ("payment", {"height": 153}),
                                    ("budget", {"target": "44" * 32, "vote": 1}),
                                    ("final", {"target": "55" * 32}),
                                    ("swift", {"target": "66" * 32, "height": 150})]:
                    fresh_requests.append(signed_request(rpc, kind, {**fields, **extra}, operator, crypto))
                raw = spend(rpc, owner, funding, 0, alternate_payee, "0.01", crypto)
                rpc.call("sendrawtransaction", raw)
                clock += 60; set_time(clock); rpc.call("setgenerate", True, 1); sync_blocks(rpc, peer)
                assert not call(rpc, status_request)["live"] and not call(peer, status_request)["live"]
                for request in fresh_requests:
                    reject(request, expected="no live protected registration")
                print(json.dumps({"result": "PASS", "masternode_authentication": "PASS", "independent_nodes": 2,
                                  "native_registration_and_ping": "PASS", "native_payment_votes": "PASS",
                                  "budget_final_swift_authorization_verified": verified_kinds,
                                  "governance_votes_counted": False, "p2p_relay_tested": False,
                                  "operator_rotation_A_B_A": "PASS", "spent_collateral_revocation": "PASS",
                                  "invalid_or_replayed_messages_rejected": rejected_count,
                                  "height": rpc.call("getblockcount")}))
        except Exception:
            for node in nodes:
                path = node.root / "output.log"
                if path.exists(): print(path.read_text(errors="replace")[-8000:])
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--daemon", type=Path, required=True)
    parser.add_argument("--cli", type=Path, required=True)
    args = parser.parse_args()
    run(args.daemon, args.cli)
