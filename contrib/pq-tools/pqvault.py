#!/usr/bin/env python3
"""Offline ML-DSA-44 key vault. No node, network, transaction or consensus commands.

A vault/fingerprint is not an FBC address and does not protect existing coins.
"""
import argparse
import errno
import getpass
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import warnings

FORMAT = "fibercoin-pq-offline-keyvault-v1"
PUBLIC_FORMAT = "fibercoin-pq-public-key-v1"
SCOPE = "offline-key-storage-only"
MAX_FILE = 8192
N, R, P = 65536, 8, 1


def dependencies():
    try:
        from cryptography.hazmat.primitives.asymmetric import mldsa
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    except ImportError:
        raise ValueError("Install the optional-tool requirements in your virtual environment") from None
    return mldsa, AESGCM, Scrypt


def password_bytes(phrase):
    if not isinstance(phrase, str) or len(phrase) < 12 or len(phrase.encode("utf-8")) > 1024:
        raise ValueError("Use a passphrase of at least 12 characters and at most 1024 UTF-8 bytes")
    return phrase.encode("utf-8")


def prompt(confirm=False):
    if not sys.stdin.isatty():
        raise ValueError("An interactive terminal is required; passphrases cannot be piped")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            phrase = getpass.getpass("Key-vault passphrase: ")
            password_bytes(phrase)
            if confirm and phrase != getpass.getpass("Confirm new passphrase: "):
                raise ValueError("Passphrases do not match")
        return phrase
    except (getpass.GetPassWarning, EOFError):
        raise ValueError("Secure hidden passphrase input is unavailable") from None


def hex_bytes(value, size):
    if not isinstance(value, str) or len(value) != size*2:
        raise ValueError("Invalid key-vault encoding")
    try: result = bytes.fromhex(value)
    except ValueError: raise ValueError("Invalid key-vault encoding") from None
    if len(result) != size or result.hex() != value:
        raise ValueError("Noncanonical key-vault encoding")
    return result


def validate(doc):
    keys = {"format", "scope", "algorithm", "private_encoding", "key_id", "public_key", "kdf", "cipher", "ciphertext"}
    if not isinstance(doc, dict) or set(doc) != keys or doc["format"] != FORMAT or doc["scope"] != SCOPE or \
            doc["algorithm"] != "ML-DSA-44" or doc["private_encoding"] != "mldsa44-seed32":
        raise ValueError("Unsupported vault format; this tool does not import wallet.dat or regtest vaults")
    public = hex_bytes(doc["public_key"], 1312)
    if hex_bytes(doc["key_id"], 32) != hashlib.sha256(public).digest():
        raise ValueError("Public key fingerprint does not match")
    kdf, cipher = doc["kdf"], doc["cipher"]
    if not isinstance(kdf, dict) or set(kdf) != {"name", "n", "r", "p", "salt"} or kdf["name"] != "scrypt" or \
            any(type(kdf[k]) is not int for k in ("n", "r", "p")) or (kdf["n"], kdf["r"], kdf["p"]) != (N, R, P):
        raise ValueError("Unsupported key-vault KDF parameters")
    hex_bytes(kdf["salt"], 16)
    if not isinstance(cipher, dict) or set(cipher) != {"name", "nonce"} or cipher["name"] != "AES-256-GCM":
        raise ValueError("Unsupported key-vault cipher")
    hex_bytes(cipher["nonce"], 12); hex_bytes(doc["ciphertext"], 48)


def aad(doc):
    return json.dumps({k:v for k,v in doc.items() if k != "ciphertext"}, sort_keys=True, separators=(",", ":")).encode("ascii")


def seal(seed, phrase):
    if len(seed) != 32: raise ValueError("Invalid ML-DSA seed size")
    password = password_bytes(phrase)
    mldsa, AESGCM, Scrypt = dependencies()
    private = mldsa.MLDSA44PrivateKey.from_seed_bytes(seed)
    public = private.public_key().public_bytes_raw()
    salt, nonce = os.urandom(16), os.urandom(12)
    doc = dict(format=FORMAT, scope=SCOPE, algorithm="ML-DSA-44", private_encoding="mldsa44-seed32",
               key_id=hashlib.sha256(public).hexdigest(), public_key=public.hex(),
               kdf=dict(name="scrypt", n=N, r=R, p=P, salt=salt.hex()), cipher=dict(name="AES-256-GCM", nonce=nonce.hex()))
    key = Scrypt(salt=salt, length=32, n=N, r=R, p=P).derive(password)
    doc["ciphertext"] = AESGCM(key).encrypt(nonce, seed, aad(doc)).hex()
    validate(doc)
    return doc


def unlock(doc, phrase):
    validate(doc)  # Bound schema, hex and KDF costs before allocating KDF memory.
    password = password_bytes(phrase)
    mldsa, AESGCM, Scrypt = dependencies()
    from cryptography.exceptions import InvalidTag
    key = Scrypt(salt=hex_bytes(doc["kdf"]["salt"],16), length=32, n=N, r=R, p=P).derive(password)
    try:
        seed = AESGCM(key).decrypt(hex_bytes(doc["cipher"]["nonce"],12), hex_bytes(doc["ciphertext"],48), aad(doc))
    except InvalidTag:
        raise ValueError("Wrong passphrase or damaged key vault") from None
    private = mldsa.MLDSA44PrivateKey.from_seed_bytes(seed)
    if private.public_key().public_bytes_raw().hex() != doc["public_key"]:
        raise ValueError("Private/public key mismatch")
    # Local-only proof of usable private-key recovery. Never exported as a signature.
    challenge = os.urandom(32)
    context = b"Fibercoin/PQTools/local-recovery-check/v1"
    private.public_key().verify(private.sign(challenge, context=context), challenge, context=context)
    return seed


def pairs(items):
    result = {}
    for key,value in items:
        if key in result: raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def read_file(path):
    if not hasattr(os, "O_NOFOLLOW"): raise ValueError("Secure vault file access currently requires macOS or Linux")
    fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | getattr(os,"O_NONBLOCK",0))
    with os.fdopen(fd,"rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) not in (0o600,0o400):
            raise ValueError("Vault must be an owned regular file, mode 0600 or 0400, without hard links")
        if info.st_size > MAX_FILE: raise ValueError("Vault exceeds the file-size limit")
        raw = source.read(MAX_FILE+1)
        if len(raw)>MAX_FILE: raise ValueError("Vault exceeds the file-size limit")
    try: doc = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs)
    except (UnicodeError,json.JSONDecodeError,RecursionError): raise ValueError("Invalid vault JSON") from None
    validate(doc)
    return doc,raw


def encode(doc): return (json.dumps(doc,sort_keys=True,separators=(",", ":"))+"\n").encode("ascii")


def write_new(path, data):
    if not hasattr(os,"O_NOFOLLOW"): raise ValueError("Secure vault publication currently requires macOS or Linux")
    if len(data)>MAX_FILE: raise ValueError("Vault exceeds the file-size limit")
    path = Path(path)
    fd,name = tempfile.mkstemp(prefix=".pq-vault-",dir=str(path.parent))
    try:
        with os.fdopen(fd,"wb") as output:
            os.fchmod(output.fileno(),0o600); output.write(data); output.flush(); os.fsync(output.fileno())
        os.link(name,path,follow_symlinks=False)  # Atomic create-if-absent, never overwrite.
    finally: os.unlink(name)
    directory = os.open(str(path.parent),os.O_RDONLY | getattr(os,"O_DIRECTORY",0))
    try:
        try: os.fsync(directory)
        except OSError as error:
            if error.errno not in (errno.EINVAL,errno.ENOTSUP): raise
    finally: os.close(directory)


def metadata(doc):
    return dict(algorithm=doc["algorithm"],key_id=doc["key_id"],scope=SCOPE,
                controls_fbc=False,on_chain_quantum_protection=False)


def new(path, phrase):
    mldsa,_,_ = dependencies()
    doc = seal(mldsa.MLDSA44PrivateKey.generate().private_bytes_raw(),phrase)
    write_new(path,encode(doc)); return metadata(doc)


def recover(source, destination, phrase):
    doc,raw = read_file(source); unlock(doc,phrase)
    write_new(destination,raw); return metadata(doc)


def rekey(source, destination, old_phrase, new_phrase):
    doc,_ = read_file(source); seed = unlock(doc,old_phrase)
    replacement = seal(seed,new_phrase)
    write_new(destination,encode(replacement)); return metadata(replacement)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version",action="version",version="Fibercoin PQ offline tools — release candidate")
    commands = parser.add_subparsers(dest="command",required=True)
    for name in ("new","info","backup","rekey","export-public"):
        command = commands.add_parser(name); command.add_argument("--vault",type=Path,required=True)
        if name in ("backup","rekey","export-public"): command.add_argument("--out",type=Path,required=True)
    for name in ("restore","verify-backup"):
        command = commands.add_parser(name); command.add_argument("--backup",type=Path,required=True)
        if name == "restore": command.add_argument("--out",type=Path,required=True)
    args = parser.parse_args()
    try:
        if args.command == "new": result = new(args.vault,prompt(confirm=True))
        elif args.command in ("backup","restore"):
            result = recover(args.vault if args.command=="backup" else args.backup,args.out,prompt())
        else:
            source = args.backup if args.command=="verify-backup" else args.vault
            doc,_ = read_file(source); seed = unlock(doc,prompt()); result = metadata(doc)
            if args.command == "rekey":
                replacement = seal(seed,prompt(confirm=True));write_new(args.out,encode(replacement))
            elif args.command == "export-public":
                write_new(args.out,encode(dict(format=PUBLIC_FORMAT,public_key=doc["public_key"],**result)))
            elif args.command == "verify-backup": result["recovery_verified"] = True
        print(json.dumps(result,sort_keys=True))
    except (ValueError,OSError,KeyError) as error:
        parser.exit(1,"Error: "+str(error)+"\n")


if __name__=="__main__": main()
