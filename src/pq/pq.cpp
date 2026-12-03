// Copyright (c) 2026 The Fibercoin developers
// Distributed under the MIT software license; see COPYING.
#include "pq/pq.h"
#include "crypto/sha256.h"

#include <cstring>
extern "C" {
#include "pq/pqclean/ml-dsa-44/api.h"
}

namespace {
// OP_0 OP_VERIFY PUSH8 "FBCPQ001" PUSH32 SHA256(public key).
// Legacy Script always fails at OP_VERIFY. Do not use OP_RETURN: its outputs
// are pruned from the UTXO set and could not subsequently be spent.
const uint8_t PREFIX[] = {0x00, 0x69, 0x08, 'F', 'B', 'C', 'P', 'Q', '0', '0', '1', 0x20};
const uint8_t CONTEXT[] = FBC_PQ_CONTEXT;
const uint8_t STAKE_CONTEXT[] = FBC_PQ_STAKE_CONTEXT;
const uint8_t BLOCK_CONTEXT[] = FBC_PQ_BLOCK_CONTEXT;
const uint8_t MN_REGISTER[] = "Fibercoin/regtest/pq-mn-register/v1";
const uint8_t MN_PING[] = "Fibercoin/regtest/pq-mn-ping/v1";
const uint8_t MN_PAYMENT[] = "Fibercoin/regtest/pq-mn-payment/v1";
const uint8_t MN_BUDGET[] = "Fibercoin/regtest/pq-mn-budget/v1";
const uint8_t MN_FINAL[] = "Fibercoin/regtest/pq-mn-final/v1";
const uint8_t MN_SWIFT[] = "Fibercoin/regtest/pq-mn-swift/v1";
const uint8_t* GetContext(unsigned int domain, size_t& length)
{
    switch (domain) {
    case FBC_PQ_DOMAIN_SPEND: length = sizeof(CONTEXT) - 1; return CONTEXT;
    case FBC_PQ_DOMAIN_STAKE: length = sizeof(STAKE_CONTEXT) - 1; return STAKE_CONTEXT;
    case FBC_PQ_DOMAIN_BLOCK: length = sizeof(BLOCK_CONTEXT) - 1; return BLOCK_CONTEXT;
    case FBC_PQ_DOMAIN_MN_REGISTER: length = sizeof(MN_REGISTER) - 1; return MN_REGISTER;
    case FBC_PQ_DOMAIN_MN_PING: length = sizeof(MN_PING) - 1; return MN_PING;
    case FBC_PQ_DOMAIN_MN_PAYMENT: length = sizeof(MN_PAYMENT) - 1; return MN_PAYMENT;
    case FBC_PQ_DOMAIN_MN_BUDGET: length = sizeof(MN_BUDGET) - 1; return MN_BUDGET;
    case FBC_PQ_DOMAIN_MN_FINAL: length = sizeof(MN_FINAL) - 1; return MN_FINAL;
    case FBC_PQ_DOMAIN_MN_SWIFT: length = sizeof(MN_SWIFT) - 1; return MN_SWIFT;
    default: length = 0; return NULL;
    }
}
static_assert(FBC_PQ_PUBLIC_KEY_SIZE == PQCLEAN_MLDSA44_CLEAN_CRYPTO_PUBLICKEYBYTES, "ML-DSA public key size");
static_assert(FBC_PQ_SECRET_KEY_SIZE == PQCLEAN_MLDSA44_CLEAN_CRYPTO_SECRETKEYBYTES, "ML-DSA secret key size");
static_assert(FBC_PQ_SIGNATURE_SIZE == PQCLEAN_MLDSA44_CLEAN_CRYPTO_BYTES, "ML-DSA signature size");
}

int fbc_pq_keypair(uint8_t* pk, size_t pk_size, uint8_t* sk, size_t sk_size)
{
    if (!pk || !sk || pk_size != FBC_PQ_PUBLIC_KEY_SIZE || sk_size != FBC_PQ_SECRET_KEY_SIZE)
        return 0;
    return PQCLEAN_MLDSA44_CLEAN_crypto_sign_keypair(pk, sk) == 0;
}

int fbc_pq_sign(const uint8_t* sk, size_t sk_size, const uint8_t* digest,
                size_t digest_size, uint8_t* signature, size_t signature_size)
{
    return fbc_pq_sign_domain(sk, sk_size, digest, digest_size, signature, signature_size, FBC_PQ_DOMAIN_SPEND);
}

int fbc_pq_sign_domain(const uint8_t* sk, size_t sk_size, const uint8_t* digest,
                       size_t digest_size, uint8_t* signature, size_t signature_size, unsigned int domain)
{
    size_t context_size = 0;
    const uint8_t* context = GetContext(domain, context_size);
    if (!context) return 0;
    if (!sk || !digest || !signature || sk_size != FBC_PQ_SECRET_KEY_SIZE ||
        digest_size != FBC_PQ_DIGEST_SIZE || signature_size != FBC_PQ_SIGNATURE_SIZE)
        return 0;
    size_t written = 0;
    return PQCLEAN_MLDSA44_CLEAN_crypto_sign_signature_ctx(signature, &written,
        digest, digest_size, context, context_size, sk) == 0 && written == signature_size;
}

int fbc_pq_verify(const uint8_t* pk, size_t pk_size, const uint8_t* digest,
                  size_t digest_size, const uint8_t* signature, size_t signature_size)
{
    return fbc_pq_verify_domain(pk, pk_size, digest, digest_size, signature, signature_size, FBC_PQ_DOMAIN_SPEND);
}

int fbc_pq_verify_domain(const uint8_t* pk, size_t pk_size, const uint8_t* digest,
                         size_t digest_size, const uint8_t* signature, size_t signature_size, unsigned int domain)
{
    size_t context_size = 0;
    const uint8_t* context = GetContext(domain, context_size);
    if (!context) return 0;
    if (!pk || !digest || !signature || pk_size != FBC_PQ_PUBLIC_KEY_SIZE ||
        digest_size != FBC_PQ_DIGEST_SIZE || signature_size != FBC_PQ_SIGNATURE_SIZE)
        return 0;
    return PQCLEAN_MLDSA44_CLEAN_crypto_sign_verify_ctx(signature, signature_size,
        digest, digest_size, context, context_size, pk) == 0;
}

int fbc_pq_make_script(const uint8_t* pk, size_t pk_size, uint8_t* script, size_t script_size)
{
    if (!pk || !script || pk_size != FBC_PQ_PUBLIC_KEY_SIZE || script_size != FBC_PQ_SCRIPT_SIZE)
        return 0;
    std::memcpy(script, PREFIX, sizeof(PREFIX));
    CSHA256().Write(pk, pk_size).Finalize(script + sizeof(PREFIX));
    return 1;
}

int fbc_pq_is_script(const uint8_t* script, size_t script_size)
{
    return script && script_size == FBC_PQ_SCRIPT_SIZE && std::memcmp(script, PREFIX, sizeof(PREFIX)) == 0;
}

int fbc_pq_check_spend(const uint8_t* script, size_t script_size,
                       const uint8_t* auth, size_t auth_size,
                       const uint8_t* digest, size_t digest_size)
{
    return fbc_pq_check_domain(script, script_size, auth, auth_size, digest, digest_size, FBC_PQ_DOMAIN_SPEND);
}

int fbc_pq_check_domain(const uint8_t* script, size_t script_size,
                        const uint8_t* auth, size_t auth_size,
                        const uint8_t* digest, size_t digest_size, unsigned int domain)
{
    if (!fbc_pq_is_script(script, script_size) || !auth || auth_size != FBC_PQ_AUTH_SIZE || auth[0] != 1)
        return 0;
    uint8_t expected[FBC_PQ_SCRIPT_SIZE];
    if (!fbc_pq_make_script(auth + 1, FBC_PQ_PUBLIC_KEY_SIZE, expected, sizeof(expected)) ||
        std::memcmp(script, expected, sizeof(expected)) != 0)
        return 0;
    return fbc_pq_verify_domain(auth + 1, FBC_PQ_PUBLIC_KEY_SIZE, digest, digest_size,
        auth + 1 + FBC_PQ_PUBLIC_KEY_SIZE, FBC_PQ_SIGNATURE_SIZE, domain);
}
