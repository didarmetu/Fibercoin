#!/usr/bin/env python3
"""Stage five: real fee-backed governance and six-of-ten SwiftTX on private regtest.

Seven independent collateral owners/operators, two daemons, real localhost P2P
votes, and a normally admitted legacy-wallet transaction lock request. This
checks quorum mechanics; superblock payments and production activation are not tested.
"""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import tempfile
import time

from pqwallet import (Crypto, create_wallet, fund, spend, load_wallet, serialize,
                      legacy_change_script, satoshis, hash256)
from pqmasternode import call, signed_request
from pqpeer import Peer
from test_masternode import Node, sync_blocks
from test_p2p_masternode import wait_for, corrupt_authorization


def fee_transaction(rpc, target_hash):
    """Pay the native 50-FBC OP_RETURN fee with ordinary wallet authorization."""
    commitment = bytes.fromhex(target_hash)
    if len(commitment) != 32: raise ValueError("Expected a 32-byte governance hash")
    selected, total = [], 0
    amount, fee = 50 * 100_000_000, 1_000_000
    for item in sorted(rpc.call("listunspent", 1), key=lambda x: satoshis(x["amount"]), reverse=True):
        if not item.get("spendable", True): continue
        selected.append({"txid": item["txid"], "vout": item["vout"]})
        total += satoshis(item["amount"])
        if total >= amount + fee: break
    if total < amount + fee: raise ValueError("Not enough mature fee funds")
    outputs = [{"value": amount, "script": b"\x6a\x20" + commitment[::-1]}]
    if total > amount + fee:
        outputs.append({"value": total - amount - fee, "script": legacy_change_script(rpc.call("getnewaddress"))})
    raw = serialize({"version": 1, "vin": selected, "vout": outputs}).hex()
    signed = rpc.call("signrawtransaction", raw)
    if not signed.get("complete"): raise ValueError("Fee signing failed")
    return rpc.call("sendrawtransaction", signed["hex"])


def run(daemon, cli):
    crypto = Crypto()
    with tempfile.TemporaryDirectory(prefix="fibercoin-pq-quorum-stage5-") as directory:
        root, nodes = Path(directory), []
        try:
            with ExitStack() as stack:
                a = stack.enter_context(Node(root / "a", daemon, cli, p2p=True)); nodes.append(a)
                b = stack.enter_context(Node(root / "b", daemon, cli, p2p=True)); nodes.append(b)
                clock = int(time.time()) - 110 * 60
                linked = False

                def set_time():
                    for node in nodes: node.rpc.call("setmocktime", clock)

                def mine(count):
                    nonlocal clock
                    for _ in range(count):
                        clock += 60; set_time(); a.rpc.call("setgenerate", True, 1)
                    if linked:
                        tip = a.rpc.call("getbestblockhash")
                        wait_for("P2P block propagation", lambda: b.rpc.call("getbestblockhash") == tip)
                        peer.barrier()

                def q(node, **fields): return call(node.rpc, {"action": "quorum_status", **fields})
                def mn_status(node, fields): return call(node.rpc, {**fields, "action": "status"})
                rejected = 0

                def reject_rpc(request, expected):
                    nonlocal rejected
                    try: call(a.rpc, request)
                    except subprocess.CalledProcessError as error:
                        assert expected.lower() in error.stderr.lower(), error.stderr
                        rejected += 1; return
                    raise AssertionError("Expected native RPC rejection")

                set_time(); a.rpc.call("setgenerate", True, 40)
                participants = []
                for i in range(7):
                    owner, operator = root / (str(i) + "-owner.json"), root / (str(i) + "-operator.json")
                    addr = create_wallet(owner, crypto); create_wallet(operator, crypto)
                    txid = a.rpc.call("sendrawtransaction", fund(a.rpc, addr, "10000", "0.01"))
                    participants.append({"owner": owner, "operator": operator, "key": load_wallet(operator, crypto)[0],
                                         "fields": {"txid": txid, "vout": 0, "address": "127.0.0.1:" + str(27000 + i)}})
                    mine(1)
                mine(6); sync_blocks(a.rpc, b.rpc)
                a.rpc.call("addnode", "127.0.0.1:" + str(b.port), "onetry")
                wait_for("daemon P2P connection", lambda: any(p.get("addr") == "127.0.0.1:" + str(b.port)
                         and p.get("version", 0) >= 70970 for p in a.rpc.call("getpeerinfo")))
                linked = True
                peer = stack.enter_context(Peer(a.port, a.rpc.call("getblockcount"), clock))
                for participant in participants:
                    request = signed_request(a.rpc, "registration", participant["fields"], participant["operator"], crypto, participant["owner"])
                    wire = call(a.rpc, request)["hex"]  # verify only, admission is P2P
                    peer.send("mnb", bytes.fromhex(wire)); peer.barrier()
                    wait_for("protected registration relay", lambda p=participant: mn_status(b, p["fields"])["live"])
                print("Seven independently funded PQ registrations admitted on both nodes", flush=True)

                # Both governance objects commit to real, confirmed 50-FBC fees.
                payee = a.rpc.call("getnewaddress")
                definition = ["pq-stage5-proposal", "https://example.invalid/pq-stage5", 1, 288, payee, 10]
                proposal_fee = a.rpc.call("preparebudget", *definition)
                mine(8)
                proposal = a.rpc.call("submitbudget", *definition, proposal_fee)
                wait_for("fee-backed proposal P2P relay", lambda: q(b, proposal=proposal)["proposal_exists"])
                final_template = call(a.rpc, {"action": "final_template", "proposal": proposal})
                reject_rpc({"action": "final_submit", "hex": final_template["hex"], "fee": "00" * 32}, "invalid finalized budget")
                final_fee = fee_transaction(a.rpc, final_template["hash"])
                reject_rpc({"action": "final_submit", "hex": final_template["hex"], "fee": final_fee}, "invalid finalized budget")
                mine(8)
                final = call(a.rpc, {"action": "final_submit", "hex": final_template["hex"], "fee": final_fee})["hash"]
                wait_for("fee-backed finalized budget relay", lambda: q(b, finalized=final)["finalized_exists"])

                # A small mature P2PKH output keeps the actual IX transaction
                # below the native 1000-FBC maximum, without a huge premine change.
                lock_source = a.rpc.call("getnewaddress")
                lock_funding = a.rpc.call("sendtoaddress", lock_source, 20)
                mine(6)
                funding_tx = a.rpc.call("getrawtransaction", lock_funding, 1)
                vout = next(o["n"] for o in funding_tx["vout"] if o["value"] == 20)
                while a.rpc.call("getblockcount") < 150: mine(min(10, 150 - a.rpc.call("getblockcount")))
                # Keep all registrations fresh before the vote/rotation phase.
                for participant in participants:
                    request = signed_request(a.rpc, "ping", participant["fields"], participant["operator"], crypto)
                    wire = call(a.rpc, request)["hex"]
                    peer.send("mnp", bytes.fromhex(wire)); peer.barrier()
                wait_for("all fresh pings", lambda: all(mn_status(b, p["fields"])["ping_time"] == clock for p in participants))

                def signed(kind, participant, **fields):
                    request = signed_request(a.rpc, kind, {**participant["fields"], **fields}, participant["operator"], crypto)
                    return call(a.rpc, request)["hex"]

                def gov(node): return q(node, proposal=proposal, finalized=final)
                bad_messages = 0
                for i, participant in enumerate(participants[:6]):
                    for kind, command, target, field in [("budget", "mvote", proposal, "yeas"),
                                                          ("final", "fbvote", final, "final_votes")]:
                        wire = signed(kind, participant, target=target, vote=1)
                        before = gov(a)[field]
                        if i == 0:
                            peer.send(command, corrupt_authorization(wire, participant["key"])); peer.barrier()
                            assert gov(a)[field] == before; bad_messages += 1
                        peer.send(command, bytes.fromhex(wire)); peer.barrier()
                        wait_for("native governance vote counting", lambda f=field, n=i+1: gov(b)[f] == n)
                        assert gov(a)[field] == i + 1
                        peer.send(command, bytes.fromhex(wire)); peer.barrier()
                        assert gov(a)[field] == gov(b)[field] == i + 1
                assert gov(a)["stored_budget_votes"] == gov(a)["stored_final_votes"] == 6
                conflicting = signed("budget", participants[0], target=proposal, vote=2)
                peer.send("mvote", bytes.fromhex(conflicting)); peer.barrier()
                assert gov(a)["yeas"] == gov(b)["yeas"] == 6 and gov(a)["nays"] == 0
                print("Real proposal/finalized-budget counts: six unique votes; duplicates and early replacement rejected", flush=True)

                inputs = [{"txid": lock_funding, "vout": vout}]
                raw = a.rpc.call("createrawtransaction", inputs, {a.rpc.call("getnewaddress"): 19.99})
                ix = a.rpc.call("signrawtransaction", raw); assert ix["complete"]
                raw2 = a.rpc.call("createrawtransaction", inputs, {a.rpc.call("getnewaddress"): 19.98})
                conflict = a.rpc.call("signrawtransaction", raw2); assert conflict["complete"]
                txid = hash256(bytes.fromhex(ix["hex"]))[::-1].hex()
                conflict_id = hash256(bytes.fromhex(conflict["hex"]))[::-1].hex()
                peer.send("ix", bytes.fromhex(ix["hex"])); peer.barrier()
                wait_for("actual SwiftTX request relay", lambda: q(b, transaction=txid)["request_accepted"])
                height = q(a, transaction=txid)["swift_height"]
                assert height > 0 and q(a, transaction=txid)["swift_required"] == 6
                def lock(node): return q(node, transaction=txid)
                first = signed("swift", participants[0], target=txid, height=height)
                peer.send("txlvote", corrupt_authorization(first, participants[0]["key"])); peer.barrier()
                assert lock(a)["swift_votes"] == lock(b)["swift_votes"] == 0; bad_messages += 1
                wrong_height = signed("swift", participants[0], target=txid, height=height + 1)
                peer.send("txlvote", bytes.fromhex(wrong_height)); peer.barrier()
                assert lock(a)["swift_votes"] == 0; bad_messages += 1
                for i, participant in enumerate(participants[:5]):
                    wire = signed("swift", participant, target=txid, height=height)
                    peer.send("txlvote", bytes.fromhex(wire)); peer.barrier()
                    wait_for("distinct SwiftTX vote relay", lambda n=i+1: lock(b)["swift_votes"] == n)
                    peer.send("txlvote", bytes.fromhex(wire)); peer.barrier()
                    assert lock(a)["stored_swift_votes"] == i + 1
                assert lock(a)["swift_votes"] == lock(b)["swift_votes"] == 5
                assert not lock(a)["swift_active"] and not lock(b)["inputs_actively_locked"]
                peer.send("ix", bytes.fromhex(conflict["hex"])); peer.barrier()
                conflict_vote = signed("swift", participants[0], target=conflict_id, height=height)
                peer.send("txlvote", bytes.fromhex(conflict_vote)); peer.barrier()
                assert not q(a, transaction=conflict_id)["request_accepted"] and q(a, transaction=conflict_id)["swift_votes"] <= 0
                sixth = signed("swift", participants[5], target=txid, height=height)
                peer.send("txlvote", bytes.fromhex(sixth)); peer.barrier()
                wait_for("six distinct votes form an active lock", lambda: lock(b)["inputs_actively_locked"])
                assert lock(a)["swift_votes"] == lock(b)["swift_votes"] == 6 and lock(a)["inputs_actively_locked"]
                print("SwiftTX: five votes insufficient; six distinct authorized votes lock real inputs", flush=True)

                # Rotation invalidates old-epoch votes in current effective counts.
                replacement = root / "replacement.json"; create_wallet(replacement, crypto)
                request = signed_request(a.rpc, "registration", participants[0]["fields"], replacement, crypto, participants[0]["owner"])
                wire = call(a.rpc, request)["hex"]
                peer.send("mnb", bytes.fromhex(wire)); peer.barrier()
                wait_for("operator rotation relay", lambda: mn_status(b, participants[0]["fields"]).get("operator") == load_wallet(replacement, crypto)[0].hex())
                for node in nodes:
                    assert gov(node)["yeas"] == gov(node)["final_votes"] == 5
                    assert lock(node)["swift_votes"] == 5 and not lock(node)["swift_active"]
                peer.send("txlvote", bytes.fromhex(first)); peer.barrier()
                assert lock(a)["swift_votes"] == 5
                spare = participants[6]
                for kind, command, target in [("budget", "mvote", proposal), ("final", "fbvote", final), ("swift", "txlvote", txid)]:
                    wire = signed(kind, spare, target=target, vote=1, height=height)
                    peer.send(command, bytes.fromhex(wire)); peer.barrier()
                wait_for("replacement quorum from seventh independent voter", lambda: lock(b)["swift_active"] and gov(b)["final_votes"] == 6)
                assert gov(a)["yeas"] == 6 and lock(a)["swift_votes"] == 6

                revoked = participants[1]
                pending = signed("budget", revoked, target=proposal, vote=2)
                receiver = create_wallet(root / "revocation-destination.json", crypto)
                raw = spend(a.rpc, revoked["owner"], revoked["fields"]["txid"], 0, receiver, "0.01", crypto)
                a.rpc.call("sendrawtransaction", raw); mine(1)
                for node in nodes:
                    assert not mn_status(node, revoked["fields"])["live"]
                    assert gov(node)["yeas"] == gov(node)["final_votes"] == 5
                    assert lock(node)["swift_votes"] == 5 and not lock(node)["inputs_actively_locked"]
                peer.send("mvote", bytes.fromhex(pending)); peer.barrier()
                assert gov(a)["nays"] == gov(b)["nays"] == 0
                print(json.dumps({"result": "PASS", "independent_operators": 7, "p2p_vote_transport": True,
                                  "fee_backed_proposal_and_finalized_budget": "PASS", "unique_governance_votes_counted": 6,
                                  "duplicate_and_early_replacement_votes": "REJECTED", "swift_five_votes_insufficient": True,
                                  "swift_six_distinct_votes_lock_inputs": True, "wrong_height_and_forged_votes_no_count": bad_messages,
                                  "conflicting_unaccepted_request_no_quorum": True, "rotation_excludes_old_epoch_votes": "PASS",
                                  "seventh_operator_restores_quorum": "PASS", "spent_collateral_removes_effective_votes": "PASS",
                                  "invalid_finalized_fee_submissions_rejected": rejected, "superblock_reward_tested": False,
                                  "height": a.rpc.call("getblockcount")}))
        except Exception:
            for node in nodes:
                log = node.root / "output.log"
                if log.exists(): print(log.read_text(errors="replace")[-14000:])
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--daemon", type=Path, required=True)
    parser.add_argument("--cli", type=Path, required=True)
    args = parser.parse_args()
    run(args.daemon, args.cli)
