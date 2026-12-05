#!/usr/bin/env python3
"""Read-only signature call-site discovery and pinned inventory-source verification.

Outputs JSON to stdout. This is an audit aid, not a proof of quantum resistance.
No daemon, wallet, network, Git mutation or secret-key access is performed.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

EXCLUDED = {"secp256k1", "leveldb", "univalue", "pqclean", "test", "gtest"}
CALLS = re.compile(r"\b(?:SignCompact|RecoverCompact|SignMessage|VerifyMessage|CheckSignature|"
                   r"CheckBlockSignature|CheckProofOfStake|SignSignature|VerifySignature|"
                   r"ECDSA_verify|ECDSA_sign|EVP_VerifyInit_ex|EVP_VerifyFinal|X509_verify_cert|"
                   r"fbc_pq_sign_domain|fbc_pq_verify_domain|fbc_pq_check_domain)\s*\(|"
                   r"\.(?:Sign|Verify)\s*\(")


def category(path):
    if '/spork' in path: return 'central-spork-authority'
    if '/alert' in path: return 'central-alert-authority'
    if '/qt/payment' in path: return 'merchant-identity'
    if path.endswith(('rpcwallet.cpp', 'rpcmisc.cpp', 'signverifymessagedialog.cpp')): return 'user-message-or-wallet-signing'
    if any(x in path for x in ('masternode', 'swifttx', '/pq/')): return 'masternode-or-pq-authorization-review-branch-gates'
    if any(x in path for x in ('/script/', '/primitives/', '/kernel')): return 'transaction-or-stake-authorization'
    if any(path.endswith('/' + x) for x in ('key.cpp', 'key.h', 'pubkey.cpp', 'pubkey.h', 'ecwrapper.cpp')): return 'crypto-primitive-helper'
    return 'manual-review'


def audit(repo, verify=False):
    repo = Path(subprocess.check_output(['git', '-C', str(repo), 'rev-parse', '--show-toplevel'], text=True).strip())
    tracked = subprocess.check_output(['git', '-C', str(repo), 'ls-files', '-z', '--', 'src']).decode().split('\0')
    paths = sorted(p for p in tracked if p and Path(p).suffix in ('.cpp', '.h', '.c') and not EXCLUDED.intersection(Path(p).parts))
    hits = []
    for name in paths:
        path = repo / name
        if path.is_symlink() or not path.resolve().is_relative_to(repo): raise ValueError('Unsafe source path: ' + name)
        for number, line in enumerate(path.read_text().splitlines(), 1):
            for match in CALLS.finditer(line):
                # Only the API token is emitted, never source string literals.
                hits.append(dict(path=name, line=number, api=match.group().strip(), category=category(name)))
    result = dict(scanned_files=len(paths), matches=hits,
                  limitations='Text matches include comments/declarations and miss indirect calls. Review reachability, build gates, trust roots, persistence and dependencies separately.')
    failed = False
    if verify:
        manifest = json.loads((repo / 'doc/post-quantum-authority-evidence.json').read_text())
        differences = []
        for entry in manifest['sources']:
            path = repo / entry['path']
            if path.is_symlink() or not path.resolve().is_relative_to(repo): raise ValueError('Unsafe evidence path')
            actual = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
            if actual != entry['sha256']: differences.append(dict(path=entry['path'], status='missing' if actual is None else 'changed'))
        failed = bool(differences)
        result['pinned_source_verification'] = dict(commit=manifest['commit'], files=len(manifest['sources']), differences=differences, status='CHANGED' if failed else 'MATCH')
    return result, failed


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument('--verify', action='store_true', help='Compare the reviewed source files with the pinned inventory manifest')
    args = parser.parse_args()
    try:
        result, failed = audit(args.repo, args.verify)
        print(json.dumps(result, indent=2))
        raise SystemExit(1 if failed else 0)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(2, 'Audit failed: ' + str(error) + '\n')
