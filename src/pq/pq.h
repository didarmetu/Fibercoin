// Copyright (c) 2026 The Fibercoin developers
// Distributed under the MIT software license; see COPYING.
#ifndef FIBERCOIN_PQ_H
#define FIBERCOIN_PQ_H

#include <stddef.h>
#include <stdint.h>

// EXPERIMENTAL: private regtest only. These encodings are not a mainnet proposal.
#define FBC_PQ_PUBLIC_KEY_SIZE 1312
#define FBC_PQ_SECRET_KEY_SIZE 2560
#define FBC_PQ_SIGNATURE_SIZE 2420
#define FBC_PQ_DIGEST_SIZE 32
#define FBC_PQ_SCRIPT_SIZE 44
#define FBC_PQ_AUTH_SIZE (1 + FBC_PQ_PUBLIC_KEY_SIZE + FBC_PQ_SIGNATURE_SIZE)
#define FBC_PQ_CONTEXT "Fibercoin/regtest/pq-spend/v1"
#define FBC_PQ_STAKE_CONTEXT "Fibercoin/regtest/pq-stake/v1"
#define FBC_PQ_BLOCK_CONTEXT "Fibercoin/regtest/pq-block/v1"
enum { FBC_PQ_DOMAIN_SPEND = 0, FBC_PQ_DOMAIN_STAKE = 1, FBC_PQ_DOMAIN_BLOCK = 2,
       FBC_PQ_DOMAIN_MN_REGISTER = 3, FBC_PQ_DOMAIN_MN_PING = 4,
       FBC_PQ_DOMAIN_MN_PAYMENT = 5, FBC_PQ_DOMAIN_MN_BUDGET = 6,
       FBC_PQ_DOMAIN_MN_FINAL = 7, FBC_PQ_DOMAIN_MN_SWIFT = 8 };

#ifdef __cplusplus
extern "C" {
#endif

// Return 1 on success, 0 on malformed input or verification failure.
int fbc_pq_keypair(uint8_t* pk, size_t pk_size, uint8_t* sk, size_t sk_size);
int fbc_pq_sign(const uint8_t* sk, size_t sk_size, const uint8_t* digest,
                size_t digest_size, uint8_t* signature, size_t signature_size);
int fbc_pq_verify(const uint8_t* pk, size_t pk_size, const uint8_t* digest,
                  size_t digest_size, const uint8_t* signature, size_t signature_size);
int fbc_pq_make_script(const uint8_t* pk, size_t pk_size, uint8_t* script, size_t script_size);
int fbc_pq_is_script(const uint8_t* script, size_t script_size);
int fbc_pq_check_spend(const uint8_t* script, size_t script_size,
                       const uint8_t* auth, size_t auth_size,
                       const uint8_t* digest, size_t digest_size);
int fbc_pq_sign_domain(const uint8_t* sk, size_t sk_size, const uint8_t* digest,
                       size_t digest_size, uint8_t* signature, size_t signature_size, unsigned int domain);
int fbc_pq_verify_domain(const uint8_t* pk, size_t pk_size, const uint8_t* digest,
                         size_t digest_size, const uint8_t* signature, size_t signature_size, unsigned int domain);
int fbc_pq_check_domain(const uint8_t* script, size_t script_size,
                        const uint8_t* auth, size_t auth_size,
                        const uint8_t* digest, size_t digest_size, unsigned int domain);

#ifdef __cplusplus
}
#endif
#endif
