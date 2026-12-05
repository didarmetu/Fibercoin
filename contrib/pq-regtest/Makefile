# Standalone crypto/wallet tests need only a C/C++ compiler, make, Python 3,
# OpenSSL development files and Python cryptography for encrypted wallet tests.
# No Boost or Berkeley DB is needed here.
ROOT := ../..
BUILD := build
CC ?= cc
CXX ?= c++
CPPFLAGS += -I$(ROOT)/src -I$(ROOT)/src/pq/pqclean/common
CFLAGS ?= -O2 -g
CXXFLAGS ?= -O2 -g
CFLAGS += -std=c99 -fPIC -Wall -Wextra
CXXFLAGS += -std=c++11 -fPIC -Wall -Wextra
LDLIBS += -lcrypto
PQ_C := $(wildcard $(ROOT)/src/pq/pqclean/ml-dsa-44/*.c) \
        $(ROOT)/src/pq/pqclean/common/fips202.c $(ROOT)/src/pq/randombytes.c
PQ_CPP := $(ROOT)/src/pq/pq.cpp $(ROOT)/src/crypto/sha256.cpp
OBJECTS := $(patsubst $(ROOT)/src/%.c,$(BUILD)/%.o,$(PQ_C)) \
           $(patsubst $(ROOT)/src/%.cpp,$(BUILD)/%.o,$(PQ_CPP))

.PHONY: all check check-interop clean
all: $(BUILD)/libfbc_pq.so

$(BUILD)/libfbc_pq.so: $(OBJECTS)
	$(CXX) $(LDFLAGS) -shared -o $@ $^ $(LDLIBS)

$(BUILD)/%.o: $(ROOT)/src/%.c
	@mkdir -p $(@D)
	$(CC) $(CPPFLAGS) $(CFLAGS) -MMD -MP -c $< -o $@

$(BUILD)/%.o: $(ROOT)/src/%.cpp
	@mkdir -p $(@D)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -MMD -MP -c $< -o $@

check: all
	FBC_PQ_LIBRARY=$(abspath $(BUILD)/libfbc_pq.so) python3 -m unittest -v test_pq test_keystore test_watch test_send

# Requires Python cryptography with ML-DSA support (46+); mandatory in PQ CI.
check-interop: all
	FBC_PQ_LIBRARY=$(abspath $(BUILD)/libfbc_pq.so) FBC_PQ_REQUIRE_INTEROP=1 python3 -m unittest -v test_pq test_keystore test_watch test_send

clean:
	rm -rf $(BUILD) __pycache__

-include $(OBJECTS:.o=.d)
