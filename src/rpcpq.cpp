// Copyright (c) 2026 The Fibercoin developers
// Distributed under the MIT software license; see COPYING.
// Experimental private-regtest endpoints. No private keys are accepted.
#include "chainparams.h"
#include "coins.h"
#include "core_io.h"
#include "kernel.h"
#include "main.h"
#include "masternode-payments.h"
#include "pow.h"
#include "pq/pq.h"
#include "rpcserver.h"
#include "script/interpreter.h"
#include "streams.h"
#include "timedata.h"
#include "utilstrencodings.h"

#include <algorithm>
#include <univalue.h>

namespace {
void RequirePQRegtest()
{
    if (Params().NetworkID() != CBaseChainParams::REGTEST)
        throw JSONRPCError(RPC_METHOD_NOT_FOUND, "Experimental PQ staking is restricted to private regtest");
}
std::string EncodeBlock(const CBlock& block)
{
    CDataStream stream(SER_NETWORK, PROTOCOL_VERSION);
    stream << block;
    return HexStr(stream.begin(), stream.end());
}
}

UniValue getpqstakeblock(const UniValue& params, bool fHelp)
{
    if (fHelp || params.size() != 1)
        throw std::runtime_error("getpqstakeblock \"{\\\"txid\\\":...,\\\"vout\\\":0,\\\"public_key\\\":...}\"\nPrivate regtest only; returns an unsigned candidate, never accepts a private key.");
    RequirePQRegtest();
    if (!params[0].isStr() || params[0].get_str().size() > 16384)
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Expected a bounded JSON request string");
    UniValue request;
    if (!request.read(params[0].get_str()) || !request.isObject() ||
        !request["vout"].isNum() || !request["public_key"].isStr())
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Expected txid, integer vout and public_key");
    const uint256 txid = ParseHashUV(request["txid"], "txid");
    const int index = request["vout"].get_int();
    if (index < 0 || !IsHex(request["public_key"].get_str()))
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Invalid output index or public key");
    const std::vector<unsigned char> pk = ParseHex(request["public_key"].get_str());
    unsigned char scriptBytes[FBC_PQ_SCRIPT_SIZE];
    if (!fbc_pq_make_script(pk.data(), pk.size(), scriptBytes, sizeof(scriptBytes)))
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Invalid ML-DSA public key size");
    const CScript owner(scriptBytes, scriptBytes + sizeof(scriptBytes));
    LOCK(cs_main);
    CBlockIndex* tip = chainActive.Tip();
    if (!tip || tip->nHeight < Params().LAST_POW_BLOCK())
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Mine through the regtest PoW phase first");
    const CCoins* coins = pcoinsTip->AccessCoins(txid);
    if (!coins || !coins->IsAvailable(index) || coins->vout[index].scriptPubKey != owner)
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Confirmed unspent output does not match this PQ key");
    if ((coins->IsCoinBase() || coins->IsCoinStake()) && tip->nHeight + 1 - coins->nHeight < Params().COINBASE_MATURITY())
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Stake output is immature");
    CTransaction previous;
    uint256 sourceHash;
    if (!GetTransaction(txid, previous, sourceHash, true) || index >= (int)previous.vout.size())
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Stake transaction unavailable; use txindex=1");
    BlockMap::const_iterator from = mapBlockIndex.find(sourceHash);
    if (from == mapBlockIndex.end() || chainActive[from->second->nHeight] != from->second)
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Stake source is not on the active chain");
    CBlock source;
    if (!ReadBlockFromDisk(source, from->second->GetBlockPos()))
        throw JSONRPCError(RPC_INTERNAL_ERROR, "Cannot read stake source block");
    CBlock block;
    block.nVersion = 4;
    block.hashPrevBlock = tip->GetBlockHash();
    block.nTime = std::max<int64_t>(GetAdjustedTime(), tip->GetMedianTimePast() + 1);
    block.nBits = GetNextWorkRequired(tip, &block);
    const COutPoint outpoint(txid, index);
    const unsigned int initialTime = block.nTime;
    bool found = false;
    for (unsigned int offset = 0; offset < 128; ++offset) {
        unsigned int candidate = initialTime + offset;
        uint256 proof;
        if (CheckStakeKernelHash(block.nBits, source, previous, outpoint, candidate, 0, true, proof, false)) {
            block.nTime = candidate;
            found = true;
            break;
        }
    }
    if (!found)
        throw JSONRPCError(RPC_INVALID_PARAMETER, "No eligible kernel in the next 128 seconds; check stake-modifier age");
    CMutableTransaction coinbase;
    coinbase.vin.push_back(CTxIn());
    coinbase.vin[0].prevout.SetNull();
    coinbase.vin[0].scriptSig = CScript() << (tip->nHeight + 1) << OP_0;
    coinbase.vout.push_back(CTxOut(0, CScript()));
    CMutableTransaction stake;
    stake.vin.push_back(CTxIn(outpoint));
    stake.vout.push_back(CTxOut(0, CScript()));
    const CAmount reward = GetBlockValue(tip->nHeight);
    const CAmount principal = coins->vout[index].nValue;
    if (!MoneyRange(principal) || reward < 0 || principal > Params().MaxMoneyOut() - reward)
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Stake amount out of range");
    stake.vout.push_back(CTxOut(principal + reward, owner));
    FillBlockPayee(stake, 0, true);
    if (stake.vout.size() < 2 || stake.vout[1].scriptPubKey != owner)
        throw JSONRPCError(RPC_INTERNAL_ERROR, "Unexpected stake payee layout");
    block.vtx.push_back(CTransaction(coinbase));
    block.vtx.push_back(CTransaction(stake));
    block.hashMerkleRoot = block.BuildMerkleTree();
    CDataStream header(SER_NETWORK, PROTOCOL_VERSION);
    header << block.GetBlockHeader();
    UniValue result(UniValue::VOBJ);
    result.push_back(Pair("header", HexStr(header.begin(), header.end())));
    result.push_back(Pair("coinbase", EncodeHexTx(block.vtx[0])));
    result.push_back(Pair("coinstake", EncodeHexTx(block.vtx[1])));
    result.push_back(Pair("height", tip->nHeight + 1));
    result.push_back(Pair("block", EncodeBlock(block)));
    return result;
}

UniValue getpqblockdigest(const UniValue& params, bool fHelp)
{
    if (fHelp || params.size() != 1)
        throw std::runtime_error("getpqblockdigest \"unsigned_block_hex\"\nPrivate regtest only; checks signed coinstake and returns the block-signing digest.");
    RequirePQRegtest();
    if (!params[0].isStr() || params[0].get_str().size() > 200000 || !IsHex(params[0].get_str()))
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Expected bounded block hex");
    CBlock block;
    if (!DecodeHexBlk(block, params[0].get_str()) || !block.IsProofOfStake() || block.vtx.size() != 2 ||
        !block.vchBlockSig.empty() || ::GetSerializeSize(block, SER_NETWORK, PROTOCOL_VERSION) != params[0].get_str().size() / 2)
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Expected a canonical two-transaction unsigned stake block");
    LOCK(cs_main);
    CBlockIndex* tip = chainActive.Tip();
    if (!tip || block.hashPrevBlock != tip->GetBlockHash() || tip->nHeight < Params().LAST_POW_BLOCK() ||
        block.nBits != GetNextWorkRequired(tip, &block) || block.hashMerkleRoot != block.BuildMerkleTree() ||
        block.nTime <= tip->GetMedianTimePast() || block.nTime > GetAdjustedTime() + 180)
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Stale or invalid stake header");
    const CTransaction& stake = block.vtx[1];
    const CScript& owner = stake.vout[1].scriptPubKey;
    if (stake.vin.size() != 1 || !fbc_pq_is_script(owner.data(), owner.size()))
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Expected a protected single-input stake");
    const CCoins* coins = pcoinsTip->AccessCoins(stake.vin[0].prevout.hash);
    if (!coins || !coins->IsAvailable(stake.vin[0].prevout.n) ||
        coins->vout[stake.vin[0].prevout.n].scriptPubKey != owner)
        throw JSONRPCError(RPC_INVALID_PARAMETER, "Stake input missing, spent or owned by another key");
    CValidationState state;
    uint256 proof;
    if (!CheckInputs(stake, state, *pcoinsTip, true, SCRIPT_VERIFY_EXPERIMENTAL_PQ, false) || !CheckProofOfStake(block, proof))
        throw JSONRPCError(RPC_VERIFY_REJECTED, "Invalid protected coinstake signature or kernel");
    const uint256 digest = block.GetHash();
    UniValue result(UniValue::VOBJ);
    result.push_back(Pair("digest", HexStr(reinterpret_cast<const unsigned char*>(&digest),
                                           reinterpret_cast<const unsigned char*>(&digest) + sizeof(digest))));
    result.push_back(Pair("hash", digest.GetHex()));
    return result;
}
