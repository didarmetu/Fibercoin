#!/usr/bin/env python3
"""Versioned encrypted external key files for Fibercoin PQ private regtest.

AES-256-GCM authenticates the secret key and public metadata. Fixed scrypt
parameters bound untrusted-file resource use. This is not wallet.dat storage.
"""
import errno
import getpass
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import warnings

PK_SIZE, SK_SIZE = 1312, 2560
FORMAT = "fibercoin-pq-regtest-encrypted-v1"
MAX_FILE = 16_384
SCRYPT_N, SCRYPT_R, SCRYPT_P = 65_536, 8, 1


def prompt_passphrase(confirm=False):
    if not sys.stdin.isatty():
        raise ValueError("An interactive terminal is required for the wallet passphrase")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            phrase = getpass.getpass("Wallet passphrase: ")
            passphrase_bytes(phrase)
            if confirm and phrase != getpass.getpass("Confirm wallet passphrase: "):
                raise ValueError("Passphrases do not match")
        return phrase
    except (getpass.GetPassWarning, EOFError):
        raise ValueError("Secure interactive passphrase input is unavailable") from None


def passphrase_bytes(phrase):
    if not isinstance(phrase, str) or len(phrase) < 12:
        raise ValueError("Use a passphrase of at least 12 characters")
    encoded = phrase.encode("utf-8")
    if len(encoded) > 1024:
        raise ValueError("Passphrase is too long")
    return encoded


def _hex(value, length):
    if not isinstance(value, str) or len(value) != length * 2 or value != value.lower():
        raise ValueError("Invalid encrypted wallet encoding")
    try: data = bytes.fromhex(value)
    except ValueError: raise ValueError("Invalid encrypted wallet encoding") from None
    if len(data) != length or data.hex() != value:
        raise ValueError("Invalid encrypted wallet encoding")
    return data


def _support():
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    except ImportError:
        raise ValueError("Encrypted wallets require the Python cryptography package") from None
    return AESGCM, Scrypt


def _aad(doc):
    header = {k: v for k, v in doc.items() if k != "ciphertext"}
    return json.dumps(header, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def validate_encrypted(doc):
    expected = {"format", "network", "algorithm", "address", "public_key", "kdf", "cipher", "ciphertext"}
    if not isinstance(doc, dict) or set(doc) != expected or doc["format"] != FORMAT or \
            doc["network"] != "regtest" or doc["algorithm"] != "ML-DSA-44":
        raise ValueError("Unsupported encrypted wallet schema")
    if not isinstance(doc["address"], str) or len(doc["address"]) > 256 or \
            not doc["address"].startswith("fbc-pq-regtest-v1:"):
        raise ValueError("Invalid encrypted wallet address")
    _hex(doc["public_key"], PK_SIZE)
    kdf, cipher = doc["kdf"], doc["cipher"]
    if not isinstance(kdf, dict) or set(kdf) != {"name", "n", "r", "p", "salt"} or \
            kdf["name"] != "scrypt" or any(type(kdf[k]) is not int for k in ("n", "r", "p")) or \
            (kdf["n"], kdf["r"], kdf["p"]) != (SCRYPT_N, SCRYPT_R, SCRYPT_P):
        raise ValueError("Unsupported wallet KDF parameters")
    _hex(kdf["salt"], 16)
    if not isinstance(cipher, dict) or set(cipher) != {"name", "nonce"} or cipher["name"] != "AES-256-GCM":
        raise ValueError("Unsupported wallet cipher")
    _hex(cipher["nonce"], 12)
    _hex(doc["ciphertext"], SK_SIZE + 16)


def seal(pk, sk, address, phrase):
    if len(pk) != PK_SIZE or len(sk) != SK_SIZE:
        raise ValueError("Invalid ML-DSA key sizes")
    password = passphrase_bytes(phrase)
    AESGCM, Scrypt = _support()
    salt, nonce = os.urandom(16), os.urandom(12)
    doc = {"format": FORMAT, "network": "regtest", "algorithm": "ML-DSA-44", "address": address,
           "public_key": pk.hex(), "kdf": {"name": "scrypt", "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P, "salt": salt.hex()},
           "cipher": {"name": "AES-256-GCM", "nonce": nonce.hex()}}
    key = Scrypt(salt=salt, length=32, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(password)
    doc["ciphertext"] = AESGCM(key).encrypt(nonce, sk, _aad(doc)).hex()
    validate_encrypted(doc)
    return doc


def unlock(doc, phrase):
    validate_encrypted(doc)  # validate bounds before invoking a KDF
    password = passphrase_bytes(phrase)
    AESGCM, Scrypt = _support()
    from cryptography.exceptions import InvalidTag
    kdf = doc["kdf"]
    key = Scrypt(salt=_hex(kdf["salt"], 16), length=32, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(password)
    try:
        return AESGCM(key).decrypt(_hex(doc["cipher"]["nonce"], 12), _hex(doc["ciphertext"], SK_SIZE + 16), _aad(doc))
    except InvalidTag:
        raise ValueError("Wrong passphrase or damaged encrypted wallet") from None


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ValueError("Duplicate JSON wallet field")
        result[key] = value
    return result


def read_document(path):
    if not hasattr(os, "O_NOFOLLOW"):
        raise ValueError("Secure wallet file access requires a POSIX O_NOFOLLOW platform")
    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(str(path), flags)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) not in (0o600, 0o400) or \
                info.st_uid != os.getuid() or info.st_nlink != 1:
            raise ValueError("Wallet must be an owned regular file, mode 0600 or 0400, without hard links")
        if info.st_size > MAX_FILE: raise ValueError("Wallet file is too large")
        raw = handle.read(MAX_FILE + 1)
        if len(raw) > MAX_FILE: raise ValueError("Wallet file is too large")
    try: doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
    except (UnicodeError, json.JSONDecodeError): raise ValueError("Invalid wallet JSON") from None
    if not isinstance(doc, dict): raise ValueError("Invalid wallet object")
    return doc, raw


def write_new(path, raw):
    """Publish a fully written mode-0600 file; an existing path is never replaced."""
    path = Path(path)
    if len(raw) > MAX_FILE: raise ValueError("Wallet file is too large")
    fd, name = tempfile.mkstemp(prefix=".pq-wallet-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(raw); handle.flush(); os.fsync(handle.fileno())
        # link() is an atomic create-if-absent publication, including for dangling
        # destination symlinks. Unlink the private temporary name before returning.
        os.link(name, path, follow_symlinks=False)
    finally:
        os.unlink(name)
    directory = os.open(str(path.parent), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        try: os.fsync(directory)
        except OSError as error:
            if error.errno not in (errno.EINVAL, errno.ENOTSUP): raise
    finally: os.close(directory)


def encode(doc):
    return (json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
