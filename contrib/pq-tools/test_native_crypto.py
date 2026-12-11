#!/usr/bin/env python3
"""Compile and test the native crypto engine; no daemon or user vault access.

Uses public test passphrases and temporary build outputs only.
Run explicitly: python3 contrib/pq-tools/test_native_crypto.py -v
"""
import ctypes as C
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

import pqvault

BRIDGE = r'''
#include "crypto.h"
#include <algorithm>
using namespace pqvault;
extern "C" {
int vault_public(const unsigned char* seed, unsigned char* out) {
    try { Secret s; std::copy(seed,seed+32,s.bytes.begin());
          auto p=PublicKey(s); std::copy(p.begin(),p.end(),out); return 1; }
    catch (...) { return 0; }
}
int vault_proof(const unsigned char* seed) {
    try { Secret s; std::copy(seed,seed+32,s.bytes.begin()); RecoveryCheck(s); return 1; }
    catch (...) { return 0; }
}
int vault_crypt(int encrypt, const unsigned char* input, const char* pass, size_t plen,
                const unsigned char* salt, const unsigned char* nonce,
                const char* aad, size_t alen, unsigned char* out) {
    try {
        Secret s; Salt a; Nonce n;
        std::copy(salt,salt+16,a.begin()); std::copy(nonce,nonce+12,n.begin());
        if(encrypt) {
            std::copy(input,input+32,s.bytes.begin());
            auto c=Encrypt(s,std::string(pass,plen),a,n,std::string(aad,alen));
            std::copy(c.begin(),c.end(),out);
        } else {
            Ciphertext c; std::copy(input,input+48,c.begin());
            Decrypt(c,std::string(pass,plen),a,n,std::string(aad,alen),s);
            std::copy(s.bytes.begin(),s.bytes.end(),out);
        }
        return 1;
    } catch (...) { std::fill(out,out+(encrypt?48:32),0); return 0; }
}
}
'''


class NativeCryptoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="fibercoin-native-crypto-")
        cls.addClassCleanup(cls.build.cleanup)
        root = Path(__file__).resolve().parents[2]
        directory = Path(cls.build.name)
        bridge = directory / "bridge.cpp"
        bridge.write_text(BRIDGE)
        output = directory / ("crypto.dylib" if sys.platform == "darwin" else "crypto.so")
        prefix = os.environ.get("FBC_NATIVE_OPENSSL")
        if prefix:
            flags = ["-I"+prefix+"/include", "-L"+prefix+"/lib", "-lcrypto"]
        else:
            flags = shlex.split(subprocess.check_output(
                ["pkg-config", "--cflags", "--libs", "openssl"], text=True))
        subprocess.run([*shlex.split(os.environ.get("CXX", "c++")), "-std=c++11", "-O2",
                        "-Wall", "-Wextra", "-Werror", "-fPIC",
                        "-dynamiclib" if sys.platform == "darwin" else "-shared",
                        "-I"+str(root / "src/pqvault"), str(bridge),
                        str(root / "src/pqvault/crypto.cpp"), *flags, "-o", str(output)], check=True)
        cls.lib = C.CDLL(str(output))
        cls.lib.vault_public.argtypes = [C.c_void_p, C.c_void_p]
        cls.lib.vault_proof.argtypes = [C.c_void_p]
        cls.lib.vault_crypt.argtypes = [C.c_int, C.c_void_p, C.c_void_p, C.c_size_t,
                                       C.c_void_p, C.c_void_p, C.c_void_p, C.c_size_t, C.c_void_p]
        cls.seed = bytes(range(32))
        cls.phrase = "PUBLIC test passphrase 123"

    def public(self, seed):
        result = C.create_string_buffer(1312)
        self.assertEqual(self.lib.vault_public(seed, result), 1)
        return result.raw

    def crypt(self, encrypt, data, phrase, doc, aad=None):
        password = phrase.encode() if isinstance(phrase, str) else phrase
        associated = pqvault.aad(doc) if aad is None else aad
        output = C.create_string_buffer(48 if encrypt else 32)
        output.raw = b"X" * len(output)
        ok = self.lib.vault_crypt(encrypt, data, password, len(password),
            bytes.fromhex(doc["kdf"]["salt"]), bytes.fromhex(doc["cipher"]["nonce"]),
            associated, len(associated), output)
        return ok, output.raw

    def test_public_key_matches_python_and_recovery_proof(self):
        mldsa, _, _ = pqvault.dependencies()
        expected = mldsa.MLDSA44PrivateKey.from_seed_bytes(self.seed).public_key().public_bytes_raw()
        self.assertEqual(self.public(self.seed), expected)
        self.assertNotEqual(self.public(bytes(reversed(self.seed))), expected)
        self.assertEqual(self.lib.vault_proof(self.seed), 1)

    def test_python_vault_decrypts_natively(self):
        doc = pqvault.seal(self.seed, self.phrase)
        self.assertEqual(self.crypt(0, bytes.fromhex(doc["ciphertext"]), self.phrase, doc), (1, self.seed))

    def test_native_ciphertext_matches_python_and_recovers(self):
        doc = pqvault.seal(self.seed, self.phrase)
        ok, encrypted = self.crypt(1, self.seed, self.phrase, doc)
        self.assertEqual(ok, 1)
        self.assertEqual(encrypted.hex(), doc["ciphertext"])
        doc["ciphertext"] = encrypted.hex()
        self.assertEqual(pqvault.unlock(doc, self.phrase), self.seed)

    def test_wrong_password_tampering_and_metadata_rejected(self):
        doc = pqvault.seal(self.seed, self.phrase)
        ciphertext = bytes.fromhex(doc["ciphertext"])
        cases = [(ciphertext, "Wrong public password", None),
                 (ciphertext, self.phrase, pqvault.aad(doc)+b"x")]
        for index in (0, 31, 32, 47):
            bad = bytearray(ciphertext); bad[index] ^= 1
            cases.append((bytes(bad), self.phrase, None))
        for data, phrase, aad in cases:
            with self.subTest(phrase=phrase, aad=aad):
                self.assertEqual(self.crypt(0, data, phrase, doc, aad), (0, bytes(32)))

    def test_passphrase_limits_and_invalid_utf8(self):
        doc = pqvault.seal(self.seed, self.phrase)
        for phrase in ("short", "a"*1025, b"\xc0\x80"*12, b"\xed\xa0\x80"*12, "é"*11):
            self.assertEqual(self.crypt(1, self.seed, phrase, doc), (0, bytes(48)))
        phrase = "é"*12
        doc = pqvault.seal(self.seed, phrase)
        self.assertEqual(self.crypt(0, bytes.fromhex(doc["ciphertext"]), phrase, doc), (1,self.seed))

    def test_oversized_metadata_rejected(self):
        doc = pqvault.seal(self.seed, self.phrase)
        self.assertEqual(self.crypt(1, self.seed, self.phrase, doc, b"x"*8193), (0, bytes(48)))


if __name__ == "__main__":
    unittest.main()
