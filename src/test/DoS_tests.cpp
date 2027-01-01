// Copyright (c) 2011-2014 The Bitcoin Core developers
// Distributed under the MIT/X11 software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

//
// Unit tests for denial-of-service detection/prevention code
//



#include "keystore.h"
#include "main.h"
#include "net.h"
#include "pow.h"
#include "script/sign.h"
#include "serialize.h"
#include "util.h"

#include <stdint.h>

#include <boost/assign/list_of.hpp> // for 'map_list_of()'
#include <boost/date_time/posix_time/posix_time_types.hpp>
#include <boost/foreach.hpp>
#include <boost/test/unit_test.hpp>

// Tests this internal-to-main.cpp method:
extern bool AddOrphanTx(const CTransaction& tx, NodeId peer);
extern void EraseOrphansFor(NodeId peer);
extern unsigned int LimitOrphanTxSize(unsigned int nMaxOrphans);
struct COrphanTx {
    CTransaction tx;
    NodeId fromPeer;
};
extern std::map<uint256, COrphanTx> mapOrphanTransactions;
extern std::map<uint256, std::set<uint256> > mapOrphanTransactionsByPrev;

CService ip(uint32_t i)
{
    struct in_addr s;
    s.s_addr = i;
    return CService(CNetAddr(s), Params().GetDefaultPort());
}

BOOST_AUTO_TEST_SUITE(DoS_tests)

BOOST_AUTO_TEST_CASE(DoS_misbehavior_accounting)
{
    CNode::ClearBanned();

    CAddress addr(ip(0xa0b0c003));
    CNode node(INVALID_SOCKET, addr, "", true);
    node.nVersion = 1;

    CNodeStateStats stats;

    BOOST_REQUIRE(GetNodeStateStats(node.GetId(), stats));
    BOOST_CHECK_EQUAL(stats.nMisbehavior, 0);

    Misbehaving(node.GetId(), 50);

    BOOST_REQUIRE(GetNodeStateStats(node.GetId(), stats));
    BOOST_CHECK_EQUAL(stats.nMisbehavior, 50);

    Misbehaving(node.GetId(), 50);

    BOOST_REQUIRE(GetNodeStateStats(node.GetId(), stats));
    BOOST_CHECK_EQUAL(stats.nMisbehavior, 100);

    Misbehaving(node.GetId(), 0);

    BOOST_REQUIRE(GetNodeStateStats(node.GetId(), stats));
    BOOST_CHECK_EQUAL(stats.nMisbehavior, 100);

    CNode::ClearBanned();
}

// Fibercoin records peer misbehavior without automatically
// banning peers. Explicit bans remain independently enforced.

BOOST_AUTO_TEST_CASE(DoS_banning)
{
    CNode::ClearBanned();

    CAddress addr1(ip(0xa0b0c001));
    CAddress addr2(ip(0xa0b0c002));

    CNode dummyNode1(INVALID_SOCKET, addr1, "", true);
    CNode dummyNode2(INVALID_SOCKET, addr2, "", true);

    dummyNode1.nVersion = 1;
    dummyNode2.nVersion = 1;

    Misbehaving(dummyNode1.GetId(), 100);
    SendMessages(&dummyNode1, false);

    CNodeStateStats stats;

    BOOST_REQUIRE(GetNodeStateStats(dummyNode1.GetId(), stats));
    BOOST_CHECK_EQUAL(stats.nMisbehavior, 100);
    BOOST_CHECK(!CNode::IsBanned(addr1));

    Misbehaving(dummyNode2.GetId(), 50);
    SendMessages(&dummyNode2, false);

    BOOST_REQUIRE(GetNodeStateStats(dummyNode2.GetId(), stats));
    BOOST_CHECK_EQUAL(stats.nMisbehavior, 50);
    BOOST_CHECK(!CNode::IsBanned(addr2));

    Misbehaving(dummyNode2.GetId(), 50);
    SendMessages(&dummyNode2, false);

    BOOST_REQUIRE(GetNodeStateStats(dummyNode2.GetId(), stats));
    BOOST_CHECK_EQUAL(stats.nMisbehavior, 100);
    BOOST_CHECK(!CNode::IsBanned(addr2));

    // Explicit bans must still work independently.
    CNode::Ban(addr1, BanReasonManuallyAdded, 3600, false);

    BOOST_CHECK(CNode::IsBanned(addr1));
    BOOST_CHECK(!CNode::IsBanned(addr2));

    CNode::Ban(addr2, BanReasonManuallyAdded, 3600, false);

    BOOST_CHECK(CNode::IsBanned(addr1));
    BOOST_CHECK(CNode::IsBanned(addr2));

    BOOST_CHECK(CNode::Unban(addr1));
    BOOST_CHECK(!CNode::IsBanned(addr1));
    BOOST_CHECK(CNode::IsBanned(addr2));

    CNode::ClearBanned();

    BOOST_CHECK(!CNode::IsBanned(addr2));
}

BOOST_AUTO_TEST_CASE(DoS_banscore)
{
    CNode::ClearBanned();

    const bool hadBanScore = mapArgs.count("-banscore") != 0;
    const std::string previous = GetArg("-banscore", "100");

    mapArgs["-banscore"] = "111";

    CAddress addr1(ip(0xa0b0c001));
    CNode dummyNode1(INVALID_SOCKET, addr1, "", true);
    dummyNode1.nVersion = 1;

    CNodeStateStats stats;

    const int increments[] = {100, 10, 1};
    int expected = 0;

    for (unsigned int i = 0; i < 3; ++i) {
        expected += increments[i];

        Misbehaving(dummyNode1.GetId(), increments[i]);
        SendMessages(&dummyNode1, false);

        const bool found = GetNodeStateStats(
            dummyNode1.GetId(), stats);
        BOOST_CHECK(found);
        if (found) {
            BOOST_CHECK_EQUAL(stats.nMisbehavior, expected);
        }

        BOOST_CHECK(!CNode::IsBanned(addr1));
    }

    if (hadBanScore)
        mapArgs["-banscore"] = previous;
    else
        mapArgs.erase("-banscore");

    CNode::ClearBanned();
}

BOOST_AUTO_TEST_CASE(DoS_bantime)
{
    CNode::ClearBanned();

    const int64_t startTime = GetTime();
    const int64_t duration = 24 * 60 * 60;

    SetMockTime(startTime);

    CAddress addr(ip(0xa0b0c001));

    CNode::Ban(
        addr, BanReasonManuallyAdded, duration, false);

    BOOST_CHECK(CNode::IsBanned(addr));

    SetMockTime(startTime + 60 * 60);
    BOOST_CHECK(CNode::IsBanned(addr));

    SetMockTime(startTime + duration - 1);
    BOOST_CHECK(CNode::IsBanned(addr));

    SetMockTime(startTime + duration);
    BOOST_CHECK(!CNode::IsBanned(addr));

    SetMockTime(startTime + duration + 1);
    BOOST_CHECK(!CNode::IsBanned(addr));

    SetMockTime(0);
    CNode::ClearBanned();
}

CTransaction RandomOrphan()
{
    std::map<uint256, COrphanTx>::iterator it;
    it = mapOrphanTransactions.lower_bound(GetRandHash());
    if (it == mapOrphanTransactions.end())
        it = mapOrphanTransactions.begin();
    return it->second.tx;
}

BOOST_AUTO_TEST_CASE(DoS_mapOrphans)
{
    CKey key;
    key.MakeNewKey(true);
    CBasicKeyStore keystore;
    keystore.AddKey(key);

    // 50 orphan transactions:
    for (int i = 0; i < 50; i++)
    {
        CMutableTransaction tx;
        tx.vin.resize(1);
        tx.vin[0].prevout.n = 0;
        tx.vin[0].prevout.hash = GetRandHash();
        tx.vin[0].scriptSig << OP_1;
        tx.vout.resize(1);
        tx.vout[0].nValue = 1*CENT;
        tx.vout[0].scriptPubKey = GetScriptForDestination(key.GetPubKey().GetID());

        AddOrphanTx(tx, i);
    }

    // ... and 50 that depend on other orphans:
    for (int i = 0; i < 50; i++)
    {
        CTransaction txPrev = RandomOrphan();

        CMutableTransaction tx;
        tx.vin.resize(1);
        tx.vin[0].prevout.n = 0;
        tx.vin[0].prevout.hash = txPrev.GetHash();
        tx.vout.resize(1);
        tx.vout[0].nValue = 1*CENT;
        tx.vout[0].scriptPubKey = GetScriptForDestination(key.GetPubKey().GetID());
        SignSignature(keystore, txPrev, tx, 0);

        AddOrphanTx(tx, i);
    }

    // This really-big orphan should be ignored:
    for (int i = 0; i < 10; i++)
    {
        CTransaction txPrev = RandomOrphan();

        CMutableTransaction tx;
        tx.vout.resize(1);
        tx.vout[0].nValue = 1*CENT;
        tx.vout[0].scriptPubKey = GetScriptForDestination(key.GetPubKey().GetID());
        tx.vin.resize(500);
        for (unsigned int j = 0; j < tx.vin.size(); j++)
        {
            tx.vin[j].prevout.n = j;
            tx.vin[j].prevout.hash = txPrev.GetHash();
        }
        SignSignature(keystore, txPrev, tx, 0);
        // Re-use same signature for other inputs
        // (they don't have to be valid for this test)
        for (unsigned int j = 1; j < tx.vin.size(); j++)
            tx.vin[j].scriptSig = tx.vin[0].scriptSig;

        BOOST_CHECK(!AddOrphanTx(tx, i));
    }

    // Test EraseOrphansFor:
    for (NodeId i = 0; i < 3; i++)
    {
        size_t sizeBefore = mapOrphanTransactions.size();
        EraseOrphansFor(i);
        BOOST_CHECK(mapOrphanTransactions.size() < sizeBefore);
    }

    // Test LimitOrphanTxSize() function:
    LimitOrphanTxSize(40);
    BOOST_CHECK(mapOrphanTransactions.size() <= 40);
    LimitOrphanTxSize(10);
    BOOST_CHECK(mapOrphanTransactions.size() <= 10);
    LimitOrphanTxSize(0);
    BOOST_CHECK(mapOrphanTransactions.empty());
    BOOST_CHECK(mapOrphanTransactionsByPrev.empty());
}

BOOST_AUTO_TEST_SUITE_END()
