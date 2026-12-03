// Copyright (c) 2026 The Fibercoin developers
// Distributed under the MIT software license; see COPYING.
#include "pq/pq.h"
#include "chainparams.h"
#include "primitives/block.h"
#include "pow.h"
#include "primitives/transaction.h"
#include "script/interpreter.h"
#include "script/script.h"
#include "utilstrencodings.h"

#include <boost/test/unit_test.hpp>
#include <openssl/crypto.h>
#include <algorithm>
#include <vector>

namespace {
struct PQFixture {
    std::vector<unsigned char> pk, sk;
    CScript output;
    PQFixture() : pk(FBC_PQ_PUBLIC_KEY_SIZE), sk(FBC_PQ_SECRET_KEY_SIZE)
    {
        BOOST_REQUIRE(fbc_pq_keypair(pk.data(), pk.size(), sk.data(), sk.size()));
        unsigned char script[FBC_PQ_SCRIPT_SIZE];
        BOOST_REQUIRE(fbc_pq_make_script(pk.data(), pk.size(), script, sizeof(script)));
        output = CScript(script, script + sizeof(script));
    }
    ~PQFixture() { OPENSSL_cleanse(sk.data(), sk.size()); }
    CMutableTransaction Transaction() const
    {
        CMutableTransaction tx;
        tx.vin.push_back(CTxIn(uint256(1), 0));
        tx.vout.push_back(CTxOut(100000000, CScript() << OP_TRUE));
        return tx;
    }
    void Sign(CMutableTransaction& tx, unsigned int index = 0, unsigned int domain = FBC_PQ_DOMAIN_SPEND) const
    {
        CTransaction immutable(tx);
        uint256 digest = SignatureHash(output, immutable, index, SIGHASH_ALL);
        std::vector<unsigned char> auth(FBC_PQ_AUTH_SIZE);
        auth[0] = 1;
        std::copy(pk.begin(), pk.end(), auth.begin() + 1);
        BOOST_REQUIRE(fbc_pq_sign_domain(sk.data(), sk.size(), reinterpret_cast<const unsigned char*>(&digest),
            sizeof(digest), auth.data() + 1 + pk.size(), FBC_PQ_SIGNATURE_SIZE, domain));
        tx.vin[index].scriptSig = CScript(auth.begin(), auth.end());
    }
    bool Verify(const CMutableTransaction& tx, unsigned int flags = SCRIPT_VERIFY_EXPERIMENTAL_PQ) const
    {
        return VerifyScript(tx.vin[0].scriptSig, output, flags, MutableTransactionSignatureChecker(&tx, 0));
    }
};
}

BOOST_FIXTURE_TEST_SUITE(pq_tests, PQFixture)

BOOST_AUTO_TEST_CASE(native_verify_and_network_flag)
{
    CMutableTransaction tx = Transaction();
    Sign(tx);
    BOOST_CHECK(Verify(tx));
    BOOST_CHECK(!Verify(tx, SCRIPT_VERIFY_NONE));
    BOOST_CHECK(!Verify(tx, SCRIPT_VERIFY_P2SH));
    BOOST_CHECK(Verify(tx, SCRIPT_VERIFY_EXPERIMENTAL_PQ | SCRIPT_VERIFY_SIGPUSHONLY | SCRIPT_VERIFY_MINIMALDATA));
    BOOST_CHECK(!output.IsUnspendable());
    std::vector<std::vector<unsigned char> > stack;
    BOOST_CHECK(!EvalScript(stack, output, SCRIPT_VERIFY_NONE, BaseSignatureChecker()));
}

BOOST_AUTO_TEST_CASE(mutation_and_wrong_key_rejected)
{
    CMutableTransaction tx = Transaction();
    Sign(tx);
    tx.vout[0].nValue--;
    BOOST_CHECK(!Verify(tx));
    tx.vout[0].nValue++;
    tx.vin[0].scriptSig.back() ^= 1;
    BOOST_CHECK(!Verify(tx));
    Sign(tx);
    tx.vin[0].scriptSig[1] ^= 1;
    BOOST_CHECK(!Verify(tx));
    Sign(tx);
    tx.nLockTime++;
    BOOST_CHECK(!Verify(tx));
}

BOOST_AUTO_TEST_CASE(malformed_authorization_rejected)
{
    CMutableTransaction tx = Transaction();
    Sign(tx);
    tx.vin[0].scriptSig.push_back(0);
    BOOST_CHECK(!Verify(tx));
    Sign(tx);
    tx.vin[0].scriptSig.pop_back();
    BOOST_CHECK(!Verify(tx));
    Sign(tx);
    tx.vin[0].scriptSig[0] = 2;
    BOOST_CHECK(!Verify(tx));
    tx.vin[0].scriptSig.clear();
    BOOST_CHECK(!Verify(tx));
}

BOOST_AUTO_TEST_CASE(staking_and_invalid_input_index_rejected)
{
    CMutableTransaction tx = Transaction();
    // IsCoinStake() recognizes an empty first output and at least two outputs.
    tx.vout[0].SetEmpty();
    tx.vout.push_back(CTxOut(100000000, output));
    Sign(tx);
    BOOST_REQUIRE(CTransaction(tx).IsCoinStake());
    BOOST_CHECK(!Verify(tx));
    CTransaction ordinary(Transaction());
    BOOST_CHECK(!TransactionSignatureChecker(&ordinary, 99).CheckPQ(CScript(), output));
}

BOOST_AUTO_TEST_CASE(python_wallet_sighash_agrees_with_core)
{
    std::vector<unsigned char> bytes = ParseHex("006908464243505130303120000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f");
    CScript script(bytes.begin(), bytes.end());
    BOOST_REQUIRE_EQUAL(script.size(), FBC_PQ_SCRIPT_SIZE);
    CTransaction tx(Transaction());
    BOOST_CHECK_EQUAL(SignatureHash(script, tx, 0, SIGHASH_ALL).GetHex(),
        "a0eb1bf142251a33c2f1e961a51cc62025e61583a80ae2377452860b4e6edde1");
}

BOOST_AUTO_TEST_CASE(protected_stake_domain_and_owner_binding)
{
    CMutableTransaction tx = Transaction();
    tx.vout[0].SetEmpty();
    tx.vout.push_back(CTxOut(100000000, output));
    Sign(tx, 0, FBC_PQ_DOMAIN_STAKE);
    BOOST_CHECK(Verify(tx));
    BOOST_CHECK(!Verify(tx, SCRIPT_VERIFY_NONE));
    Sign(tx, 0, FBC_PQ_DOMAIN_SPEND);
    BOOST_CHECK(!Verify(tx));
    Sign(tx, 0, FBC_PQ_DOMAIN_BLOCK);
    BOOST_CHECK(!Verify(tx));
    Sign(tx, 0, FBC_PQ_DOMAIN_STAKE);
    tx.vout[1].nValue--;
    BOOST_CHECK(!Verify(tx));
    tx.vout[1].scriptPubKey = CScript() << OP_TRUE;
    Sign(tx, 0, FBC_PQ_DOMAIN_STAKE);
    BOOST_CHECK(!Verify(tx));
    tx.vout[1].scriptPubKey = output;
    tx.vin.push_back(CTxIn(uint256(2), 0));
    Sign(tx, 0, FBC_PQ_DOMAIN_STAKE);
    BOOST_CHECK(!Verify(tx));
}

BOOST_AUTO_TEST_CASE(protected_block_signature_and_network_gate)
{
    struct NetworkGuard {
        CBaseChainParams::Network old;
        NetworkGuard() : old(Params().NetworkID()) { SelectParams(CBaseChainParams::REGTEST); }
        ~NetworkGuard() { SelectParams(old); }
    } guard;
    CMutableTransaction tx = Transaction();
    tx.vout[0].SetEmpty();
    tx.vout.push_back(CTxOut(100000000, output));
    Sign(tx, 0, FBC_PQ_DOMAIN_STAKE);
    CMutableTransaction cb;
    cb.vin.push_back(CTxIn());
    cb.vout.push_back(CTxOut(0, CScript()));
    CBlock block;
    block.nVersion = 4;
    block.nTime = 1800000000;
    block.nBits = 0x207fffff;
    block.vtx.push_back(CTransaction(cb));
    block.vtx.push_back(CTransaction(tx));
    block.hashMerkleRoot = block.BuildMerkleTree();
    const uint256 digest = block.GetHash();
    block.vchBlockSig.resize(FBC_PQ_AUTH_SIZE);
    block.vchBlockSig[0] = 1;
    std::copy(pk.begin(), pk.end(), block.vchBlockSig.begin() + 1);
    BOOST_REQUIRE(fbc_pq_sign_domain(sk.data(), sk.size(), reinterpret_cast<const unsigned char*>(&digest),
        sizeof(digest), block.vchBlockSig.data() + 1 + pk.size(), FBC_PQ_SIGNATURE_SIZE, FBC_PQ_DOMAIN_BLOCK));
    BOOST_CHECK(block.CheckBlockSignature());
    block.nNonce++;
    BOOST_CHECK(!block.CheckBlockSignature());
    block.nNonce--;
    block.vchBlockSig.back() ^= 1;
    BOOST_CHECK(!block.CheckBlockSignature());
    block.vchBlockSig.back() ^= 1;
    SelectParams(CBaseChainParams::MAIN);
    BOOST_CHECK(!block.CheckBlockSignature());
    SelectParams(CBaseChainParams::TESTNET);
    BOOST_CHECK(!block.CheckBlockSignature());
    SelectParams(CBaseChainParams::REGTEST);
    BOOST_CHECK(block.CheckBlockSignature());
    block.vchBlockSig.push_back(0);
    BOOST_CHECK(!block.CheckBlockSignature());
    BOOST_CHECK_EQUAL(GetNextWorkRequired(NULL, &block), Params().ProofOfWorkLimit().GetCompact());
}

BOOST_AUTO_TEST_SUITE_END()
