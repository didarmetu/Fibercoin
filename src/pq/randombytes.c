// Copyright (c) 2026 The Fibercoin developers
// Distributed under the MIT software license; see COPYING.
#include "pqclean/common/randombytes.h"
#include <limits.h>
#include <stdlib.h>
#include <openssl/rand.h>

// PQClean's signing code does not check randombytes()'s return value. Abort on
// entropy failure even in release builds; never proceed with uninitialized data.
int PQCLEAN_randombytes(uint8_t* output, size_t n)
{
    while (n) {
        int count = n > INT_MAX ? INT_MAX : (int)n;
        if (RAND_bytes(output, count) != 1)
            abort();
        output += count;
        n -= count;
    }
    return 0;
}
