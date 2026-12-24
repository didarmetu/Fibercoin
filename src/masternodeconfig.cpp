// Copyright (c) 2014-2015 The Dash developers
// Copyright (c) 2015-2017 The PIVX developers
// Distributed under the MIT/X11 software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

// clang-format off
#include "net.h"
#include "masternodeconfig.h"
#include "util.h"
#include "ui_interface.h"
#include <base58.h>
#include "main.h"
#include "init.h"
#include "wallet.h"
#include "utilstrencodings.h"

#include <limits>
#include <set>
#include <sstream>
#include <cstdio>

#ifndef WIN32
#include <fcntl.h>
#include <unistd.h>
#include <sys/stat.h>
#else
#include <fcntl.h>
#include <io.h>
#include <sys/stat.h>
#include <windows.h>
#include <sddl.h>
#endif

// clang-format on


namespace {

FILE* CreatePrivateConfigFile(const std::string& path)
{
#ifndef WIN32
    const int fd = open(
        path.c_str(),
        O_WRONLY | O_CREAT | O_EXCL,
        S_IRUSR | S_IWUSR);

    if (fd < 0)
        return NULL;

    FILE* file = fdopen(fd, "w");

    if (file == NULL)
        close(fd);

    return file;
#else
    // Protect new configuration files from inherited
    // permissions granting access to unrelated users.
    PSECURITY_DESCRIPTOR descriptor = NULL;

    if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(
            L"D:P(A;;FA;;;OW)(A;;FA;;;SY)(A;;FA;;;BA)",
            SDDL_REVISION_1,
            &descriptor,
            NULL))
        return NULL;

    SECURITY_ATTRIBUTES attributes;
    attributes.nLength = sizeof(attributes);
    attributes.lpSecurityDescriptor = descriptor;
    attributes.bInheritHandle = FALSE;

    HANDLE handle = CreateFileA(
        path.c_str(),
        GENERIC_WRITE,
        0,
        &attributes,
        CREATE_NEW,
        FILE_ATTRIBUTE_NORMAL,
        NULL);

    LocalFree(descriptor);

    if (handle == INVALID_HANDLE_VALUE)
        return NULL;

    const int fd = _open_osfhandle(
        reinterpret_cast<intptr_t>(handle),
        _O_WRONLY | _O_BINARY);

    if (fd < 0) {
        CloseHandle(handle);
        return NULL;
    }

    FILE* file = _fdopen(fd, "wb");

    if (file == NULL)
        _close(fd);

    return file;
#endif
}

} // namespace

CMasternodeConfig masternodeConfig;

void CMasternodeConfig::add(std::string alias, std::string ip, std::string privKey, std::string txHash, std::string outputIndex)
{
    LOCK(csConfig);

    CMasternodeEntry cme(alias, ip, privKey, txHash, outputIndex);
    entries.push_back(cme);
}

bool CMasternodeConfig::ReadEntries(
    std::vector<CMasternodeEntry>& candidate,
    std::string& strErr,
    bool createIfMissing)
{
    const boost::filesystem::path path =
        GetMasternodeConfigFile();

    boost::filesystem::ifstream streamConfig(path);

    if (!streamConfig.good()) {
        if (!createIfMissing ||
            boost::filesystem::exists(path)) {
            strErr = "Unable to open masternode.conf";
            return false;
        }

        FILE* configFile =
            CreatePrivateConfigFile(path.string());

        if (configFile == NULL) {
            strErr = "Unable to create masternode.conf";
            return false;
        }

        const char* header =
            "# Fibercoin masternode configuration\n"
            "# Format: alias IP:port masternodeprivkey "
            "collateral_output_txid collateral_output_index\n";

        const bool written =
            fputs(header, configFile) >= 0;

        const bool closed =
            fclose(configFile) == 0;

        if (!written || !closed) {
            strErr = "Unable to write masternode.conf";
            return false;
        }

        return true;
    }

    std::set<std::string> aliases;
    std::set<COutPoint> collateral;
    std::set<CKeyID> hotKeys;

    int lineNumber = 0;

    for (std::string line;
         std::getline(streamConfig, line);) {

        ++lineNumber;

        std::istringstream input(line);

        std::string alias;
        std::string ip;
        std::string privKey;
        std::string txHash;
        std::string outputIndex;
        std::string extra;

        if (!(input >> alias) || alias[0] == '#')
            continue;

        const std::string location =
            strprintf(" at line %d", lineNumber);

        if (!(input >> ip >> privKey >>
              txHash >> outputIndex)) {
            strErr =
                "Invalid masternode configuration" +
                location;
            return false;
        }

        if (input >> extra) {
            if (extra[0] != '#') {
                strErr =
                    "Unexpected configuration field" +
                    location;
                return false;
            }
        }

        if (!aliases.insert(alias).second) {
            strErr = "Duplicate alias" + location;
            return false;
        }

        CService service(ip, false);

        if (!service.IsValid() ||
            service.GetPort() == 0) {
            strErr =
                "Invalid masternode service address" +
                location;
            return false;
        }

        CBitcoinSecret secret;

        if (!secret.SetString(privKey)) {
            strErr =
                "Invalid masternode private key" +
                location;
            return false;
        }

        CKey key = secret.GetKey();

        if (!key.IsValid()) {
            strErr =
                "Invalid masternode private key" +
                location;
            return false;
        }

        if (!hotKeys.insert(
                key.GetPubKey().GetID()).second) {
            strErr = "Duplicate masternode hot key" +
                     location;
            return false;
        }

        if (txHash.size() != 64 || !IsHex(txHash)) {
            strErr =
                "Invalid collateral transaction hash" +
                location;
            return false;
        }

        uint256 hash;
        hash.SetHex(txHash);

        if (hash.IsNull()) {
            strErr =
                "Invalid zero collateral hash" +
                location;
            return false;
        }

        CMasternodeEntry entry(
            alias, ip, privKey, txHash, outputIndex);

        int index;

        if (!entry.castOutputIndex(index)) {
            strErr =
                "Invalid collateral output index" +
                location;
            return false;
        }

        if (!collateral.insert(
                COutPoint(hash, index)).second) {
            strErr =
                "Duplicate collateral output" +
                location;
            return false;
        }

        candidate.push_back(entry);
    }

    if (streamConfig.bad() || !streamConfig.eof()) {
        strErr = "Unable to read complete masternode.conf";
        return false;
    }

    return true;
}

bool CMasternodeConfig::read(std::string& strErr)
{
    std::vector<CMasternodeEntry> candidate;

    if (!ReadEntries(candidate, strErr, true))
        return false;

    LOCK(csConfig);
    entries.swap(candidate);

    return true;
}

bool CMasternodeConfig::Reload(
    std::string& strErr,
    size_t& loaded)
{
    if (ShutdownRequested()) {
        strErr = "Node is shutting down";
        return false;
    }

    if (!pwalletMain) {
        strErr = "Controller wallet is unavailable";
        return false;
    }

    std::vector<CMasternodeEntry> candidate;

    if (!ReadEntries(candidate, strErr, false))
        return false;

    // Follow the existing blockchain/wallet lock order.
    LOCK2(cs_main, pwalletMain->cs_wallet);

    {
        LOCK(csConfig);

        if (ShutdownRequested()) {
            strErr = "Node is shutting down";
            return false;
        }

        if (GetBoolArg("-mnconflock", true)) {
            for (auto& entry : candidate) {
                int index;

                if (!entry.castOutputIndex(index)) {
                    strErr = "Invalid collateral output index";
                    return false;
                }

                uint256 hash;
                hash.SetHex(entry.getTxHash());

                COutPoint outpoint(hash, index);
                pwalletMain->LockCoin(outpoint);
            }
        }

        // Do not unlock collateral belonging to removed
        // entries. Unlocking requires explicit user action.
        entries.swap(candidate);
        loaded = entries.size();
    }

    return true;
}

bool CMasternodeConfig::CMasternodeEntry::castOutputIndex(int& n)
{
    if (outputIndex.empty() ||
        outputIndex.find_first_not_of("0123456789")
            != std::string::npos)
        return false;

    try {
        const unsigned long long value =
            std::stoull(outputIndex);

        if (value >
            static_cast<unsigned long long>(
                std::numeric_limits<int>::max()))
            return false;

        n = static_cast<int>(value);
        return true;
    } catch (const std::exception&) {
        return false;
    }
}
