#!/usr/bin/env python3
"""External signing of native protected masternode messages on private regtest.

The owner and operator are separate mode-0600 wallet files; encrypted files
prompt for their passphrases locally. The local regtest
node constructs native messages and their digests; it never receives secrets.
"""
import argparse
import json
from pathlib import Path
import subprocess
from pqwallet import Crypto, RPC, load_wallet

DOMAINS = {"registration": 3, "ping": 4, "payment": 5, "budget": 6, "final": 7, "swift": 8}


def call(rpc, request):
    return rpc.call("pqmnauth", json.dumps(request, separators=(",", ":")))


def signed_request(rpc, kind, fields, operator_wallet, crypto, owner_wallet=None,
                   operator_passphrase=None, owner_passphrase=None):
    if kind not in DOMAINS:
        raise ValueError("Unknown message kind")
    op_pk, op_sk = load_wallet(operator_wallet, crypto, operator_passphrase)
    request = {**fields, "action": "prepare", "kind": kind}
    if kind == "registration":
        if owner_wallet is None:
            raise ValueError("Registration requires the collateral owner's wallet")
        owner_pk, owner_sk = load_wallet(owner_wallet, crypto, owner_passphrase)
        request.update(owner=owner_pk.hex(), operator=op_pk.hex())
    template = call(rpc, request)
    if template["domain"] != DOMAINS[kind]:
        raise ValueError("Unexpected signature domain in node template")
    digest = bytes.fromhex(template["digest"])
    if len(digest) != 32:
        raise ValueError("Invalid message digest")
    key = owner_sk if kind == "registration" else op_sk
    result = {"action": "verify", "kind": kind, "hex": template["hex"],
              "signature": crypto.sign(key, digest, DOMAINS[kind]).hex()}
    if kind == "registration":
        ping_digest = bytes.fromhex(template["ping_digest"])
        if len(ping_digest) != 32:
            raise ValueError("Invalid embedded ping digest")
        result["ping_signature"] = crypto.sign(op_sk, ping_digest, 4).hex()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--datadir", type=Path, required=True)
    parser.add_argument("--library", type=Path)
    parser.add_argument("--kind", choices=DOMAINS, required=True)
    parser.add_argument("--operator-wallet", type=Path, required=True)
    parser.add_argument("--owner-wallet", type=Path)
    parser.add_argument("--txid", required=True)
    parser.add_argument("--vout", type=int, required=True)
    parser.add_argument("--address", default="127.0.0.1:26942")
    parser.add_argument("--height", type=int)
    parser.add_argument("--target")
    parser.add_argument("--vote", type=int, choices=[0, 1, 2], default=1)
    parser.add_argument("--submit", action="store_true", help="Apply the native message; default is verification only")
    args = parser.parse_args()
    try:
        rpc, crypto = RPC(args.cli, args.datadir), Crypto(args.library)
        fields = {"txid": args.txid, "vout": args.vout, "address": args.address, "vote": args.vote}
        if args.height is not None: fields["height"] = args.height
        if args.target is not None: fields["target"] = args.target
        request = signed_request(rpc, args.kind, fields, args.operator_wallet, crypto, args.owner_wallet)
        request["action"] = "submit" if args.submit else "verify"
        print(json.dumps(call(rpc, request)))
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, "Error: " + str(error) + "\n")


if __name__ == "__main__":
    main()
