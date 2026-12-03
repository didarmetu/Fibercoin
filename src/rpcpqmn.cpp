// Copyright (c) 2026 The Fibercoin developers
// Distributed under the MIT software license; see COPYING.
// Private-regtest native masternode message laboratory; public keys only.
#include "chainparams.h"
#include "core_io.h"
#include "masternode.h"
#include "masternodeman.h"
#include "masternode-budget.h"
#include "masternode-payments.h"
#include "pq/masternode_auth.h"
#include "rpcserver.h"
#include "streams.h"
#include "swifttx.h"
#include "spork.h"
#include "utilstrencodings.h"
#include <algorithm>
#include <boost/foreach.hpp>
#include <univalue.h>

namespace {
template<class T> std::string Wire(const T& object)
{
    CDataStream stream(SER_NETWORK, PROTOCOL_VERSION); stream << object;
    return HexStr(stream.begin(), stream.end());
}
template<class T> T Decode(const UniValue& request)
{
    if (!request["hex"].isStr() || request["hex"].get_str().size() > 40000 || !IsHex(request["hex"].get_str()))
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Expected bounded native message hex");
    const std::vector<unsigned char> bytes = ParseHex(request["hex"].get_str());
    CDataStream stream(bytes, SER_NETWORK, PROTOCOL_VERSION);
    T message;
    try { stream >> message; } catch (const std::exception&) {
        throw JSONRPCError(RPC_DESERIALIZATION_ERROR, "Cannot decode native message");
    }
    if (!stream.empty() || Wire(message) != request["hex"].get_str())
        throw JSONRPCError(RPC_DESERIALIZATION_ERROR, "Noncanonical native message");
    return message;
}
std::vector<unsigned char> Key(const UniValue& request, const std::string& name)
{
    const UniValue& value = request[name];
    if (!value.isStr() || !IsHex(value.get_str())) throw JSONRPCError(RPC_INVALID_PARAMETER, "Invalid public key: " + name);
    const std::vector<unsigned char> key = ParseHex(value.get_str());
    if (key.size() != FBC_PQ_PUBLIC_KEY_SIZE) throw JSONRPCError(RPC_INVALID_PARAMETER, "Invalid public key size");
    return key;
}
std::vector<unsigned char> Authorization(const std::vector<unsigned char>& key)
{
    std::vector<unsigned char> auth(FBC_PQ_AUTH_SIZE, 0); auth[0] = 1;
    std::copy(key.begin(), key.end(), auth.begin() + 1); return auth;
}
void Complete(std::vector<unsigned char>& envelope, const UniValue& request, const std::string& field)
{
    if (request[field].isNull()) return; // also accepts a complete signed wire message
    if (!request[field].isStr() || !IsHex(request[field].get_str()))
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Invalid signature hex");
    const std::vector<unsigned char> sig = ParseHex(request[field].get_str());
    if (sig.size() != FBC_PQ_SIGNATURE_SIZE || envelope.size() < sig.size())
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Invalid signature size");
    std::copy(sig.begin(), sig.end(), envelope.end() - sig.size());
}
std::string RawHash(const uint256& hash)
{
    const unsigned char* p = reinterpret_cast<const unsigned char*>(&hash);
    return HexStr(p, p + sizeof(hash));
}
template<class T> UniValue Prepared(const T& message, const uint256& digest, unsigned int domain)
{
    UniValue result(UniValue::VOBJ);
    result.push_back(Pair("hex", Wire(message)));
    result.push_back(Pair("digest", RawHash(digest)));
    result.push_back(Pair("domain", (int)domain)); return result;
}
template<class T> UniValue Checked(const T& message, bool applied)
{
    UniValue result(UniValue::VOBJ);
    result.push_back(Pair("hex", Wire(message)));
    result.push_back(Pair("verified", true)); result.push_back(Pair("applied", applied)); return result;
}
CTxIn Input(const UniValue& request)
{
    const uint256 hash = ParseHashUV(request["txid"], "txid");
    if (!request["vout"].isNum() || request["vout"].get_int() < 0)
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Expected nonnegative integer vout");
    return CTxIn(hash, request["vout"].get_int());
}
// Native legacy fields remain routing identifiers only. These publicly
// derivable EC keys never authenticate a protected message or receive rewards.
CPubKey Identity(const std::vector<unsigned char>& key, const char* role)
{
    CHashWriter w(SER_GETHASH, PROTOCOL_VERSION); w << std::string(role) << key;
    const uint256 scalar = w.GetHash();
    CKey ec; const unsigned char* p = reinterpret_cast<const unsigned char*>(&scalar);
    ec.Set(p, p + sizeof(scalar), true);
    if (!ec.IsValid()) throw JSONRPCError(RPC_INTERNAL_ERROR, "Invalid deterministic routing identifier");
    return ec.GetPubKey();
}
void Require(bool valid, const std::string& reason)
{
    if (!valid) throw JSONRPCError(RPC_VERIFY_REJECTED, reason);
}
}

UniValue pqmnauth(const UniValue& params, bool fHelp)
{
    if (fHelp || params.size() != 1)
        throw std::runtime_error("pqmnauth \"json_request\"\nPrivate regtest native masternode authentication. Actions: prepare, verify, submit, status, final_template, final_submit, quorum_status. No private keys accepted.");
    if (Params().NetworkID() != CBaseChainParams::REGTEST)
        throw JSONRPCError(RPC_METHOD_NOT_FOUND, "PQ masternode experiment is private regtest only");
    UniValue request;
    if (!params[0].isStr() || params[0].get_str().size() > 65536 || !request.read(params[0].get_str()) ||
        !request.isObject() || !request["action"].isStr())
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Expected bounded JSON request string");
    const std::string action = request["action"].get_str();
    if (action != "prepare" && action != "submit" && action != "verify" && action != "status" && action != "final_template" && action != "final_submit" && action != "quorum_status")
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Unknown action");
    LOCK(cs_main);
    if (!chainActive.Tip()) throw JSONRPCError(RPC_IN_WARMUP, "Chain not ready");
    if (action == "quorum_status") {
        UniValue result(UniValue::VOBJ);
        LOCK(budget.cs);
        if (request["proposal"].isStr()) {
            CBudgetProposal* proposal = budget.FindProposal(ParseHashUV(request["proposal"], "proposal"));
            result.push_back(Pair("proposal_exists", proposal != NULL));
            if (proposal) {
                result.push_back(Pair("yeas", proposal->GetYeas()));
                result.push_back(Pair("nays", proposal->GetNays()));
                result.push_back(Pair("abstains", proposal->GetAbstains()));
                result.push_back(Pair("stored_budget_votes", (int)proposal->mapVotes.size()));
            }
        }
        if (request["finalized"].isStr()) {
            CFinalizedBudget* final = budget.FindFinalizedBudget(ParseHashUV(request["finalized"], "finalized"));
            result.push_back(Pair("finalized_exists", final != NULL));
            if (final) {
                result.push_back(Pair("final_votes", final->GetVoteCount()));
                result.push_back(Pair("stored_final_votes", (int)final->mapVotes.size()));
            }
        }
        if (request["transaction"].isStr()) {
            const uint256 hash = ParseHashUV(request["transaction"], "transaction");
            std::map<uint256, CTransactionLock>::iterator lock = mapTxLocks.find(hash);
            result.push_back(Pair("request_accepted", mapTxLockReq.count(hash) != 0));
            result.push_back(Pair("swift_required", SWIFTTX_SIGNATURES_REQUIRED));
            result.push_back(Pair("swift_active", PQSwiftLockActive(hash)));
            result.push_back(Pair("swift_height", lock == mapTxLocks.end() ? 0 : lock->second.nBlockHeight));
            result.push_back(Pair("swift_votes", lock == mapTxLocks.end() ? 0 : lock->second.CountSignatures()));
            result.push_back(Pair("stored_swift_votes", lock == mapTxLocks.end() ? 0 : (int)lock->second.vecConsensusVotes.size()));
            bool mapped = mapTxLockReq.count(hash) != 0;
            if (mapped) {
                BOOST_FOREACH (const CTxIn& in, mapTxLockReq[hash].vin)
                    if (!mapLockedInputs.count(in.prevout) || mapLockedInputs[in.prevout] != hash) mapped = false;
            }
            result.push_back(Pair("inputs_actively_locked", mapped && PQSwiftLockActive(hash)));
        }
        return result;
    }
    if (action == "final_template" || action == "final_submit") {
        LOCK(budget.cs);
        CFinalizedBudgetBroadcast m;
        if (action == "final_template") {
            CBudgetProposal* proposal = budget.FindProposal(ParseHashUV(request["proposal"], "proposal"));
            Require(proposal != NULL, "Unknown proposal");
            std::string error;
            Require(proposal->IsValid(error), "Invalid source proposal: " + error);
            CTxBudgetPayment payment;
            payment.nProposalHash = proposal->GetHash(); payment.payee = proposal->GetPayee(); payment.nAmount = proposal->GetAmount();
            std::vector<CTxBudgetPayment> payments(1, payment);
            // A nonzero placeholder is needed for definition validation only.
            // Actual admission always checks the real confirmed fee transaction.
            m = CFinalizedBudgetBroadcast("pq-stage5-final", proposal->GetBlockStart(), payments, uint256(1));
            Require(m.IsValid(error, false), "Invalid final definition: " + error);
            UniValue result(UniValue::VOBJ);
            result.push_back(Pair("hex", Wire(m))); result.push_back(Pair("hash", m.GetHash().ToString()));
            result.push_back(Pair("fee_amount", (int64_t)BUDGET_FEE_TX)); return result;
        }
        m = Decode<CFinalizedBudgetBroadcast>(request);
        m.nFeeTXHash = ParseHashUV(request["fee"], "fee");
        std::string error;
        Require(m.IsValid(error), "Invalid finalized budget: " + error);
        Require(budget.AddFinalizedBudget(m), "Finalized-budget admission rejected");
        budget.mapSeenFinalizedBudgets.insert(std::make_pair(m.GetHash(), m)); m.Relay();
        UniValue result = Checked(m, true); result.push_back(Pair("hash", m.GetHash().ToString())); return result;
    }
    if (action == "status") {
        const CTxIn vin = Input(request);
        CMasternode* mn = mnodeman.Find(vin);
        UniValue result(UniValue::VOBJ);
        std::vector<unsigned char> key;
        if (mn && PQMN::HasRegistrationPrefix(mn->sig)) mn->Check(true);
        const bool live = mn && PQMN::OperatorKey(*mn, key);
        result.push_back(Pair("registered", mn != NULL));
        result.push_back(Pair("live", live));
        result.push_back(Pair("enabled", live && mn->IsEnabled()));
        if (mn) {
            result.push_back(Pair("registration_time", mn->sigTime));
            result.push_back(Pair("ping_time", mn->lastPing.sigTime));
            result.push_back(Pair("registration_hex", Wire(CMasternodeBroadcast(*mn))));
            result.push_back(Pair("ping_hex", Wire(mn->lastPing)));
        }
        if (request["height"].isNum()) {
            const int height = request["height"].get_int();
            int count = 0;
            LOCK(cs_mapMasternodePayeeVotes);
            for (std::map<uint256, CMasternodePaymentWinner>::const_iterator it = masternodePayments.mapMasternodePayeeVotes.begin();
                 it != masternodePayments.mapMasternodePayeeVotes.end(); ++it)
                if (it->second.vinMasternode.prevout == vin.prevout && it->second.nBlockHeight == height) ++count;
            result.push_back(Pair("cached_payment_votes_at_height", count));
        }
        if (live) {
            result.push_back(Pair("operator", HexStr(key.begin(), key.end())));
            result.push_back(Pair("epoch", RawHash(PQMN::RegistrationDigest(*mn))));
            const CScript payee = PQMN::Payee(*mn);
            result.push_back(Pair("payee", HexStr(payee.begin(), payee.end())));
        }
        return result;
    }
    if (!request["kind"].isStr()) throw JSONRPCError(RPC_INVALID_PARAMETER, "Expected message kind");
    const std::string kind = request["kind"].get_str();
    const bool prepare = action == "prepare", submit = action == "submit";
    if (prepare && chainActive.Height() < 12)
        throw JSONRPCError(RPC_INVALID_PARAMETER, "At least 12 blocks required for native ping templates");
    if (kind == "registration") {
        CMasternodeBroadcast m;
        if (prepare) {
            const std::vector<unsigned char> owner = Key(request, "owner"), oper = Key(request, "operator");
            Require(owner != oper, "Collateral owner and operator must use separate keys");
            const CTxIn vin = Input(request);
            Require(PQMN::CollateralOwner(vin, owner), "Invalid, immature, spent, wrong-value or wrong-owner collateral");
            if (!request["address"].isStr()) throw JSONRPCError(RPC_INVALID_PARAMETER, "Expected numeric service address");
            CService address;
            if (!Lookup(request["address"].get_str().c_str(), address, 26942, false) || !address.IsValid() || !address.GetPort())
                throw JSONRPCError(RPC_INVALID_PARAMETER, "Invalid numeric service address");
            m = CMasternodeBroadcast(address, vin, Identity(owner, "PQMN/owner-id"), Identity(oper, "PQMN/operator-id"), PROTOCOL_VERSION);
            m.sigTime = GetAdjustedTime(); m.nLastDsq = 0;
            m.sig = PQMN::RegistrationProof(owner, oper);
            if (chainActive.Height() < 12) throw JSONRPCError(RPC_INVALID_PARAMETER, "At least 12 blocks required");
            m.lastPing = CMasternodePing(m.vin);
            m.lastPing.sigTime = m.sigTime;
            m.lastPing.vchSig = Authorization(oper);
            UniValue result = Prepared(m, PQMN::RegistrationDigest(m), FBC_PQ_DOMAIN_MN_REGISTER);
            result.push_back(Pair("ping_digest", RawHash(PQMN::Digest(m.lastPing, m))));
            return result;
        }
        m = Decode<CMasternodeBroadcast>(request);
        Require(m.sig.size() == PQMN::REG_SIZE && m.lastPing.vchSig.size() == FBC_PQ_AUTH_SIZE, "Malformed registration envelopes");
        Complete(m.sig, request, "signature"); Complete(m.lastPing.vchSig, request, "ping_signature");
        Require(PQMN::VerifyBroadcast(m), "Invalid protected registration authorization");
        if (submit) {
            int dos = 0;
            Require(m.CheckAndUpdate(dos) && m.CheckInputsAndAdd(dos), "Registration replay, stale epoch or admission failure");
        }
        return Checked(m, submit);
    }
    if (kind == "ping") {
        CMasternodePing m;
        if (prepare) { CTxIn vin = Input(request); m = CMasternodePing(vin); }
        else m = Decode<CMasternodePing>(request);
        CMasternode* mn = mnodeman.Find(m.vin);
        std::vector<unsigned char> key;
        Require(mn && PQMN::OperatorKey(*mn, key), "No live protected registration");
        if (prepare) { m.vchSig = Authorization(key); return Prepared(m, PQMN::Digest(m, *mn), FBC_PQ_DOMAIN_MN_PING); }
        Complete(m.vchSig, request, "signature");
        Require(PQMN::VerifyPing(m, *mn), "Invalid protected ping authorization");
        if (submit) { int dos = 0; Require(m.CheckAndUpdate(dos), "Ping replay or interval rejection"); }
        return Checked(m, submit);
    }
    if (kind == "payment") {
        CMasternodePaymentWinner m;
        if (prepare) { m.vinMasternode = Input(request); m.nBlockHeight = request["height"].get_int(); }
        else m = Decode<CMasternodePaymentWinner>(request);
        CMasternode* mn = mnodeman.Find(m.vinMasternode);
        std::vector<unsigned char> key;
        Require(mn && PQMN::OperatorKey(*mn, key), "No live protected registration");
        if (prepare) {
            m.payee = PQMN::Payee(*mn);
            if (request["payee"].isStr()) {
                const std::string script = request["payee"].get_str();
                if (!IsHex(script) || script.size() > 2000) throw JSONRPCError(RPC_INVALID_PARAMETER, "Invalid bounded payee script");
                const std::vector<unsigned char> bytes = ParseHex(script);
                m.payee = CScript(bytes.begin(), bytes.end());
            }
            m.vchSig = Authorization(key);
            return Prepared(m, PQMN::Digest(m, *mn), FBC_PQ_DOMAIN_MN_PAYMENT);
        }
        Complete(m.vchSig, request, "signature");
        Require(m.SignatureValid(), "Invalid protected payment authorization");
        if (submit) {
            Require(m.nBlockHeight >= chainActive.Height() - 10 && m.nBlockHeight <= chainActive.Height() + 20 &&
                    m.nBlockHeight >= 101 && mn->IsEnabled(), "Payment vote height or node state invalid");
            const int rank = mnodeman.GetMasternodeRank(m.vinMasternode, m.nBlockHeight - 100, ActiveProtocol());
            Require(rank >= 1 && rank <= MNPAYMENTS_SIGNATURES_TOTAL, "Payment voter rank invalid");
            Require(!PQMN::PaymentAlreadyVoted(m.vinMasternode, m.nBlockHeight), "Payment vote replay or duplicate-height vote");
            Require(masternodePayments.CanVote(m.vinMasternode.prevout, m.nBlockHeight) &&
                    masternodePayments.AddWinningMasternode(m), "Payment vote replay or admission failure");
            m.Relay();
        }
        return Checked(m, submit);
    }
    if (kind == "budget") {
        CBudgetVote m;
        if (prepare) {
            m.vin = Input(request); m.nProposalHash = ParseHashUV(request["target"], "target");
            m.nVote = request["vote"].get_int(); m.nTime = GetAdjustedTime();
        } else m = Decode<CBudgetVote>(request);
        CMasternode* mn = mnodeman.Find(m.vin); std::vector<unsigned char> key;
        Require(mn && PQMN::OperatorKey(*mn, key), "No live protected registration");
        if (prepare) { m.vchSig = Authorization(key); return Prepared(m, PQMN::Digest(m, *mn), FBC_PQ_DOMAIN_MN_BUDGET); }
        Complete(m.vchSig, request, "signature");
        const bool check = !request["skip_legacy_check"].isBool() || !request["skip_legacy_check"].get_bool();
        Require(m.SignatureValid(check), "Invalid protected budget authorization");
        if (submit) {
            Require(budget.FindProposal(m.nProposalHash) != NULL, "Unknown proposal; verification alone does not count a vote");
            std::string error; Require(budget.UpdateProposal(m, NULL, error), "Budget vote rejected: " + error); m.Relay();
        }
        return Checked(m, submit);
    }
    if (kind == "final") {
        CFinalizedBudgetVote m;
        if (prepare) { m.vin = Input(request); m.nBudgetHash = ParseHashUV(request["target"], "target"); m.nTime = GetAdjustedTime(); }
        else m = Decode<CFinalizedBudgetVote>(request);
        CMasternode* mn = mnodeman.Find(m.vin); std::vector<unsigned char> key;
        Require(mn && PQMN::OperatorKey(*mn, key), "No live protected registration");
        if (prepare) { m.vchSig = Authorization(key); return Prepared(m, PQMN::Digest(m, *mn), FBC_PQ_DOMAIN_MN_FINAL); }
        Complete(m.vchSig, request, "signature");
        const bool check = !request["skip_legacy_check"].isBool() || !request["skip_legacy_check"].get_bool();
        Require(m.SignatureValid(check), "Invalid protected finalized-budget authorization");
        if (submit) {
            Require(budget.FindFinalizedBudget(m.nBudgetHash) != NULL, "Unknown finalized budget; verification alone does not count a vote");
            std::string error; Require(budget.UpdateFinalizedBudget(m, NULL, error), "Finalized-budget vote rejected: " + error); m.Relay();
        }
        return Checked(m, submit);
    }
    if (kind == "swift") {
        CConsensusVote m;
        if (prepare) { m.vinMasternode = Input(request); m.txHash = ParseHashUV(request["target"], "target"); m.nBlockHeight = request["height"].get_int(); }
        else m = Decode<CConsensusVote>(request);
        CMasternode* mn = mnodeman.Find(m.vinMasternode); std::vector<unsigned char> key;
        Require(mn && PQMN::OperatorKey(*mn, key), "No live protected registration");
        if (prepare) { m.vchMasterNodeSignature = Authorization(key); return Prepared(m, PQMN::Digest(m, *mn), FBC_PQ_DOMAIN_MN_SWIFT); }
        Complete(m.vchMasterNodeSignature, request, "signature");
        Require(m.SignatureValid(), "Invalid protected SwiftTX authorization");
        Require(!submit, "This endpoint verifies SwiftTX authorization only; it does not create a transaction-lock quorum");
        return Checked(m, false);
    }
    throw JSONRPCError(RPC_INVALID_PARAMETER, "Unknown protected message kind");
}
