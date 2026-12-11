#include "crypto.h"
#include <algorithm>
#include <openssl/crypto.h>
#include <openssl/evp.h>
#include <openssl/opensslv.h>
#include <openssl/rand.h>
#include <memory>
#include <stdexcept>
#if OPENSSL_VERSION_NUMBER >= 0x30500000L
#include <openssl/params.h>
#endif

namespace pqvault {
Secret::Secret() { bytes.fill(0); }
Secret::~Secret() { OPENSSL_cleanse(bytes.data(), bytes.size()); }
namespace {
void Require(bool ok) { if (!ok) throw std::runtime_error("Native PQ vault cryptographic operation failed"); }
void Password(const std::string& s) {
    size_t count = 0;
    for (size_t i = 0; i < s.size();) {
        unsigned char c = s[i++];
        unsigned int cp; unsigned int need;
        if (c < 0x80) { cp = c; need = 0; }
        else if (c >= 0xc2 && c <= 0xdf) { cp = c & 31; need = 1; }
        else if (c >= 0xe0 && c <= 0xef) { cp = c & 15; need = 2; }
        else if (c >= 0xf0 && c <= 0xf4) { cp = c & 7; need = 3; }
        else throw std::runtime_error("Invalid UTF-8 passphrase");
        unsigned int n = need;
        while (n--) {
            if (i == s.size() || (static_cast<unsigned char>(s[i]) & 0xc0) != 0x80)
                throw std::runtime_error("Invalid UTF-8 passphrase");
            cp = (cp << 6) | (static_cast<unsigned char>(s[i++]) & 63);
        }
        if ((need == 1 && cp < 0x80) || (need == 2 && cp < 0x800) ||
            (need == 3 && cp < 0x10000) || cp > 0x10ffff || (cp >= 0xd800 && cp <= 0xdfff))
            throw std::runtime_error("Invalid UTF-8 passphrase");
        ++count;
    }
    if (count < 12 || s.size() > 1024)
        throw std::runtime_error("Passphrase requires at least 12 characters and at most 1024 UTF-8 bytes");
}
void Derive(const std::string& password, const Salt& salt, Secret& key) {
    Password(password);
    Require(EVP_PBE_scrypt(password.data(), password.size(), salt.data(), salt.size(),
                           65536, 8, 1, 128ULL * 1024 * 1024,
                           key.bytes.data(), key.bytes.size()) == 1);
}
#if OPENSSL_VERSION_NUMBER >= 0x30500000L
typedef std::unique_ptr<EVP_PKEY, decltype(&EVP_PKEY_free)> Key;
Key FromSeed(const Secret& seed) {
    std::unique_ptr<EVP_PKEY_CTX, decltype(&EVP_PKEY_CTX_free)> ctx(
        EVP_PKEY_CTX_new_from_name(NULL, "ML-DSA-44", NULL), EVP_PKEY_CTX_free);
    Require(bool(ctx));
    Require(EVP_PKEY_keygen_init(ctx.get()) == 1);
    // OpenSSL's parameter API is not const-correct; provider reads this seed.
    OSSL_PARAM params[] = {
        OSSL_PARAM_construct_octet_string("seed", const_cast<unsigned char*>(seed.bytes.data()), 32),
        OSSL_PARAM_construct_end()
    };
    Require(EVP_PKEY_CTX_set_params(ctx.get(), params) == 1);
    EVP_PKEY* raw = NULL;
    const int result = EVP_PKEY_generate(ctx.get(), &raw);
    Key key(raw, EVP_PKEY_free);
    Require(result == 1 && bool(key));
    return key;
}
#endif
}
void RandomSeed(Secret& seed) { Require(RAND_priv_bytes(seed.bytes.data(), 32) == 1); }
void RandomParameters(Salt& salt, Nonce& nonce) {
    Require(RAND_bytes(salt.data(), salt.size()) == 1);
    Require(RAND_bytes(nonce.data(), nonce.size()) == 1);
}
std::vector<unsigned char> PublicKey(const Secret& seed) {
#if OPENSSL_VERSION_NUMBER >= 0x30500000L
    Key key = FromSeed(seed);
    std::vector<unsigned char> publicKey(1312); size_t size = 0;
    Require(EVP_PKEY_get_octet_string_param(key.get(), "pub", publicKey.data(), publicKey.size(), &size) == 1);
    Require(size == publicKey.size()); return publicKey;
#else
    (void)seed;
    throw std::runtime_error("Native PQ vault requires OpenSSL 3.5 or newer with ML-DSA-44 support");
#endif
}
void RecoveryCheck(const Secret& seed) {
#if OPENSSL_VERSION_NUMBER >= 0x30500000L
    Key key = FromSeed(seed);
    std::array<unsigned char, 32> challenge;
    Require(RAND_bytes(challenge.data(), challenge.size()) == 1);
    char domain[] = "Fibercoin/PQTools/local-recovery-check/v1";
    OSSL_PARAM params[] = { OSSL_PARAM_construct_octet_string("context-string", domain, sizeof(domain)-1),
                            OSSL_PARAM_construct_end() };
    std::unique_ptr<EVP_MD_CTX, decltype(&EVP_MD_CTX_free)> sign(EVP_MD_CTX_new(), EVP_MD_CTX_free);
    std::unique_ptr<EVP_MD_CTX, decltype(&EVP_MD_CTX_free)> verify(EVP_MD_CTX_new(), EVP_MD_CTX_free);
    Require(bool(sign) && bool(verify));
    Require(EVP_DigestSignInit_ex(sign.get(), NULL, NULL, NULL, NULL, key.get(), params) == 1);
    std::array<unsigned char, 2420> signature; size_t size = signature.size();
    Require(EVP_DigestSign(sign.get(), signature.data(), &size, challenge.data(), challenge.size()) == 1);
    Require(size == signature.size());
    Require(EVP_DigestVerifyInit_ex(verify.get(), NULL, NULL, NULL, NULL, key.get(), params) == 1);
    Require(EVP_DigestVerify(verify.get(), signature.data(), size, challenge.data(), challenge.size()) == 1);
#else
    (void)seed;
    throw std::runtime_error("Native PQ vault requires OpenSSL 3.5 or newer with ML-DSA-44 support");
#endif
}
Ciphertext Encrypt(const Secret& seed, const std::string& password,
                   const Salt& salt, const Nonce& nonce, const std::string& aad) {
    if (aad.size() > 8192) throw std::runtime_error("Vault metadata exceeds limit");
    Secret key; Derive(password, salt, key);
    std::unique_ptr<EVP_CIPHER_CTX, decltype(&EVP_CIPHER_CTX_free)> ctx(EVP_CIPHER_CTX_new(), EVP_CIPHER_CTX_free);
    Require(bool(ctx)); Ciphertext out; int n = 0, total = 0;
    Require(EVP_EncryptInit_ex(ctx.get(), EVP_aes_256_gcm(), NULL, key.bytes.data(), nonce.data()) == 1);
    Require(EVP_EncryptUpdate(ctx.get(), NULL, &n, reinterpret_cast<const unsigned char*>(aad.data()), aad.size()) == 1);
    Require(EVP_EncryptUpdate(ctx.get(), out.data(), &n, seed.bytes.data(), seed.bytes.size()) == 1); total = n;
    Require(EVP_EncryptFinal_ex(ctx.get(), out.data()+total, &n) == 1); total += n;
    Require(total == 32);
    Require(EVP_CIPHER_CTX_ctrl(ctx.get(), EVP_CTRL_GCM_GET_TAG, 16, out.data()+32) == 1);
    return out;
}
void Decrypt(const Ciphertext& ciphertext, const std::string& password,
             const Salt& salt, const Nonce& nonce, const std::string& aad, Secret& output) {
    // Never publish unauthenticated plaintext, including on exceptions.
    OPENSSL_cleanse(output.bytes.data(), output.bytes.size());
    if (aad.size() > 8192) throw std::runtime_error("Vault metadata exceeds limit");
    Secret key, temporary; Derive(password, salt, key);
    std::unique_ptr<EVP_CIPHER_CTX, decltype(&EVP_CIPHER_CTX_free)> ctx(EVP_CIPHER_CTX_new(), EVP_CIPHER_CTX_free);
    Require(bool(ctx)); int n = 0, total = 0;
    Require(EVP_DecryptInit_ex(ctx.get(), EVP_aes_256_gcm(), NULL, key.bytes.data(), nonce.data()) == 1);
    Require(EVP_DecryptUpdate(ctx.get(), NULL, &n, reinterpret_cast<const unsigned char*>(aad.data()), aad.size()) == 1);
    Require(EVP_DecryptUpdate(ctx.get(), temporary.bytes.data(), &n, ciphertext.data(), 32) == 1); total = n;
    std::array<unsigned char, 16> tag;
    std::copy(ciphertext.begin()+32, ciphertext.end(), tag.begin());
    Require(EVP_CIPHER_CTX_ctrl(ctx.get(), EVP_CTRL_GCM_SET_TAG, 16, tag.data()) == 1);
    unsigned char finalBuffer[16];
    const int authenticated = EVP_DecryptFinal_ex(ctx.get(), finalBuffer, &n);
    OPENSSL_cleanse(finalBuffer, sizeof(finalBuffer));
    if (authenticated != 1) throw std::runtime_error("Wrong passphrase or damaged key vault");
    Require(total == 32 && n == 0);
    output.bytes = temporary.bytes;
}
}
