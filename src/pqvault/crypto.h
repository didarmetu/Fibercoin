#ifndef FIBERCOIN_PQVAULT_CRYPTO_H
#define FIBERCOIN_PQVAULT_CRYPTO_H
#include <array>
#include <string>
#include <vector>

namespace pqvault {
// Offline vault primitive only: no transactions, RPC, network or file access.
struct Secret {
    std::array<unsigned char, 32> bytes;
    Secret();
    ~Secret();
    Secret(const Secret&) = delete;
    Secret& operator=(const Secret&) = delete;
};
typedef std::array<unsigned char, 16> Salt;
typedef std::array<unsigned char, 12> Nonce;
typedef std::array<unsigned char, 48> Ciphertext;
std::vector<unsigned char> PublicKey(const Secret& seed);
void RecoveryCheck(const Secret& seed);
void RandomSeed(Secret& seed);
void RandomParameters(Salt& salt, Nonce& nonce);
Ciphertext Encrypt(const Secret& seed, const std::string& password,
                   const Salt& salt, const Nonce& nonce, const std::string& aad);
void Decrypt(const Ciphertext& ciphertext, const std::string& password,
             const Salt& salt, const Nonce& nonce, const std::string& aad,
             Secret& output);
}
#endif
