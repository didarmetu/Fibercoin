// Copyright (c) 2014 The Bitcoin Core developers
// Copyright (c) 2014-2015 The Dash developers
// Copyright (c) 2015-2017 The PIVX developers
// Distributed under the MIT/X11 software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#include "primitives/transaction.h"
#include "main.h"
#include "chainparams.h"

#include <boost/test/unit_test.hpp>

BOOST_AUTO_TEST_SUITE(main_tests)

BOOST_AUTO_TEST_CASE(subsidy_limit_test)
{
    LOCK(cs_main);

    BOOST_REQUIRE(chainActive.Tip() != NULL);

    const CAmount supply =
        chainActive.Tip()->nMoneySupply;

    const CAmount maximum = Params().MaxMoneyOut();
    const CAmount scheduled = 2100000 * COIN;

    CAmount expected = scheduled;

    if (supply >= maximum)
        expected = 0;
    else if (scheduled > maximum - supply)
        expected = maximum - supply;

    const CAmount subsidy = GetBlockValue(0);

    BOOST_CHECK_EQUAL(subsidy, expected);
    BOOST_CHECK(subsidy >= 0);
    BOOST_CHECK(subsidy <= scheduled);
}

BOOST_AUTO_TEST_SUITE_END()
