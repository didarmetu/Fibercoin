// Copyright (c) 2026 The Fibercoin developers
// Distributed under the MIT software license; see COPYING.
#include "chainparams.h"
#include "key.h"
#include "masternode.h"
#include "masternode-budget.h"
#include "masternode-payments.h"
#include "pq/masternode_auth.h"
#include "swifttx.h"
#include <boost/test/unit_test.hpp>
#include <openssl/crypto.h>
#include <algorithm>

namespace {
struct MNFixture {
    CBaseChainParams::Network old;
    std::vector<unsigned char> owner, ownerSecret, oper, operSecret;
    CMasternodeBroadcast mn;
    MNFixture() : old(Params().NetworkID()), owner(FBC_PQ_PUBLIC_KEY_SIZE), ownerSecret(FBC_PQ_SECRET_KEY_SIZE),
                  oper(FBC_PQ_PUBLIC_KEY_SIZE), operSecret(FBC_PQ_SECRET_KEY_SIZE)
    {
        SelectParams(CBaseChainParams::REGTEST);
        BOOST_REQUIRE(fbc_pq_keypair(owner.data(), owner.size(), ownerSecret.data(), ownerSecret.size()));
        BOOST_REQUIRE(fbc_pq_keypair(oper.data(), oper.size(), operSecret.data(), operSecret.size()));
        CKey a, b; a.MakeNewKey(true); b.MakeNewKey(true);
        mn = CMasternodeBroadcast(CService("127.0.0.1:26942"), CTxIn(uint256(123), 0), a.GetPubKey(), b.GetPubKey(), PROTOCOL_VERSION);
        mn.sigTime = 1800000000; mn.nLastDsq = 0;
        mn.sig = PQMN::RegistrationProof(owner, oper);
    }
    ~MNFixture()
    {
        OPENSSL_cleanse(ownerSecret.data(), ownerSecret.size()); OPENSSL_cleanse(operSecret.data(), operSecret.size());
        SelectParams(old);
    }
};
}

BOOST_FIXTURE_TEST_SUITE(pq_masternode_tests, MNFixture)

BOOST_AUTO_TEST_CASE(registration_envelope_and_role_binding)
{
    BOOST_REQUIRE_EQUAL(mn.sig.size(), PQMN::REG_SIZE);
    BOOST_CHECK(PQMN::HasRegistrationPrefix(mn.sig));
    BOOST_CHECK(PQMN::RegistrationProof(owner, owner).empty());
    const uint256 digest = PQMN::RegistrationDigest(mn);
    unsigned char signature[FBC_PQ_SIGNATURE_SIZE];
    BOOST_REQUIRE(fbc_pq_sign_domain(ownerSecret.data(), ownerSecret.size(), reinterpret_cast<const unsigned char*>(&digest),
        sizeof(digest), signature, sizeof(signature), FBC_PQ_DOMAIN_MN_REGISTER));
    BOOST_CHECK(fbc_pq_verify_domain(owner.data(), owner.size(), reinterpret_cast<const unsigned char*>(&digest),
        sizeof(digest), signature, sizeof(signature), FBC_PQ_DOMAIN_MN_REGISTER));
    BOOST_CHECK(!fbc_pq_verify_domain(oper.data(), oper.size(), reinterpret_cast<const unsigned char*>(&digest),
        sizeof(digest), signature, sizeof(signature), FBC_PQ_DOMAIN_MN_REGISTER));
    BOOST_CHECK(!fbc_pq_verify_domain(owner.data(), owner.size(), reinterpret_cast<const unsigned char*>(&digest),
        sizeof(digest), signature, sizeof(signature), FBC_PQ_DOMAIN_MN_PING));
    std::copy(signature, signature + sizeof(signature), mn.sig.end() - sizeof(signature));
    std::vector<unsigned char> key;
    mn.unitTest = true;
    BOOST_CHECK(!PQMN::OperatorKey(mn, key)); // unitTest never bypasses missing real collateral
    SelectParams(CBaseChainParams::MAIN);
    BOOST_CHECK(!PQMN::OperatorKey(mn, key));
    SelectParams(CBaseChainParams::REGTEST);
    mn.sig.pop_back();
    BOOST_CHECK(!PQMN::OperatorKey(mn, key));
}

BOOST_AUTO_TEST_CASE(canonical_registration_and_ping_fields)
{
    const uint256 initial = PQMN::RegistrationDigest(mn);
    CMasternodeBroadcast changed(mn);
    changed.addr = CService("127.0.0.1:26943");
    BOOST_CHECK(initial != PQMN::RegistrationDigest(changed));
    changed = mn; changed.vin.prevout.n++;
    BOOST_CHECK(initial != PQMN::RegistrationDigest(changed));
    changed = mn; changed.sigTime++;
    BOOST_CHECK(initial != PQMN::RegistrationDigest(changed));
    changed = mn; changed.sig[8 + FBC_PQ_PUBLIC_KEY_SIZE] ^= 1;
    BOOST_CHECK(initial != PQMN::RegistrationDigest(changed));
    CMasternodePing ping;
    ping.vin = mn.vin; ping.blockHash = uint256(12); ping.sigTime = mn.sigTime;
    const uint256 p = PQMN::Digest(ping, mn);
    ping.blockHash = uint256(13); BOOST_CHECK(p != PQMN::Digest(ping, mn));
    ping.blockHash = uint256(12); ping.sigTime++; BOOST_CHECK(p != PQMN::Digest(ping, mn));
    ping.sigTime--; changed = mn; changed.sigTime++;
    BOOST_CHECK(p != PQMN::Digest(ping, changed)); // new epoch, including A -> B -> A
}

BOOST_AUTO_TEST_CASE(payment_budget_final_and_swift_fields)
{
    CMasternodePaymentWinner pay;
    pay.vinMasternode = mn.vin; pay.nBlockHeight = 150; pay.payee = CScript() << OP_TRUE;
    const uint256 p = PQMN::Digest(pay, mn);
    pay.nBlockHeight++; BOOST_CHECK(p != PQMN::Digest(pay, mn));
    pay.nBlockHeight--; pay.payee = CScript() << OP_FALSE; BOOST_CHECK(p != PQMN::Digest(pay, mn));
    CBudgetVote budget;
    budget.vin = mn.vin; budget.nProposalHash = uint256(7); budget.nVote = VOTE_YES; budget.nTime = mn.sigTime;
    const uint256 b = PQMN::Digest(budget, mn);
    budget.nVote = VOTE_NO; BOOST_CHECK(b != PQMN::Digest(budget, mn));
    CFinalizedBudgetVote final;
    final.vin = mn.vin; final.nBudgetHash = uint256(8); final.nTime = mn.sigTime;
    const uint256 f = PQMN::Digest(final, mn);
    final.nBudgetHash = uint256(9); BOOST_CHECK(f != PQMN::Digest(final, mn));
    CConsensusVote swift;
    swift.vinMasternode = mn.vin; swift.txHash = uint256(10); swift.nBlockHeight = 150;
    const uint256 s = PQMN::Digest(swift, mn);
    swift.nBlockHeight++; BOOST_CHECK(s != PQMN::Digest(swift, mn));
    swift.nBlockHeight--; swift.vinMasternode.prevout.n++;
    BOOST_CHECK(s != PQMN::Digest(swift, mn));
}

BOOST_AUTO_TEST_CASE(swift_distinct_voters_and_invalid_signatures)
{
    CTransactionLock lock;
    lock.txHash = uint256(7); lock.nBlockHeight = 150;
    lock.nExpiration = GetTime() + 3600; lock.nTimeout = GetTime() + 300;
    CConsensusVote vote;
    vote.txHash = lock.txHash; vote.nBlockHeight = 150; vote.vinMasternode = mn.vin;
    lock.AddSignature(vote); lock.AddSignature(vote);
    BOOST_CHECK_EQUAL(lock.vecConsensusVotes.size(), 1U);
    vote.nBlockHeight++; lock.AddSignature(vote);
    BOOST_CHECK_EQUAL(lock.vecConsensusVotes.size(), 1U);
    vote.vinMasternode.prevout.n++; lock.AddSignature(vote);
    BOOST_CHECK_EQUAL(lock.vecConsensusVotes.size(), 2U);
    BOOST_CHECK_EQUAL(lock.CountSignatures(), 0); // unknown voters cannot form a quorum
    SelectParams(CBaseChainParams::MAIN);
    lock.AddSignature(vote);
    BOOST_CHECK_EQUAL(lock.vecConsensusVotes.size(), 3U); // legacy behavior is unchanged
}

BOOST_AUTO_TEST_CASE(governance_does_not_trust_cached_valid_flags)
{
    CBudgetVote vote;
    vote.vin = mn.vin; vote.nProposalHash = uint256(8); vote.nVote = VOTE_YES;
    vote.nTime = GetTime(); vote.fValid = true;
    CBudgetProposal proposal;
    std::string error;
    BOOST_CHECK(!proposal.AddOrUpdateVote(vote, error));
    BOOST_CHECK(proposal.mapVotes.empty());
    proposal.mapVotes[vote.vin.prevout.GetHash()] = vote;
    BOOST_CHECK_EQUAL(proposal.GetYeas(), 0);
    BOOST_CHECK_EQUAL(proposal.GetRatio(), 0.0);
    CFinalizedBudgetVote finalVote;
    finalVote.vin = mn.vin; finalVote.nBudgetHash = uint256(9);
    finalVote.nTime = GetTime(); finalVote.fValid = true;
    CFinalizedBudget final;
    BOOST_CHECK(!final.AddOrUpdateVote(finalVote, error));
    final.mapVotes[finalVote.vin.prevout.GetHash()] = finalVote;
    BOOST_CHECK_EQUAL(final.GetVoteCount(), 0);
    SelectParams(CBaseChainParams::MAIN);
    BOOST_CHECK_EQUAL(final.GetVoteCount(), 1); // legacy counting is unchanged
}

BOOST_AUTO_TEST_SUITE_END()
