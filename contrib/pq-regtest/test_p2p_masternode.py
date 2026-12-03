#!/usr/bin/env python3
"""Stage four: real localhost P2P relay, clean restarts and tip disconnections.

Only node A receives injected native messages. Node B learns registrations,
pings and votes through the daemon inventory/getdata relay, never RPC submit.
"""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import tempfile
import time

from pqwallet import Crypto, create_wallet, fund, spend, load_wallet, script_for
from pqmasternode import call, signed_request
from pqpeer import Peer
from test_masternode import Node, sync_blocks


def wait_for(description, predicate, timeout=45):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result: return result
        time.sleep(0.1)
    raise AssertionError("Timed out waiting for " + description)


def corrupt_authorization(wire, public_key):
    data = bytearray.fromhex(wire)
    prefix = b"\x01" + public_key
    if data.count(prefix) != 1:
        raise ValueError("Expected exactly one native operator authorization")
    position = data.index(prefix) + len(prefix)
    data[position] ^= 1
    return bytes(data)


def corrupt_owner(wire):
    data = bytearray.fromhex(wire)
    marker = b"FBCMNR01"
    if data.count(marker) != 1: raise ValueError("Expected one native registration proof")
    data[data.index(marker) + len(marker) + 2 * 1312] ^= 1
    return bytes(data)


def run(daemon, cli):
    crypto = Crypto()
    with tempfile.TemporaryDirectory(prefix="fibercoin-pq-p2p-stage4-") as directory:
        root = Path(directory)
        nodes = []
        try:
            with ExitStack() as stack:
                a = stack.enter_context(Node(root / "a", daemon, cli, p2p=True)); nodes.append(a)
                b = stack.enter_context(Node(root / "b", daemon, cli, p2p=True)); nodes.append(b)
                owner, operator, replacement = root / "owner.json", root / "operator.json", root / "replacement.json"
                address = create_wallet(owner, crypto)
                create_wallet(operator, crypto); create_wallet(replacement, crypto)
                operator_pk = load_wallet(operator, crypto)[0]
                replacement_pk = load_wallet(replacement, crypto)[0]
                receiver = create_wallet(root / "receiver.json", crypto)
                clock = int(time.time()) - 110 * 60

                def set_time():
                    for node in nodes: node.rpc.call("setmocktime", clock)

                set_time()
                a.rpc.call("setgenerate", True, 40)
                funding = a.rpc.call("sendrawtransaction", fund(a.rpc, address, "10000", "0.01"))
                for _ in range(110):
                    clock += 60; set_time(); a.rpc.call("setgenerate", True, 1)
                sync_blocks(a.rpc, b.rpc)  # bootstrap only, before all message tests
                fields = {"txid": funding, "vout": 0, "address": "127.0.0.1:26942"}

                def status(node, **extra):
                    return call(node.rpc, {**fields, **extra, "action": "status"})

                def connected():
                    target = "127.0.0.1:" + str(b.port)
                    return any(p.get("addr") == target and p.get("version", 0) >= 70970
                               for p in a.rpc.call("getpeerinfo"))

                def connect():
                    a.rpc.call("addnode", "127.0.0.1:" + str(b.port), "onetry")
                    wait_for("daemon-to-daemon P2P connection", connected)

                def complete(kind, extra=None, op=operator, owner_file=None):
                    request = signed_request(a.rpc, kind, {**fields, **(extra or {})}, op, crypto, owner_file)
                    # This performs signature verification only. Neither node receives
                    # an RPC submit for registrations, pings or payment votes here.
                    result = call(a.rpc, request)
                    assert result["verified"] and not result["applied"]
                    return result["hex"]

                def assert_same_epoch(expected=None):
                    first, second = status(a), status(b)
                    assert first["live"] and second["live"] and first["epoch"] == second["epoch"]
                    if expected is not None: assert first["epoch"] == expected
                    return first["epoch"]

                connect()
                print("Stage-four P2P setup: two connected nodes at height 150", flush=True)
                peer = stack.enter_context(Peer(a.port, 150, clock))
                forged = replays = 0
                registration = complete("registration", owner_file=owner)
                # Same native inventory identity as the following valid registration.
                for invalid in [corrupt_owner(registration), corrupt_authorization(registration, operator_pk),
                                bytes.fromhex(registration)[:80]]:
                    peer.send("mnb", invalid); peer.barrier()
                    assert not status(a)["registered"] and not status(b)["registered"]
                    forged += 1
                peer.send("mnb", bytes.fromhex(registration)); peer.barrier()
                wait_for("registration inventory/getdata relay to node B", lambda: status(b)["live"])
                epoch = assert_same_epoch()
                assert status(b)["payee"] == script_for(address).hex()
                peer.send("mnb", bytes.fromhex(registration)); peer.barrier()
                assert_same_epoch(epoch); replays += 1

                clock += 601; set_time()
                ping = complete("ping")
                before = [status(n)["ping_time"] for n in nodes]
                peer.send("mnp", corrupt_authorization(ping, operator_pk)); peer.barrier()
                assert [status(n)["ping_time"] for n in nodes] == before; forged += 1
                peer.send("mnp", bytes.fromhex(ping)); peer.barrier()
                wait_for("ping inventory/getdata relay", lambda: status(b)["ping_time"] == clock)
                assert status(a)["ping_time"] == clock
                peer.send("mnp", bytes.fromhex(ping)); peer.barrier()
                assert status(a)["ping_time"] == status(b)["ping_time"] == clock; replays += 1

                def votes(node, height): return status(node, height=height)["cached_payment_votes_at_height"]
                payment = complete("payment", {"height": 151})
                peer.send("mnw", corrupt_authorization(payment, operator_pk)); peer.barrier()
                assert votes(a, 151) == votes(b, 151) == 0; forged += 1
                peer.send("mnw", bytes.fromhex(payment)); peer.barrier()
                wait_for("payment vote inventory/getdata relay", lambda: votes(b, 151) == 1)
                assert votes(a, 151) == 1
                peer.send("mnw", bytes.fromhex(payment)); peer.barrier()
                assert votes(a, 151) == votes(b, 151) == 1; replays += 1
                payment2 = complete("payment", {"height": 152})
                peer.send("mnw", bytes.fromhex(payment2)); peer.barrier()
                wait_for("second payment vote relay", lambda: votes(b, 152) == 1)
                conflicting = complete("payment", {"height": 151, "payee": script_for(receiver).hex()})
                peer.send("mnw", bytes.fromhex(conflicting)); peer.barrier()
                assert votes(a, 151) == votes(b, 151) == 1; replays += 1

                # Rotation is itself propagated over P2P. Old epochs cannot
                # authorize messages even when an old key is selected again.
                for op, key in [(replacement, replacement_pk), (operator, operator_pk)]:
                    clock += 601; set_time()
                    rotated = complete("registration", op=op, owner_file=owner)
                    peer.send("mnb", bytes.fromhex(rotated)); peer.barrier()
                    wait_for("rotated operator relay", lambda: status(b).get("operator") == key.hex())
                    new_epoch = assert_same_epoch(); assert new_epoch != epoch; epoch = new_epoch
                    old_time = status(a)["registration_time"]
                    peer.send("mnb", bytes.fromhex(registration)); peer.send("mnp", bytes.fromhex(ping))
                    peer.barrier()
                    assert status(a)["registration_time"] == old_time; assert_same_epoch(epoch)
                    replays += 2

                # Node B is checked BEFORE reconnecting: no peer can refill its cache.
                b.stop(require_clean=True)
                b.start(clock)
                assert status(b)["live"] and status(b)["enabled"]
                assert status(b)["epoch"] == epoch and status(b)["operator"] == operator_pk.hex()
                assert votes(b, 151) == votes(b, 152) == 1
                assert status(b)["payee"] == script_for(address).hex()
                print("Clean restart: registration, operator and payment votes retained", flush=True)
                connect()
                clock += 601; set_time()
                resumed_ping = complete("ping")
                peer.send("mnp", bytes.fromhex(resumed_ping)); peer.barrier()
                wait_for("post-restart ping relay", lambda: status(b)["ping_time"] == clock)

                fresh = complete("ping")
                raw = spend(a.rpc, owner, funding, 0, receiver, "0.01", crypto)
                a.rpc.call("sendrawtransaction", raw)
                clock += 60; set_time(); a.rpc.call("setgenerate", True, 1)
                spend_block = a.rpc.call("getbestblockhash")
                wait_for("collateral spend block over P2P", lambda: b.rpc.call("getbestblockhash") == spend_block)
                for node in nodes:
                    state = status(node)
                    assert state["registered"] and not state["live"] and not state["enabled"]
                times = [status(n)["ping_time"] for n in nodes]
                peer.send("mnp", bytes.fromhex(fresh)); peer.barrier()
                assert [status(n)["ping_time"] for n in nodes] == times; forged += 1
                # Read/cleanup of mncache.dat must also retain the revoked proof.
                b.stop(require_clean=True); b.start(clock)
                assert status(b)["registered"] and not status(b)["live"]
                for node in nodes: node.rpc.call("invalidateblock", spend_block)
                for node in nodes:
                    state = status(node)
                    assert state["registered"] and state["live"] and state["enabled"] and state["epoch"] == epoch
                # Confirmed-chain ownership is restored even if the disconnected
                # spend is now in the mempool. This is deliberately chain-based.
                b.stop(require_clean=True); b.start(clock)
                assert status(b)["live"] and status(b)["epoch"] == epoch
                for node in nodes: node.rpc.call("reconsiderblock", spend_block)
                for node in nodes:
                    assert node.rpc.call("getbestblockhash") == spend_block
                    assert status(node)["registered"] and not status(node)["live"]
                # An old registration cannot resurrect spent collateral.
                peer.send("mnb", bytes.fromhex(registration)); peer.barrier()
                assert not status(a)["live"] and not status(b)["live"]; forged += 1
                print(json.dumps({"result": "PASS", "p2p_relay_tested": True,
                                  "registration_ping_payment_relay": "PASS", "native_message_rpc_submissions": 0,
                                  "clean_restart_persistence": "PASS", "restart_while_spent": "PASS",
                                  "tip_disconnect_restores_registration": "PASS", "tip_reconsider_revokes_registration": "PASS",
                                  "operator_rotation_A_B_A_over_p2p": "PASS",
                                  "forged_or_invalid_messages_no_state_change": forged,
                                  "replay_or_conflicting_messages_no_state_change": replays,
                                  "governance_quorum_tested": False, "height": a.rpc.call("getblockcount")}))
        except Exception:
            for node in nodes:
                log = node.root / "output.log"
                if log.exists(): print(log.read_text(errors="replace")[-12000:])
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--daemon", type=Path, required=True)
    parser.add_argument("--cli", type=Path, required=True)
    args = parser.parse_args()
    run(args.daemon, args.cli)
