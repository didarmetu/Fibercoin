// Copyright (c) 2026 The Fibercoin developers
// Distributed under the MIT software license; see COPYING.
#include "pq/masternode_auth.h"
#include "chainparams.h"
#include "coins.h"
#include "masternode.h"
#include "masternodeman.h"
#include "masternode-budget.h"
#include "masternode-payments.h"
#include "swifttx.h"
#include <algorithm>
#include <cstring>
#include <limits>

namespace PQMN {
namespace {
const unsigned char MAGIC[] = {'F','B','C','M','N','R','0','1'};
bool Regtest() { return Params().NetworkID() == CBaseChainParams::REGTEST; }
CScript Script(const std::vector<unsigned char>& key)
{
    unsigned char bytes[FBC_PQ_SCRIPT_SIZE];
    if (!fbc_pq_make_script(key.data(), key.size(), bytes, sizeof(bytes))) return CScript();
    return CScript(bytes, bytes + sizeof(bytes));
}
bool Keys(const CMasternode& mn, std::vector<unsigned char>& owner, std::vector<unsigned char>& oper)
{
    if (mn.sig.size() != REG_SIZE || !HasRegistrationPrefix(mn.sig)) return false;
    owner.assign(mn.sig.begin() + 8, mn.sig.begin() + 8 + FBC_PQ_PUBLIC_KEY_SIZE);
    oper.assign(mn.sig.begin() + 8 + FBC_PQ_PUBLIC_KEY_SIZE, mn.sig.begin() + 8 + 2 * FBC_PQ_PUBLIC_KEY_SIZE);
    return true;
}
void Prefix(CHashWriter& writer, const CMasternode& mn)
{
    // The owner-signed registration digest is the epoch: old operator messages
    // cannot be replayed after rotation, including an A -> B -> A key rotation.
    writer << std::string("Fibercoin/PQMN/message/v1") << Params().HashGenesisBlock()
           << RegistrationDigest(mn);
}
}

bool HasRegistrationPrefix(const std::vector<unsigned char>& proof)
{
    return proof.size() >= sizeof(MAGIC) && std::memcmp(proof.data(), MAGIC, sizeof(MAGIC)) == 0;
}
ChainGuard::ChainGuard()
{
    if (Regtest()) lock.reset(new CCriticalBlock(cs_main, "cs_main", __FILE__, __LINE__, true));
}
bool ProtectedCollateral(const CTxIn& vin)
{
    if (!Regtest()) return false;
    TRY_LOCK(cs_main, lockMain);
    if (!lockMain) return false;
    if (!pcoinsTip) return false;
    const CCoins* coins = pcoinsTip->AccessCoins(vin.prevout.hash);
    return coins && coins->IsAvailable(vin.prevout.n) &&
        fbc_pq_is_script(coins->vout[vin.prevout.n].scriptPubKey.data(), coins->vout[vin.prevout.n].scriptPubKey.size());
}
bool Applies(const CMasternode& mn)
{
    return HasRegistrationPrefix(mn.sig) || ProtectedCollateral(mn.vin);
}
std::vector<unsigned char> RegistrationProof(const std::vector<unsigned char>& owner,
                                              const std::vector<unsigned char>& oper)
{
    if (owner.size() != FBC_PQ_PUBLIC_KEY_SIZE || oper.size() != FBC_PQ_PUBLIC_KEY_SIZE || owner == oper)
        return std::vector<unsigned char>();
    std::vector<unsigned char> out(REG_SIZE, 0);
    std::copy(MAGIC, MAGIC + sizeof(MAGIC), out.begin());
    std::copy(owner.begin(), owner.end(), out.begin() + 8);
    std::copy(oper.begin(), oper.end(), out.begin() + 8 + owner.size());
    return out;
}
bool CollateralOwner(const CTxIn& vin, const std::vector<unsigned char>& owner)
{
    if (!Regtest() || owner.size() != FBC_PQ_PUBLIC_KEY_SIZE || !vin.scriptSig.empty() ||
        vin.nSequence != std::numeric_limits<unsigned int>::max()) return false;
    // Off-chain native callers can already hold budget/masternode locks.
    // Decline transiently rather than blocking in the opposite lock order.
    TRY_LOCK(cs_main, lockMain);
    if (!lockMain) return false;
    if (!pcoinsTip || !chainActive.Tip()) return false;
    const CCoins* coins = pcoinsTip->AccessCoins(vin.prevout.hash);
    if (!coins || !coins->IsAvailable(vin.prevout.n)) return false;
    const CTxOut& collateral = coins->vout[vin.prevout.n];
    if (collateral.nValue != MASTERNODE_COLLATERAL * COIN || collateral.scriptPubKey != Script(owner)) return false;
    const int depth = chainActive.Height() - coins->nHeight + 1;
    if (depth < MASTERNODE_MIN_CONFIRMATIONS) return false;
    if ((coins->IsCoinBase() || coins->IsCoinStake()) && depth < Params().COINBASE_MATURITY()) return false;
    return true;
}
uint256 RegistrationDigest(const CMasternode& mn)
{
    std::vector<unsigned char> owner, oper;
    if (!Keys(mn, owner, oper)) return uint256(0);
    CHashWriter writer(SER_GETHASH, PROTOCOL_VERSION);
    writer << std::string("Fibercoin/PQMN/registration/v1") << Params().HashGenesisBlock()
           << mn.vin.prevout << mn.addr.ToString() << mn.pubKeyCollateralAddress << mn.pubKeyMasternode
           << mn.sigTime << mn.protocolVersion << owner << oper;
    return writer.GetHash();
}
bool OperatorKey(const CMasternode& mn, std::vector<unsigned char>& key)
{
    key.clear();
    std::vector<unsigned char> owner, oper;
    if (!Regtest() || !Keys(mn, owner, oper) || owner == oper || !CollateralOwner(mn.vin, owner)) return false;
    const uint256 hash = RegistrationDigest(mn);
    if (!fbc_pq_verify_domain(owner.data(), owner.size(), reinterpret_cast<const unsigned char*>(&hash), sizeof(hash),
        mn.sig.data() + 8 + 2 * FBC_PQ_PUBLIC_KEY_SIZE, FBC_PQ_SIGNATURE_SIZE, FBC_PQ_DOMAIN_MN_REGISTER)) return false;
    key.swap(oper);
    return true;
}
bool VerifyOperator(const CMasternode& mn, const std::vector<unsigned char>& authorization,
                    const uint256& digest, unsigned int domain)
{
    std::vector<unsigned char> key;
    if (domain < FBC_PQ_DOMAIN_MN_PING || domain > FBC_PQ_DOMAIN_MN_SWIFT || !OperatorKey(mn, key)) return false;
    const CScript script = Script(key);
    return fbc_pq_check_domain(script.data(), script.size(), authorization.data(), authorization.size(),
        reinterpret_cast<const unsigned char*>(&digest), sizeof(digest), domain) == 1;
}
uint256 Digest(const CMasternodePing& m, const CMasternode& mn)
{
    CHashWriter w(SER_GETHASH, PROTOCOL_VERSION); Prefix(w, mn);
    w << m.vin << m.blockHash << m.sigTime; return w.GetHash();
}
uint256 Digest(const CMasternodePaymentWinner& m, const CMasternode& mn)
{
    CHashWriter w(SER_GETHASH, PROTOCOL_VERSION); Prefix(w, mn);
    w << m.vinMasternode << m.nBlockHeight << m.payee; return w.GetHash();
}
uint256 Digest(const CBudgetVote& m, const CMasternode& mn)
{
    CHashWriter w(SER_GETHASH, PROTOCOL_VERSION); Prefix(w, mn);
    w << m.vin << m.nProposalHash << m.nVote << m.nTime; return w.GetHash();
}
uint256 Digest(const CFinalizedBudgetVote& m, const CMasternode& mn)
{
    CHashWriter w(SER_GETHASH, PROTOCOL_VERSION); Prefix(w, mn);
    w << m.vin << m.nBudgetHash << m.nTime; return w.GetHash();
}
uint256 Digest(const CConsensusVote& m, const CMasternode& mn)
{
    CHashWriter w(SER_GETHASH, PROTOCOL_VERSION); Prefix(w, mn);
    w << m.vinMasternode << m.txHash << m.nBlockHeight; return w.GetHash();
}
bool VerifyPing(const CMasternodePing& ping, const CMasternode& mn)
{
    if (ping.vin != mn.vin || ping.sigTime < mn.sigTime || ping.sigTime > GetAdjustedTime() + 3600 ||
        ping.sigTime <= GetAdjustedTime() - 3600 || !ping.vin.scriptSig.empty()) return false;
    TRY_LOCK(cs_main, lockMain);
    if (!lockMain) return false;
    BlockMap::const_iterator block = mapBlockIndex.find(ping.blockHash);
    if (block == mapBlockIndex.end() || chainActive[block->second->nHeight] != block->second ||
        block->second->nHeight < chainActive.Height() - 24) return false;
    return VerifyOperator(mn, ping.vchSig, Digest(ping, mn), FBC_PQ_DOMAIN_MN_PING);
}
bool VerifyBroadcast(const CMasternodeBroadcast& mn)
{
    if (!Regtest() || mn.sigTime > GetAdjustedTime() + 3600 || mn.sigTime <= GetAdjustedTime() - 3600 ||
        mn.protocolVersion != PROTOCOL_VERSION || !mn.addr.IsValid() || mn.addr.GetPort() == 0 || mn.nLastDsq != 0) return false;
    std::vector<unsigned char> key;
    if (!OperatorKey(mn, key)) return false;
    return VerifyPing(mn.lastPing, mn);
}
bool Admit(CMasternodeBroadcast& broadcast)
{
    if (!VerifyBroadcast(broadcast)) return false;
    CMasternode* existing = mnodeman.Find(broadcast.vin);
    if (existing && broadcast.sigTime <= existing->sigTime) return false;
    if (existing && broadcast.sigTime - existing->sigTime < MASTERNODE_MIN_MNB_SECONDS) return false;
    mnodeman.UpdateMasternodeList(broadcast);
    CMasternode* accepted = mnodeman.Find(broadcast.vin);
    if (!accepted || accepted->sig != broadcast.sig) return false;
    // The embedded ping was already verified against this new epoch. Native
    // ping throttling must not leave the old operator's ping on a rotation.
    accepted->lastPing = broadcast.lastPing;
    mnodeman.mapSeenMasternodePing[broadcast.lastPing.GetHash()] = broadcast.lastPing;
    accepted->activeState = CMasternode::MASTERNODE_ENABLED;
    broadcast.Relay(); // P2P admission must announce the registration to other peers.
    return true;
}
CScript Payee(const CMasternode& mn)
{
    if (!Applies(mn)) return GetScriptForDestination(mn.pubKeyCollateralAddress.GetID());
    // Eligibility checks establish liveness separately. Accounting can hold
    // payment locks, so derive this immutable destination without chain locks.
    std::vector<unsigned char> owner, oper;
    if (!Regtest() || !Keys(mn, owner, oper) || owner == oper) return CScript();
    const uint256 digest = RegistrationDigest(mn);
    if (!fbc_pq_verify_domain(owner.data(), owner.size(), reinterpret_cast<const unsigned char*>(&digest), sizeof(digest),
        mn.sig.data() + 8 + 2 * FBC_PQ_PUBLIC_KEY_SIZE, FBC_PQ_SIGNATURE_SIZE, FBC_PQ_DOMAIN_MN_REGISTER)) return CScript();
    return Script(owner);
}
bool PaymentAlreadyVoted(const CTxIn& vin, int height)
{
    LOCK(cs_mapMasternodePayeeVotes);
    for (std::map<uint256, CMasternodePaymentWinner>::const_iterator it = masternodePayments.mapMasternodePayeeVotes.begin();
         it != masternodePayments.mapMasternodePayeeVotes.end(); ++it)
        if (it->second.vinMasternode.prevout == vin.prevout && it->second.nBlockHeight == height) return true;
    return false;
}
}
