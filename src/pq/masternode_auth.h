// Copyright (c) 2026 The Fibercoin developers
// Distributed under the MIT software license; see COPYING.
#ifndef FIBERCOIN_PQ_MASTERNODE_AUTH_H
#define FIBERCOIN_PQ_MASTERNODE_AUTH_H
#include "pq/pq.h"
#include "script/script.h"
#include "uint256.h"
#include "sync.h"
#include <memory>
#include <vector>

class CMasternode;
class CMasternodeBroadcast;
class CMasternodePing;
class CMasternodePaymentWinner;
class CBudgetVote;
class CFinalizedBudgetVote;
class CConsensusVote;
class CTxIn;

namespace PQMN {
// Preserve main -> off-chain-lock ordering on the experimental network only.
class ChainGuard {
    std::unique_ptr<CCriticalBlock> lock;
public:
    ChainGuard();
    explicit operator bool() const { return !lock || static_cast<bool>(*lock); }
};
static const size_t REG_SIZE = 8 + 2 * FBC_PQ_PUBLIC_KEY_SIZE + FBC_PQ_SIGNATURE_SIZE;
bool HasRegistrationPrefix(const std::vector<unsigned char>& proof);
bool ProtectedCollateral(const CTxIn& vin);
bool Applies(const CMasternode& mn);
std::vector<unsigned char> RegistrationProof(const std::vector<unsigned char>& owner,
                                              const std::vector<unsigned char>& oper);
bool CollateralOwner(const CTxIn& vin, const std::vector<unsigned char>& owner);
uint256 RegistrationDigest(const CMasternode& mn);
bool OperatorKey(const CMasternode& mn, std::vector<unsigned char>& key);
bool VerifyBroadcast(const CMasternodeBroadcast& mn);
bool VerifyOperator(const CMasternode& mn, const std::vector<unsigned char>& authorization,
                    const uint256& digest, unsigned int domain);
bool VerifyPing(const CMasternodePing& ping, const CMasternode& mn);
bool Admit(CMasternodeBroadcast& broadcast);
CScript Payee(const CMasternode& mn);
bool PaymentAlreadyVoted(const CTxIn& vin, int height);
uint256 Digest(const CMasternodePing& message, const CMasternode& mn);
uint256 Digest(const CMasternodePaymentWinner& message, const CMasternode& mn);
uint256 Digest(const CBudgetVote& message, const CMasternode& mn);
uint256 Digest(const CFinalizedBudgetVote& message, const CMasternode& mn);
uint256 Digest(const CConsensusVote& message, const CMasternode& mn);
}
#endif
