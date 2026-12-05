#!/usr/bin/env python3
"""Experimental external wallet for private Fibercoin regtest coins only.

New CLI wallets use authenticated encryption in mode-0600 files, separate
from wallet.dat. Legacy key files remain readable for explicit migration.
Private regtest only. Native watch-only tracking is available; signing keys
remain external and GUI integration is not implemented.
"""
import argparse
import copy
import ctypes
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
from decimal import Decimal, InvalidOperation

from pqkeystore import (PK_SIZE, SK_SIZE, FORMAT as ENCRYPTED_FORMAT, read_document,
                        write_new, encode, seal, unlock, validate_encrypted, prompt_passphrase)

SIG_SIZE = 2420
CONTEXT = b"Fibercoin/regtest/pq-spend/v1"
STAKE_CONTEXT = b"Fibercoin/regtest/pq-stake/v1"
BLOCK_CONTEXT = b"Fibercoin/regtest/pq-block/v1"
PREFIX = b"\x00\x69\x08FBCPQ001\x20"
ADDRESS_PREFIX = "fbc-pq-regtest-v1:"
COIN = 100_000_000


def sha256(data):
    return hashlib.sha256(data).digest()


def hash256(data):
    return sha256(sha256(data))


class Crypto:
    def __init__(self, library=None):
        self.lib = ctypes.CDLL(str(library or os.environ.get("FBC_PQ_LIBRARY") or
                                  Path(__file__).resolve().parent / "build/libfbc_pq.so"))
        ptr, size = ctypes.c_void_p, ctypes.c_size_t
        for name, pairs in [("keypair", 2), ("sign", 3), ("verify", 3),
                            ("make_script", 2), ("is_script", 1), ("check_spend", 3)]:
            fn = getattr(self.lib, "fbc_pq_" + name)
            fn.argtypes = [ptr, size] * pairs
            fn.restype = ctypes.c_int
        for name in ["sign_domain", "verify_domain", "check_domain"]:
            fn = getattr(self.lib, "fbc_pq_" + name)
            fn.argtypes = [ptr, size] * 3 + [ctypes.c_uint]
            fn.restype = ctypes.c_int

    @staticmethod
    def buf(data):
        return ctypes.create_string_buffer(data, max(1, len(data)))

    def keypair(self):
        pk, sk = ctypes.create_string_buffer(PK_SIZE), ctypes.create_string_buffer(SK_SIZE)
        try:
            if self.lib.fbc_pq_keypair(pk, PK_SIZE, sk, SK_SIZE) != 1:
                raise ValueError("ML-DSA key generation failed")
            return pk.raw, sk.raw
        finally:
            ctypes.memset(sk, 0, SK_SIZE)

    def sign(self, sk, digest, domain=0):
        key, message, signature = self.buf(sk), self.buf(digest), ctypes.create_string_buffer(SIG_SIZE)
        try:
            if self.lib.fbc_pq_sign_domain(key, len(sk), message, len(digest), signature, SIG_SIZE, domain) != 1:
                raise ValueError("ML-DSA signing failed")
            return signature.raw
        finally:
            ctypes.memset(key, 0, len(sk))

    def verify(self, pk, digest, signature, domain=0):
        return self.lib.fbc_pq_verify_domain(self.buf(pk), len(pk), self.buf(digest), len(digest),
                                             self.buf(signature), len(signature), domain) == 1

    def script(self, pk):
        out = ctypes.create_string_buffer(44)
        if self.lib.fbc_pq_make_script(self.buf(pk), len(pk), out, 44) != 1:
            raise ValueError("Invalid ML-DSA public key")
        return out.raw

    def check(self, script, auth, digest, domain=0):
        return self.lib.fbc_pq_check_domain(self.buf(script), len(script), self.buf(auth), len(auth),
                                            self.buf(digest), len(digest), domain) == 1


def address_for(pk):
    if len(pk) != PK_SIZE:
        raise ValueError("Invalid public key size")
    body = ADDRESS_PREFIX + sha256(pk).hex()
    return body + ":" + sha256(body.encode()).hex()[:8]


def script_for(address):
    if not isinstance(address, str) or not address.startswith(ADDRESS_PREFIX):
        raise ValueError("Only experimental regtest PQ addresses are supported")
    body, checksum = address.rsplit(":", 1)
    encoded = body[len(ADDRESS_PREFIX):]
    if len(encoded) != 64 or encoded != encoded.lower() or checksum != sha256(body.encode()).hex()[:8]:
        raise ValueError("Invalid PQ address or checksum")
    return PREFIX + bytes.fromhex(encoded)


def create_wallet(path, crypto, passphrase=None):
    # None preserves the legacy fixture API; the public CLI always supplies a
    # confirmed passphrase and creates an encrypted wallet.
    pk, sk = crypto.keypair()
    address = address_for(pk)
    if passphrase is None:
        document = {"format": "fibercoin-pq-regtest-v1", "address": address,
                    "public_key": pk.hex(), "secret_key": sk.hex()}
    else:
        document = seal(pk, sk, address, passphrase)
    write_new(path, encode(document))
    return address


def _load_document(doc, crypto, passphrase=None):
    if doc.get("format") == ENCRYPTED_FORMAT:
        validate_encrypted(doc)
        pk = bytes.fromhex(doc["public_key"])
        if doc["address"] != address_for(pk): raise ValueError("Invalid wallet address")
        sk = unlock(doc, prompt_passphrase() if passphrase is None else passphrase)
    elif doc.get("format") == "fibercoin-pq-regtest-v1":
        if set(doc) != {"format", "address", "public_key", "secret_key"}:
            raise ValueError("Invalid legacy wallet schema")
        if any(not isinstance(doc[key], str) for key in doc): raise ValueError("Invalid legacy wallet fields")
        pk, sk = bytes.fromhex(doc["public_key"]), bytes.fromhex(doc["secret_key"])
    else:
        raise ValueError("Unsupported wallet format")
    if len(pk) != PK_SIZE or len(sk) != SK_SIZE or doc["address"] != address_for(pk):
        raise ValueError("Invalid wallet keys or address")
    challenge = sha256(b"Fibercoin regtest wallet key consistency check")
    if not crypto.verify(pk, challenge, crypto.sign(sk, challenge)):
        raise ValueError("Wallet public and secret keys do not match")
    return pk, sk


def load_wallet(path, crypto, passphrase=None):
    doc, _ = read_document(path)
    return _load_document(doc, crypto, passphrase)


def encrypt_wallet(source, destination, crypto, new_passphrase, old_passphrase=None):
    pk, sk = load_wallet(source, crypto, old_passphrase)
    address = address_for(pk)
    write_new(destination, encode(seal(pk, sk, address, new_passphrase)))
    return address


def backup_wallet(source, destination, crypto, passphrase=None):
    doc, raw = read_document(source)
    if doc.get("format") != ENCRYPTED_FORMAT:
        raise ValueError("Encrypt legacy key files before making an encrypted backup")
    pk, _ = _load_document(doc, crypto, passphrase)
    write_new(destination, raw)
    return address_for(pk)


def restore_wallet(source, destination, crypto, passphrase=None):
    # Authentication and key consistency are checked before creating the output.
    return backup_wallet(source, destination, crypto, passphrase)


def compact_size(value):
    if not 0 <= value <= 0xffffffffffffffff:
        raise ValueError("CompactSize out of range")
    if value < 253:
        return bytes([value])
    if value <= 0xffff:
        return b"\xfd" + struct.pack("<H", value)
    if value <= 0xffffffff:
        return b"\xfe" + struct.pack("<I", value)
    return b"\xff" + struct.pack("<Q", value)


def serialize(tx):
    raw = struct.pack("<i", tx["version"]) + compact_size(len(tx["vin"]))
    for item in tx["vin"]:
        txid = bytes.fromhex(item["txid"])
        if len(txid) != 32:
            raise ValueError("Invalid transaction ID")
        script = item.get("script", b"")
        raw += txid[::-1] + struct.pack("<I", item["vout"])
        raw += compact_size(len(script)) + script + struct.pack("<I", item.get("sequence", 0xffffffff))
    raw += compact_size(len(tx["vout"]))
    for item in tx["vout"]:
        if not 0 <= item["value"] <= 21_000_000 * COIN:
            raise ValueError("Output amount out of range")
        raw += struct.pack("<q", item["value"]) + compact_size(len(item["script"])) + item["script"]
    return raw + struct.pack("<I", tx.get("locktime", 0))


def signature_hash(tx, index, prev_script):
    if not 0 <= index < len(tx["vin"]) or len(prev_script) != 44 or not prev_script.startswith(PREFIX):
        raise ValueError("Invalid PQ signature-hash input")
    # Fibercoin uses Bitcoin-style serialization, with no transaction timestamp.
    # This exact protected template contains no OP_CODESEPARATOR opcode.
    signing = copy.deepcopy(tx)
    for item in signing["vin"]:
        item["script"] = b""
    signing["vin"][index]["script"] = prev_script
    return hash256(serialize(signing) + struct.pack("<I", 1))  # SIGHASH_ALL


def sign_input(tx, index, pk, sk, crypto, domain=0):
    script = crypto.script(pk)
    digest = signature_hash(tx, index, script)
    auth = b"\x01" + pk + crypto.sign(sk, digest, domain)
    if not crypto.check(script, auth, digest, domain):
        raise ValueError("Local PQ verification failed")
    tx["vin"][index]["script"] = auth
    return tx


def satoshis(value):
    try:
        decimal = Decimal(str(value))
        scaled = decimal * COIN
        if not decimal.is_finite() or scaled != scaled.to_integral_value() or not 0 < scaled <= 21_000_000 * COIN:
            raise ValueError("Amount must be positive, within supply, and have at most 8 decimals")
        return int(scaled)
    except InvalidOperation as error:
        raise ValueError("Invalid amount") from error


def deserialize(raw):
    """Bounded, canonical Fibercoin transaction parser for unsigned templates."""
    if len(raw) > 100000:
        raise ValueError("Transaction template too large")
    offset = 0

    def take(size):
        nonlocal offset
        if size < 0 or size > len(raw) - offset:
            raise ValueError("Truncated transaction template")
        result = raw[offset:offset + size]
        offset += size
        return result

    def count():
        first = take(1)[0]
        if first < 253:
            return first
        width = {253: 2, 254: 4, 255: 8}[first]
        value = int.from_bytes(take(width), "little")
        if value < {253: 253, 254: 65536, 255: 4294967296}[first]:
            raise ValueError("Noncanonical CompactSize")
        return value

    tx = {"version": struct.unpack("<i", take(4))[0], "vin": [], "vout": []}
    inputs = count()
    if inputs > 1000:
        raise ValueError("Too many template inputs")
    for _ in range(inputs):
        item = {"txid": take(32)[::-1].hex(), "vout": int.from_bytes(take(4), "little")}
        item["script"] = take(count())
        item["sequence"] = int.from_bytes(take(4), "little")
        tx["vin"].append(item)
    outputs = count()
    if outputs > 1000:
        raise ValueError("Too many template outputs")
    for _ in range(outputs):
        value = int.from_bytes(take(8), "little", signed=True)
        tx["vout"].append({"value": value, "script": take(count())})
    tx["locktime"] = int.from_bytes(take(4), "little")
    if offset != len(raw) or serialize(tx) != raw:
        raise ValueError("Noncanonical transaction template")
    return tx


def assemble_stake_block(header, coinbase, coinstake, authorization=b""):
    if len(header) != 80:
        raise ValueError("Invalid header size")
    # The experimental template contains exactly two transactions.
    root = hash256(hash256(coinbase) + hash256(coinstake))
    header = header[:36] + root + header[68:]
    return header + b"\x02" + coinbase + coinstake + compact_size(len(authorization)) + authorization


def stake(rpc, path, txid, vout, crypto, passphrase=None):
    pk, sk = load_wallet(path, crypto, passphrase)
    request = json.dumps({"txid": txid, "vout": vout, "public_key": pk.hex()}, separators=(",", ":"))
    template = rpc.call("getpqstakeblock", request)
    header = bytes.fromhex(template["header"])
    coinbase = bytes.fromhex(template["coinbase"])
    tx = deserialize(bytes.fromhex(template["coinstake"]))
    if len(tx["vin"]) != 1 or tx["vin"][0]["txid"] != txid or tx["vin"][0]["vout"] != vout or \
            len(tx["vout"]) < 2 or tx["vout"][0] != {"value": 0, "script": b""} or \
            tx["vout"][1]["script"] != crypto.script(pk):
        raise ValueError("Node returned an unexpected stake owner or transaction layout")
    sign_input(tx, 0, pk, sk, crypto, domain=1)
    coinstake = serialize(tx)
    unsigned = assemble_stake_block(header, coinbase, coinstake)
    result = rpc.call("getpqblockdigest", unsigned.hex())
    digest = bytes.fromhex(result["digest"])
    if len(digest) != 32 or digest[::-1].hex() != result["hash"]:
        raise ValueError("Inconsistent block digest response")
    authorization = b"\x01" + pk + crypto.sign(sk, digest, domain=2)
    if not crypto.check(crypto.script(pk), authorization, digest, domain=2):
        raise ValueError("Local block authorization failed")
    signed = assemble_stake_block(header, coinbase, coinstake, authorization)
    return {"hex": signed.hex(), "hash": result["hash"], "height": template["height"],
            "coinstake_txid": hash256(coinstake)[::-1].hex()}


class RPC:
    def __init__(self, cli, datadir):
        self.command = [str(Path(cli).resolve()), "-regtest", "-datadir=" + str(Path(datadir).resolve())]
        info = self.call("getblockchaininfo")
        if info.get("chain") != "regtest":
            raise ValueError("Refusing to use a node outside regtest")

    def call(self, method, *params):
        command = self.command + [method] + [json.dumps(x, separators=(",", ":")) if not isinstance(x, str) else x for x in params]
        result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=60)
        # These legacy CLI methods print no output for a JSON null result.
        if method in ("gettxout", "submitblock", "setmocktime", "invalidateblock", "reconsiderblock") and not result.stdout.strip():
            return None
        try:
            return json.loads(result.stdout, parse_float=Decimal)
        except json.JSONDecodeError:
            # Old bitcoin-cli prints string results without JSON quotes.
            return result.stdout.strip()


def legacy_change_script(address):
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    number = 0
    for letter in address:
        number = number * 58 + alphabet.index(letter)
    raw = number.to_bytes((number.bit_length() + 7) // 8, "big")
    raw = b"\x00" * (len(address) - len(address.lstrip("1"))) + raw
    if len(raw) != 25 or hash256(raw[:-4])[:4] != raw[-4:]:
        raise ValueError("Invalid legacy change address")
    return b"\x76\xa9\x14" + raw[1:21] + b"\x88\xac"


def fund(rpc, address, amount, fee):
    target, charge = satoshis(amount), satoshis(fee)
    script = script_for(address)
    selected, total = [], 0
    for item in sorted(rpc.call("listunspent", 1), key=lambda entry: satoshis(entry["amount"]), reverse=True):
        if not item.get("spendable", True):
            continue
        selected.append({"txid": item["txid"], "vout": item["vout"]})
        total += satoshis(item["amount"])
        if total >= target + charge or len(selected) >= 32:
            break
    if total < target + charge:
        raise ValueError("Not enough mature regtest funds (maximum 32 funding inputs)")
    outputs = [{"value": target, "script": script}]
    if total > target + charge:
        change = rpc.call("getnewaddress")
        info = rpc.call("validateaddress", change)
        if not info.get("isvalid") or info.get("isscript", False):
            raise ValueError("Expected a standard P2PKH change address")
        outputs.append({"value": total - target - charge, "script": legacy_change_script(change)})
    unsigned = serialize({"version": 1, "vin": selected, "vout": outputs}).hex()
    signed = rpc.call("signrawtransaction", unsigned)
    if not signed.get("complete"):
        raise ValueError("Node could not sign the funding transaction")
    return signed["hex"]


def spend(rpc, path, txid, vout, address, fee, crypto, passphrase=None):
    pk, sk = load_wallet(path, crypto, passphrase)
    utxo = rpc.call("gettxout", txid, vout)
    if not utxo or utxo["scriptPubKey"]["hex"] != crypto.script(pk).hex():
        raise ValueError("Unspent output does not belong to this PQ wallet")
    value = satoshis(utxo["value"]) - satoshis(fee)
    if value <= 0:
        raise ValueError("Fee consumes the output")
    tx = {"version": 1, "vin": [{"txid": txid, "vout": vout}],
          "vout": [{"value": value, "script": script_for(address)}]}
    return serialize(sign_input(tx, 0, pk, sk, crypto)).hex()



MAX_SEND_INPUTS = 16
MIN_SEND_OUTPUT = 10_000  # Conservative fixed regtest floor; never silently add dust to the fee.


def send(rpc, path, address, amount, fee, crypto, passphrase=None):
    """Build a confirmed-input payment, signing locally; never broadcast here."""
    destination = script_for(address)
    target, charge = satoshis(amount), satoshis(fee)
    if target < MIN_SEND_OUTPUT or target + charge > 21_000_000 * COIN:
        raise ValueError("Payment is below the regtest output floor or exceeds supply including fee")
    pk, sk = load_wallet(path, crypto, passphrase)
    owner = address_for(pk)
    own_script = crypto.script(pk)
    tip = rpc.call("getbestblockhash")
    status = rpc.call("pqwatch", owner, "status")
    if status.get("address") != owner or status.get("watched") is not True:
        raise ValueError("Import this PQ address with watch --rescan before sending")
    locked = {(o["txid"], o["vout"]) for o in rpc.call("listlockunspent")}
    candidates, seen = [], set()
    for item in status["outputs"]:
        txid, vout = item["txid"], item["vout"]
        if (not isinstance(txid, str) or len(txid) != 64 or
                any(c not in "0123456789abcdef" for c in txid) or
                type(vout) is not int or not 0 <= vout <= 0xffffffff or (txid, vout) in seen):
            raise ValueError("Invalid or duplicate watched outpoint")
        seen.add((txid, vout))
        if item["confirmations"] < 1 or item["immature"] or (txid, vout) in locked:
            continue
        candidates.append((satoshis(item["amount"]), txid, vout))
    selected, total = [], 0
    for value, txid, vout in sorted(candidates, key=lambda x: (-x[0], x[1], x[2])):
        utxo = rpc.call("gettxout", txid, vout)
        if (not utxo or utxo["confirmations"] < 1 or utxo["scriptPubKey"]["hex"] != own_script.hex()
                or satoshis(utxo["value"]) != value):
            raise ValueError("Watched output changed or does not match this PQ key; refresh and retry")
        selected.append({"txid": txid, "vout": vout})
        total += value
        change = total - target - charge
        if change == 0 or change >= MIN_SEND_OUTPUT:
            break
        if len(selected) >= MAX_SEND_INPUTS:
            break
    change = total - target - charge
    if not selected or change < 0:
        raise ValueError("Not enough confirmed, mature, unlocked PQ funds (maximum 16 inputs)")
    if 0 < change < MIN_SEND_OUTPUT:
        raise ValueError("Change is below the regtest output floor; adjust amount or fee")
    if rpc.call("getbestblockhash") != tip:
        raise ValueError("Chain tip changed during selection; refresh and retry")
    outputs = [{"value": target, "script": destination}]
    if change:
        outputs.append({"value": change, "script": own_script})
    tx = {"version": 1, "vin": selected, "vout": outputs}
    for index in range(len(selected)):
        sign_input(tx, index, pk, sk, crypto)
    raw = serialize(tx)
    if len(raw) > 100_000:
        raise ValueError("Signed payment exceeds the regtest size limit")
    return {"hex": raw.hex(), "txid": hash256(raw)[::-1].hex(), "address": owner,
            "amount_satoshis": target, "fee_satoshis": charge,
            "change_satoshis": change, "inputs": len(selected)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path)
    parser.add_argument("--cli", type=Path, default=Path(__file__).resolve().parents[2] / "src/fibercoin-cli")
    parser.add_argument("--datadir", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    new = commands.add_parser("new")
    new.add_argument("--wallet", type=Path, required=True)
    for name in ["encrypt", "rekey", "backup", "restore"]:
        command = commands.add_parser(name)
        command.add_argument("--wallet", type=Path, required=True)
        command.add_argument("--out", type=Path, required=True)
    info = commands.add_parser("info")
    info.add_argument("--wallet", type=Path, required=True)
    watching = commands.add_parser("watch")
    watching.add_argument("--address", required=True)
    watching.add_argument("--rescan", action="store_true")
    balance = commands.add_parser("balance")
    balance.add_argument("--address", required=True)
    funding = commands.add_parser("fund")
    funding.add_argument("--to", required=True)
    funding.add_argument("--amount", required=True)
    spending = commands.add_parser("spend")
    spending.add_argument("--wallet", type=Path, required=True)
    spending.add_argument("--txid", required=True)
    spending.add_argument("--vout", type=int, required=True)
    spending.add_argument("--to", required=True)
    sending = commands.add_parser("send")
    sending.add_argument("--wallet", type=Path, required=True)
    sending.add_argument("--to", required=True)
    sending.add_argument("--amount", required=True)
    staking = commands.add_parser("stake")
    staking.add_argument("--wallet", type=Path, required=True)
    staking.add_argument("--txid", required=True)
    staking.add_argument("--vout", type=int, required=True)
    staking.add_argument("--broadcast", action="store_true")
    for command in [funding, spending, sending]:
        command.add_argument("--fee", default="0.01")
        command.add_argument("--broadcast", action="store_true")
    args = parser.parse_args()
    try:
        if args.command in ("watch", "balance"):
            script_for(args.address)
            if args.datadir is None:
                parser.error("--datadir is required for node operations")
            rpc = RPC(args.cli, args.datadir)
            action = ("rescan" if args.rescan else "import") if args.command == "watch" else "status"
            print(json.dumps(rpc.call("pqwatch", args.address, action)))
            return
        crypto = Crypto(args.library)
        if args.command == "new":
            print(json.dumps({"address": create_wallet(args.wallet, crypto, prompt_passphrase(confirm=True)), "encrypted": True}))
            return
        if args.command in ("encrypt", "rekey"):
            doc, _ = read_document(args.wallet)
            if args.command == "encrypt" and doc.get("format") != "fibercoin-pq-regtest-v1":
                raise ValueError("encrypt requires a legacy key file; use rekey for encrypted wallets")
            if args.command == "rekey" and doc.get("format") != ENCRYPTED_FORMAT:
                raise ValueError("rekey requires an encrypted wallet")
            pk, sk = _load_document(doc, crypto)
            phrase = prompt_passphrase(confirm=True)
            write_new(args.out, encode(seal(pk, sk, address_for(pk), phrase)))
            print(json.dumps({"address": address_for(pk), "encrypted": True, "output": str(args.out)}))
            return
        if args.command in ("backup", "restore"):
            operation = backup_wallet if args.command == "backup" else restore_wallet
            address = operation(args.wallet, args.out, crypto)
            print(json.dumps({"address": address, "encrypted": True, "output": str(args.out)}))
            return
        if args.command == "info":
            doc, _ = read_document(args.wallet)
            pk, _ = _load_document(doc, crypto)
            print(json.dumps({"address": address_for(pk), "public_key": pk.hex(), "encrypted": doc["format"] == ENCRYPTED_FORMAT}))
            return
        if args.datadir is None:
            parser.error("--datadir is required for node operations")
        rpc = RPC(args.cli, args.datadir)
        if args.command == "send":
            result = send(rpc, args.wallet, args.to, args.amount, args.fee, crypto)
            result["broadcast"] = args.broadcast
            if args.broadcast:
                accepted = rpc.call("sendrawtransaction", result["hex"])
                if accepted != result["txid"]:
                    raise ValueError("Node returned an inconsistent transaction id")
            print(json.dumps(result))
            return
        if args.command == "stake":
            result = stake(rpc, args.wallet, args.txid, args.vout, crypto)
            result["broadcast"] = args.broadcast
            if args.broadcast:
                response = rpc.call("submitblock", result["hex"])
                if response not in (None, "") or rpc.call("getbestblockhash") != result["hash"]:
                    raise ValueError("Stake block was not accepted as the active tip: " + str(response))
            print(json.dumps(result))
            return
        if args.command == "fund":
            raw = fund(rpc, args.to, args.amount, args.fee)
        else:
            raw = spend(rpc, args.wallet, args.txid, args.vout, args.to, args.fee, crypto)
        result = {"hex": raw, "broadcast": args.broadcast}
        if args.broadcast:
            result["txid"] = rpc.call("sendrawtransaction", raw)
        print(json.dumps(result))
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, "Error: " + str(error) + "\n")


if __name__ == "__main__":
    main()
