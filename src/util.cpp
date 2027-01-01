
#ifdef WIN32
#include <io.h>
#include <fcntl.h>
#include <stdint.h>
#endif


#ifndef WIN32
#include <fcntl.h>
#include <unistd.h>
#endif
// Copyright (c) 2009-2010 Satoshi Nakamoto
// Copyright (c) 2009-2014 The Bitcoin developers
// Copyright (c) 2014-2015 The Dash developers
// Copyright (c) 2015-2017 The PIVX developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#if defined(HAVE_CONFIG_H)
#include "config/fibercoin-config.h"
#endif

#include "util.h"

#include "allocators.h"
#include "chainparamsbase.h"
#include "random.h"
#include "serialize.h"
#include "sync.h"
#include "utilstrencodings.h"
#include "utiltime.h"

#include <stdarg.h>

#include <boost/date_time/posix_time/posix_time.hpp>
#include <openssl/bio.h>
#include <openssl/buffer.h>
#include <openssl/crypto.h> // for OPENSSL_cleanse()
#include <openssl/evp.h>


#ifndef WIN32
// for posix_fallocate
#ifdef __linux__

#ifdef _POSIX_C_SOURCE
#undef _POSIX_C_SOURCE
#endif

#define _POSIX_C_SOURCE 200112L

#endif // __linux__

#include <algorithm>
#include <fcntl.h>
#include <sys/resource.h>
#include <sys/stat.h>

#else

#ifdef _MSC_VER
#pragma warning(disable : 4786)
#pragma warning(disable : 4804)
#pragma warning(disable : 4805)
#pragma warning(disable : 4717)
#endif

#ifdef _WIN32_WINNT
#undef _WIN32_WINNT
#endif
#define _WIN32_WINNT 0x0501

#ifdef _WIN32_IE
#undef _WIN32_IE
#endif
#define _WIN32_IE 0x0501

#define WIN32_LEAN_AND_MEAN 1
#ifndef NOMINMAX
#define NOMINMAX
#endif

#include <io.h> /* for _commit */
#include <shlobj.h>
#endif

#ifdef HAVE_SYS_PRCTL_H
#include <sys/prctl.h>
#endif

#include <boost/algorithm/string/case_conv.hpp> // for to_lower()
#include <boost/algorithm/string/join.hpp>
#include <boost/algorithm/string/predicate.hpp> // for startswith() and endswith()
#include <boost/filesystem.hpp>
#include <boost/filesystem/fstream.hpp>
#include <boost/foreach.hpp>
#include <boost/program_options/detail/config_file.hpp>
#include <boost/program_options/parsers.hpp>
#include <boost/thread.hpp>
#include <openssl/conf.h>
#include <openssl/crypto.h>
#include <openssl/rand.h>

// Work around clang compilation problem in Boost 1.46:
// /usr/include/boost/program_options/detail/config_file.hpp:163:17: error: call to function 'to_internal' that is neither visible in the template definition nor found by argument-dependent lookup
// See also: http://stackoverflow.com/questions/10020179/compilation-fail-in-boost-librairies-program-options
//           http://clang.debian.net/status.php?version=3.0&key=CANNOT_FIND_FUNCTION
namespace boost
{
namespace program_options
{
std::string to_internal(const std::string&);
}

} // namespace boost

using namespace std;

// Fibercoin only features
// Masternode
bool fMasterNode = false;
bool fMultiMaster = false;
string strMasterNodePrivKey = "";
string strMasterNodeAddr = "";
bool fLiteMode = false;
// SwiftTX
bool fEnableSwiftTX = true;
int nSwiftTXDepth = 5;
/** Spork enforcement enabled time */
int64_t enforceMasternodePaymentsTime = 4085657524;
bool fSucessfullyLoaded = false;
string strBudgetMode = "";

map<string, string> mapArgs;
map<string, vector<string> > mapMultiArgs;
bool fDebug = false;
bool fPrintToConsole = false;
bool fPrintToDebugLog = true;
bool fDaemon = false;
bool fServer = false;
string strMiscWarning;
bool fLogTimestamps = false;
bool fLogIPs = false;
volatile bool fReopenDebugLog = false;

/** Init OpenSSL library multithreading support */
static CCriticalSection** ppmutexOpenSSL;
void locking_callback(int mode, int i, const char* file, int line)
{
    if (mode & CRYPTO_LOCK) {
        ENTER_CRITICAL_SECTION(*ppmutexOpenSSL[i]);
    } else {
        LEAVE_CRITICAL_SECTION(*ppmutexOpenSSL[i]);
    }
}

// Init
class CInit
{
public:
    CInit()
    {
        // Init OpenSSL library multithreading support
        ppmutexOpenSSL = (CCriticalSection**)OPENSSL_malloc(CRYPTO_num_locks() * sizeof(CCriticalSection*));
        for (int i = 0; i < CRYPTO_num_locks(); i++)
            ppmutexOpenSSL[i] = new CCriticalSection();
        CRYPTO_set_locking_callback(locking_callback);

        // OpenSSL can optionally load a config file which lists optional loadable modules and engines.
        // We don't use them so we don't require the config. However some of our libs may call functions
        // which attempt to load the config file, possibly resulting in an exit() or crash if it is missing
        // or corrupt. Explicitly tell OpenSSL not to try to load the file. The result for our libs will be
        // that the config appears to have been loaded and there are no modules/engines available.
        OPENSSL_no_config();

#ifdef WIN32
        // Seed OpenSSL PRNG with current contents of the screen
        RAND_screen();
#endif

        // Seed OpenSSL PRNG with performance counter
        RandAddSeed();
    }
    ~CInit()
    {
        // Securely erase the memory used by the PRNG
        RAND_cleanup();
        // Shutdown OpenSSL library multithreading support
        CRYPTO_set_locking_callback(NULL);
        for (int i = 0; i < CRYPTO_num_locks(); i++)
            delete ppmutexOpenSSL[i];
        OPENSSL_free(ppmutexOpenSSL);
    }
} instance_of_cinit;

/**
 * LogPrintf() has been broken a couple of times now
 * by well-meaning people adding mutexes in the most straightforward way.
 * It breaks because it may be called by global destructors during shutdown.
 * Since the order of destruction of static/global objects is undefined,
 * defining a mutex as a global object doesn't work (the mutex gets
 * destroyed, and then some later destructor calls OutputDebugStringF,
 * maybe indirectly, and you get a core dump at shutdown trying to lock
 * the mutex).
 */

static boost::once_flag debugPrintInitFlag = BOOST_ONCE_INIT;
/**
 * We use boost::call_once() to make sure these are initialized
 * in a thread-safe manner the first time called:
 */
static FILE* fileout = NULL;
static boost::mutex* mutexDebugLog = NULL;

static void DebugPrintInit()
{
    assert(fileout == NULL);
    assert(mutexDebugLog == NULL);

    boost::filesystem::path pathDebug = GetDataDir() / "debug.log";
    fileout = fopen(pathDebug.string().c_str(), "a");
    if (fileout) setbuf(fileout, NULL); // unbuffered

    mutexDebugLog = new boost::mutex();
}

bool LogAcceptCategory(const char* category)
{
    if (category != NULL) {
        if (!fDebug)
            return false;

        // Give each thread quick access to -debug settings.
        // This helps prevent issues debugging global destructors,
        // where mapMultiArgs might be deleted before another
        // global destructor calls LogPrint()
        static boost::thread_specific_ptr<set<string> > ptrCategory;
        if (ptrCategory.get() == NULL) {
            const vector<string>& categories = mapMultiArgs["-debug"];
            ptrCategory.reset(new set<string>(categories.begin(), categories.end()));
            // thread_specific_ptr automatically deletes the set when the thread ends.
            // "fibercoin" is a composite category enabling all Fibercoin-related debug output
            if (ptrCategory->count(string("fibercoin"))) {
                ptrCategory->insert(string("swifttx"));
                ptrCategory->insert(string("masternode"));
                ptrCategory->insert(string("mnpayments"));
                ptrCategory->insert(string("mnbudget"));
            }
        }
        const set<string>& setCategories = *ptrCategory.get();

        // if not debugging everything and not debugging specific category, LogPrint does nothing.
        if (setCategories.count(string("")) == 0 &&
            setCategories.count(string(category)) == 0)
            return false;
    }
    return true;
}

int LogPrintStr(const std::string& str)
{
    int ret = 0; // Returns total number of characters written
    if (fPrintToConsole) {
        // print to console
        ret = fwrite(str.data(), 1, str.size(), stdout);
        fflush(stdout);
    } else if (fPrintToDebugLog && AreBaseParamsConfigured()) {
        static bool fStartedNewLine = true;
        boost::call_once(&DebugPrintInit, debugPrintInitFlag);

        if (fileout == NULL)
            return ret;

        boost::mutex::scoped_lock scoped_lock(*mutexDebugLog);

        // reopen the log file, if requested
        if (fReopenDebugLog) {
            fReopenDebugLog = false;
            boost::filesystem::path pathDebug = GetDataDir() / "debug.log";
            if (freopen(pathDebug.string().c_str(), "a", fileout) != NULL)
                setbuf(fileout, NULL); // unbuffered
        }

        // Debug print useful for profiling
        if (fLogTimestamps && fStartedNewLine)
            ret += fprintf(fileout, "%s ", DateTimeStrFormat("%Y-%m-%d %H:%M:%S", GetTime()).c_str());
        if (!str.empty() && str[str.size() - 1] == '\n')
            fStartedNewLine = true;
        else
            fStartedNewLine = false;

        ret = fwrite(str.data(), 1, str.size(), fileout);
    }

    return ret;
}

/** Interpret string as boolean, for argument parsing */
static bool InterpretBool(const std::string& strValue)
{
    if (strValue.empty())
        return true;
    return (atoi(strValue) != 0);
}

/** Turn -noX into -X=0 */
static void InterpretNegativeSetting(std::string& strKey, std::string& strValue)
{
    if (strKey.length()>3 && strKey[0]=='-' && strKey[1]=='n' && strKey[2]=='o') {
        strKey = "-" + strKey.substr(3);
        strValue = InterpretBool(strValue) ? "0" : "1";
    }
}

void ParseParameters(int argc, const char* const argv[])
{
    mapArgs.clear();
    mapMultiArgs.clear();

    for (int i = 1; i < argc; i++) {
        std::string str(argv[i]);
        std::string strValue;
        size_t is_index = str.find('=');
        if (is_index != std::string::npos) {
            strValue = str.substr(is_index + 1);
            str = str.substr(0, is_index);
        }
#ifdef WIN32
        boost::to_lower(str);
        if (boost::algorithm::starts_with(str, "/"))
            str = "-" + str.substr(1);
#endif

        if (str[0] != '-')
            break;

        // Interpret --foo as -foo.
        // If both --foo and -foo are set, the last takes effect.
        if (str.length() > 1 && str[1] == '-')
            str = str.substr(1);
        InterpretNegativeSetting(str, strValue);

        mapArgs[str] = strValue;
        mapMultiArgs[str].push_back(strValue);
    }
}

std::string GetArg(const std::string& strArg, const std::string& strDefault)
{
    if (mapArgs.count(strArg))
        return mapArgs[strArg];
    return strDefault;
}

int64_t GetArg(const std::string& strArg, int64_t nDefault)
{
    if (mapArgs.count(strArg))
        return atoi64(mapArgs[strArg]);
    return nDefault;
}

bool GetBoolArg(const std::string& strArg, bool fDefault)
{
    if (mapArgs.count(strArg))
        return InterpretBool(mapArgs[strArg]);
    return fDefault;
}

bool SoftSetArg(const std::string& strArg, const std::string& strValue)
{
    if (mapArgs.count(strArg))
        return false;
    mapArgs[strArg] = strValue;
    return true;
}

bool SoftSetBoolArg(const std::string& strArg, bool fValue)
{
    if (fValue)
        return SoftSetArg(strArg, std::string("1"));
    else
        return SoftSetArg(strArg, std::string("0"));
}

static const int screenWidth = 79;
static const int optIndent = 2;
static const int msgIndent = 7;

std::string HelpMessageGroup(const std::string &message) {
    return std::string(message) + std::string("\n\n");
}

std::string HelpMessageOpt(const std::string &option, const std::string &message) {
    return std::string(optIndent,' ') + std::string(option) +
           std::string("\n") + std::string(msgIndent,' ') +
           FormatParagraph(message, screenWidth - msgIndent, msgIndent) +
           std::string("\n\n");
}

static std::string FormatException(std::exception* pex, const char* pszThread)
{
#ifdef WIN32
    char pszModule[MAX_PATH] = "";
    GetModuleFileNameA(NULL, pszModule, sizeof(pszModule));
#else
    const char* pszModule = "fibercoin";
#endif
    if (pex)
        return strprintf(
            "EXCEPTION: %s       \n%s       \n%s in %s       \n", typeid(*pex).name(), pex->what(), pszModule, pszThread);
    else
        return strprintf(
            "UNKNOWN EXCEPTION       \n%s in %s       \n", pszModule, pszThread);
}

void PrintExceptionContinue(std::exception* pex, const char* pszThread)
{
    std::string message = FormatException(pex, pszThread);
    LogPrintf("\n\n************************\n%s\n", message);
    fprintf(stderr, "\n\n************************\n%s\n", message.c_str());
    strMiscWarning = message;
}

boost::filesystem::path GetDefaultDataDir()
{
    namespace fs = boost::filesystem;
// Windows < Vista: C:\Documents and Settings\Username\Application Data\Fibercoin
// Windows >= Vista: C:\Users\Username\AppData\Roaming\Fibercoin
// Mac: ~/Library/Application Support/Fibercoin
// Unix: ~/.fibercoin
#ifdef WIN32
    // Windows
    return GetSpecialFolderPath(CSIDL_APPDATA) / "Fibercoin";
#else
    fs::path pathRet;
    char* pszHome = getenv("HOME");
    if (pszHome == NULL || strlen(pszHome) == 0)
        pathRet = fs::path("/");
    else
        pathRet = fs::path(pszHome);
#ifdef MAC_OSX
    // Mac
    pathRet /= "Library/Application Support";
    TryCreateDirectory(pathRet);
    return pathRet / "Fibercoin";
#else
    // Unix
    return pathRet / ".fibercoin";
#endif
#endif
}

static boost::filesystem::path pathCached;
static boost::filesystem::path pathCachedNetSpecific;
static CCriticalSection csPathCached;

const boost::filesystem::path& GetDataDir(bool fNetSpecific)
{
    namespace fs = boost::filesystem;

    LOCK(csPathCached);

    fs::path& path = fNetSpecific ? pathCachedNetSpecific : pathCached;

    // This can be called during exceptions by LogPrintf(), so we cache the
    // value so we don't have to do memory allocations after that.
    if (!path.empty())
        return path;

    if (mapArgs.count("-datadir")) {
        path = fs::system_complete(mapArgs["-datadir"]);
        if (!fs::is_directory(path)) {
            path = "";
            return path;
        }
    } else {
        path = GetDefaultDataDir();
    }
    if (fNetSpecific)
        path /= BaseParams().DataDir();

    fs::create_directories(path);

    return path;
}

void ClearDatadirCache()
{
    pathCached = boost::filesystem::path();
    pathCachedNetSpecific = boost::filesystem::path();
}

boost::filesystem::path GetConfigFile()
{
    boost::filesystem::path pathConfigFile(GetArg("-conf", "fibercoin.conf"));
    if (!pathConfigFile.is_absolute())
        pathConfigFile = GetDataDir(false) / pathConfigFile;

    return pathConfigFile;
}

boost::filesystem::path GetMasternodeConfigFile()
{
    boost::filesystem::path pathConfigFile(GetArg("-mnconf", "masternode.conf"));
    if (!pathConfigFile.is_absolute()) pathConfigFile = GetDataDir() / pathConfigFile;
    return pathConfigFile;
}

boost::filesystem::path GetMultiMasternodeConfigFile()
{
    boost::filesystem::path pathConfigFile(
        GetArg("-multimasterconf", "multimaster.conf"));

    if (!pathConfigFile.is_absolute())
        pathConfigFile = GetDataDir() / pathConfigFile;

    return pathConfigFile;
}

static const char* DEFAULT_CONFIG =
R"(# ============================================================
# Fibercoin Normal Desktop / Laptop Wallet
# ============================================================

# ------------------------------------------------------------
# GENERAL NODE SETTINGS
# ------------------------------------------------------------

listen=1
logtimestamps=1
maxconnections=125

# ------------------------------------------------------------
# NETWORK SETTINGS
# ------------------------------------------------------------

# Fibercoin mainnet P2P port:
# 30114

# ------------------------------------------------------------
# KNOWN FIBERCOIN PEERS
# ------------------------------------------------------------

# Primary DNS-named Fibercoin node
addnode=seed.fibercoin.info:30114

addnode=38.242.142.211:30114
addnode=207.180.217.38:30114
addnode=89.116.28.74:30114
addnode=137.184.98.124:30114
addnode=165.22.11.236:30114
addnode=193.176.79.83:30114

# Additional manually configured peers can be added below:
#addnode=HOST_OR_IP:30114

# ------------------------------------------------------------
# MASTERNODE / SERVER SETTINGS
# Normal desktop wallets do not need these.
# ------------------------------------------------------------

#daemon=1
#server=1
#txindex=1
#masternode=1

# Public masternode address:
#externalip=YOUR_MASTERNODE_IP:30114

# Masternode private key:
#masternodeprivkey=YOUR_MASTERNODE_PRIVATE_KEY

# ------------------------------------------------------------
# RPC SETTINGS
# ------------------------------------------------------------

#rpcuser=FibercoinRPC
#rpcpassword=YOUR_STRONG_RPC_PASSWORD
#rpcport=33114
#rpcbind=127.0.0.1
#rpcallowip=127.0.0.1

# ------------------------------------------------------------
# OPTIONAL SETTINGS
# ------------------------------------------------------------

#detachdb=1
#debug=1
#debug=net
)";

static void CreateDefaultConfigFileIfNeeded(
    const boost::filesystem::path& pathConfigFile)
{
    bool fCreateDefault = !boost::filesystem::exists(pathConfigFile);

    if (!fCreateDefault) {
        try {
            fCreateDefault =
                boost::filesystem::is_regular_file(pathConfigFile) &&
                boost::filesystem::file_size(pathConfigFile) == 0;
        } catch (const boost::filesystem::filesystem_error&) {
            return;
        }
    }

    if (!fCreateDefault)
        return;

    FILE* configFile = fopen(pathConfigFile.string().c_str(), "w");
    if (configFile == NULL)
        return;

    const int result = fputs(DEFAULT_CONFIG, configFile);
    fclose(configFile);

    if (result >= 0) {
        LogPrintf(
            "Created default configuration file %s\n",
            pathConfigFile.string());
    }
}

void ReadConfigFile(map<string, string>& mapSettingsRet,
    map<string, vector<string> >& mapMultiSettingsRet)
{
    const boost::filesystem::path pathConfigFile = GetConfigFile();

    CreateDefaultConfigFileIfNeeded(pathConfigFile);

    boost::filesystem::ifstream streamConfig(pathConfigFile);
    if (!streamConfig.good())
        return;

    set<string> setOptions;
    setOptions.insert("*");

    for (boost::program_options::detail::config_file_iterator it(streamConfig, setOptions), end; it != end; ++it) {
        // Don't overwrite existing settings so command line settings override fibercoin.conf
        string strKey = string("-") + it->string_key;
        string strValue = it->value[0];
        InterpretNegativeSetting(strKey, strValue);
        if (mapSettingsRet.count(strKey) == 0)
            mapSettingsRet[strKey] = strValue;
        mapMultiSettingsRet[strKey].push_back(strValue);
    }
    // If datadir is changed in .conf file:
    ClearDatadirCache();
}

#ifndef WIN32
boost::filesystem::path GetPidFile()
{
    boost::filesystem::path pathPidFile(GetArg("-pid", "fibercoind.pid"));
    if (!pathPidFile.is_absolute()) pathPidFile = GetDataDir() / pathPidFile;
    return pathPidFile;
}

void CreatePidFile(const boost::filesystem::path& path, pid_t pid)
{
    FILE* file = fopen(path.string().c_str(), "w");
    if (file) {
        fprintf(file, "%d\n", pid);
        fclose(file);
    }
}
#endif

// Recovery must never replace an existing evidence directory.
bool MoveRecoveryDirectory(const boost::filesystem::path& source,
                           const boost::filesystem::path& destination)
{
    if (boost::filesystem::symlink_status(source).type() !=
            boost::filesystem::directory_file ||
        boost::filesystem::symlink_status(destination).type() !=
            boost::filesystem::file_not_found)
        return false;
#ifdef WIN32
    // No COPY_ALLOWED or REPLACE_EXISTING: preserve the original on failure.
    const DWORD attributes = GetFileAttributesW(source.wstring().c_str());
    if (attributes == INVALID_FILE_ATTRIBUTES ||
        (attributes & FILE_ATTRIBUTE_REPARSE_POINT))
        return false;
    return MoveFileExW(source.wstring().c_str(),
                       destination.wstring().c_str(),
                       MOVEFILE_WRITE_THROUGH) != 0;
#else
    // The data directory lock excludes other Fibercoin writers.
    boost::system::error_code ec;
    boost::filesystem::rename(source, destination, ec);
    return !ec;
#endif
}

bool RenameOver(boost::filesystem::path src, boost::filesystem::path dest)
{
#ifdef WIN32
    return MoveFileExA(src.string().c_str(), dest.string().c_str(),
               MOVEFILE_REPLACE_EXISTING) != 0;
#else
    int rc = std::rename(src.string().c_str(), dest.string().c_str());
    return (rc == 0);
#endif /* WIN32 */
}

/**
 * Ignores exceptions thrown by Boost's create_directory if the requested directory exists.
 * Specifically handles case where path p exists, but it wasn't possible for the user to
 * write to the parent directory.
 */
bool TryCreateDirectory(const boost::filesystem::path& p)
{
    try {
        return boost::filesystem::create_directory(p);
    } catch (boost::filesystem::filesystem_error) {
        if (!boost::filesystem::exists(p) || !boost::filesystem::is_directory(p))
            throw;
    }

    // create_directory didn't create the directory, it had to have existed already
    return false;
}


// Recovery checkpoint, not a Windows directory fsync.
// Windows recovery relies on checked file persistence,
// checked filesystem transitions and startup verification.
bool CheckRecoveryDirectory(
    const boost::filesystem::path& directory)
{
#ifdef WIN32
    const std::wstring path =
        boost::filesystem::absolute(directory).wstring();

    const DWORD attributes =
        GetFileAttributesW(path.c_str());

    if (attributes == INVALID_FILE_ATTRIBUTES ||
        !(attributes & FILE_ATTRIBUTE_DIRECTORY) ||
        (attributes & FILE_ATTRIBUTE_REPARSE_POINT))
        return false;

    wchar_t root[32768];

    if (!GetVolumePathNameW(path.c_str(), root, 32768))
        return false;

    return GetDriveTypeW(root) == DRIVE_FIXED;
#else
    return CommitStorageDirectory(directory);
#endif
}

bool CommitStorageDirectory(
    const boost::filesystem::path& directory)
{
#ifdef WIN32
    // Windows does not expose a portable directory fsync. Flush the
    // containing local volume instead; this requires volume access rights.
    // Never treat an unsupported or denied flush as durable success.
    const std::wstring path = boost::filesystem::absolute(directory).wstring();
    const DWORD attributes = GetFileAttributesW(path.c_str());
    if (attributes == INVALID_FILE_ATTRIBUTES ||
        !(attributes & FILE_ATTRIBUTE_DIRECTORY) ||
        (attributes & FILE_ATTRIBUTE_REPARSE_POINT))
        return false;

    wchar_t root[32768];
    wchar_t volume[32768];
    if (!GetVolumePathNameW(path.c_str(), root, 32768) ||
        GetDriveTypeW(root) != DRIVE_FIXED ||
        !GetVolumeNameForVolumeMountPointW(root, volume, 32768))
        return false;

    std::wstring device(volume);
    if (device.empty() || device.back() != L'\\')
        return false;
    device.pop_back();

    HANDLE handle = CreateFileW(device.c_str(), GENERIC_WRITE,
        FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING, 0, NULL);
    if (handle == INVALID_HANDLE_VALUE)
        return false;

    const bool flushed = FlushFileBuffers(handle) != 0;
    const bool closed = CloseHandle(handle) != 0;
    return flushed && closed;
#else
    int flags = O_RDONLY;

#ifdef O_DIRECTORY
    flags |= O_DIRECTORY;
#endif

    const int fd = open(
        directory.string().c_str(), flags);

    if (fd < 0)
        return false;

    int result;

    do {
        result = fsync(fd);
    } while (result != 0 && errno == EINTR);

    const bool closed = close(fd) == 0;

    return result == 0 && closed;
#endif
}

bool FileCommit(FILE* fileout)
{
    if (fileout == NULL)
        return false;

    if (fflush(fileout) != 0)
        return false;

#ifdef WIN32
    HANDLE hFile = (HANDLE)_get_osfhandle(_fileno(fileout));
    if (hFile == INVALID_HANDLE_VALUE)
        return false;

    return FlushFileBuffers(hFile) != 0;
#else
#if defined(__linux__) || defined(__NetBSD__)
    return fdatasync(fileno(fileout)) == 0;
#elif defined(__APPLE__) && defined(F_FULLFSYNC)
    return fcntl(fileno(fileout), F_FULLFSYNC, 0) == 0;
#else
    return fsync(fileno(fileout)) == 0;
#endif
#endif
}


// Publish a complete journal before any recovery transition.
// The caller must hold the data directory lock.
FILE* OpenRecoveryMarker(
    const boost::filesystem::path& path)
{
#ifdef WIN32
    HANDLE handle = CreateFileW(
        path.wstring().c_str(),
        FILE_APPEND_DATA | GENERIC_WRITE,
        FILE_SHARE_READ,
        NULL,
        OPEN_ALWAYS,
        FILE_FLAG_OPEN_REPARSE_POINT |
        FILE_FLAG_WRITE_THROUGH,
        NULL);

    if (handle == INVALID_HANDLE_VALUE)
        return NULL;

    BY_HANDLE_FILE_INFORMATION info;

    if (!GetFileInformationByHandle(handle, &info) ||
        (info.dwFileAttributes &
            (FILE_ATTRIBUTE_REPARSE_POINT |
             FILE_ATTRIBUTE_DIRECTORY)) ||
        GetFileType(handle) != FILE_TYPE_DISK) {
        CloseHandle(handle);
        return NULL;
    }

    const int fd = _open_osfhandle(
        reinterpret_cast<intptr_t>(handle),
        _O_WRONLY | _O_APPEND | _O_BINARY);

    if (fd < 0) {
        CloseHandle(handle);
        return NULL;
    }

    FILE* file = _fdopen(fd, "ab");

    if (!file)
        _close(fd);

    return file;
#else
    int flags = O_WRONLY | O_APPEND | O_CREAT | O_NONBLOCK;

#ifdef O_NOFOLLOW
    flags |= O_NOFOLLOW;
#else
    return NULL;
#endif

    const int fd = open(
        path.string().c_str(), flags, 0600);

    if (fd < 0)
        return NULL;

    struct stat info;

    if (fstat(fd, &info) != 0 ||
        !S_ISREG(info.st_mode)) {
        close(fd);
        return NULL;
    }

    FILE* file = fdopen(fd, "ab");

    if (!file)
        close(fd);

    return file;
#endif
}

bool PublishRecoveryJournal(
    const boost::filesystem::path& destination,
    const std::string& record)
{
    try {
        if (record.empty() ||
            boost::filesystem::symlink_status(destination).type() !=
                boost::filesystem::file_not_found)
            return false;

        const boost::filesystem::path temporary =
            destination.parent_path() /
            boost::filesystem::unique_path(
                "recovery-journal-%%%%%%%%%%%%%%%%.tmp");

#ifdef WIN32
        HANDLE handle = CreateFileW(
            temporary.wstring().c_str(),
            GENERIC_WRITE,
            0,
            NULL,
            CREATE_NEW,
            FILE_ATTRIBUTE_NORMAL | FILE_FLAG_WRITE_THROUGH,
            NULL);

        if (handle == INVALID_HANDLE_VALUE)
            return false;

        const int fd = _open_osfhandle(
            reinterpret_cast<intptr_t>(handle),
            _O_WRONLY | _O_BINARY);

        if (fd < 0) {
            CloseHandle(handle);
            return false;
        }

        FILE* file = _fdopen(fd, "wb");

        if (!file) {
            _close(fd);
            return false;
        }
#else
        const int fd = open(
            temporary.string().c_str(),
            O_WRONLY | O_CREAT | O_EXCL, 0600);

        if (fd < 0)
            return false;

        FILE* file = fdopen(fd, "wb");

        if (!file) {
            close(fd);
            return false;
        }
#endif

        if (!file)
            return false;

        const bool written =
            fwrite(record.data(), 1, record.size(), file) ==
                record.size();

        const bool committed = FileCommit(file);
        const bool streamOK = ferror(file) == 0;
        const bool closed = fclose(file) == 0;

        if (!written || !committed || !streamOK || !closed)
            return false;

#ifdef WIN32
        if (!MoveFileExW(
                temporary.wstring().c_str(),
                destination.wstring().c_str(),
                MOVEFILE_WRITE_THROUGH))
            return false;
#else
        // Publish without replacing an existing journal.
        if (link(temporary.string().c_str(),
                 destination.string().c_str()) != 0)
            return false;

        if (unlink(temporary.string().c_str()) != 0)
            return false;
#endif

        return CheckRecoveryDirectory(
            destination.parent_path());

    } catch (const std::exception& e) {
        LogPrintf(
            "Recovery journal publication failed: %s\n",
            e.what());
        return false;
    }
}

bool TruncateFile(FILE* file, unsigned int length)
{
#if defined(WIN32)
    return _chsize(_fileno(file), length) == 0;
#else
    return ftruncate(fileno(file), length) == 0;
#endif
}

/**
 * this function tries to raise the file descriptor limit to the requested number.
 * It returns the actual file descriptor limit (which may be more or less than nMinFD)
 */
int RaiseFileDescriptorLimit(int nMinFD)
{
#if defined(WIN32)
    return 2048;
#else
    struct rlimit limitFD;
    if (getrlimit(RLIMIT_NOFILE, &limitFD) != -1) {
        if (limitFD.rlim_cur < (rlim_t)nMinFD) {
            limitFD.rlim_cur = nMinFD;
            if (limitFD.rlim_cur > limitFD.rlim_max)
                limitFD.rlim_cur = limitFD.rlim_max;
            setrlimit(RLIMIT_NOFILE, &limitFD);
            getrlimit(RLIMIT_NOFILE, &limitFD);
        }
        return limitFD.rlim_cur;
    }
    return nMinFD; // getrlimit failed, assume it's fine
#endif
}

/**
 * this function tries to make a particular range of a file allocated (corresponding to disk space)
 * Returns false on failure and never shrinks existing file contents.
 */

bool IsUnusedStorageRange(
    FILE* file, uint64_t start, uint64_t length)
{
    if (file == NULL ||
        length == 0 ||
        start > 0x7fffffffULL ||
        length > 0x7fffffffULL - start)
        return false;

    if (fseek(file, 0, SEEK_END) != 0)
        return false;

    const long end = ftell(file);

    if (end < 0 || ferror(file))
        return false;

    const uint64_t physicalSize =
        static_cast<uint64_t>(end);

    if (start > physicalSize)
        return false;

    if (start == physicalSize)
        return true;

    uint64_t remaining = length;

    if (remaining > physicalSize - start)
        remaining = physicalSize - start;

    if (fseek(file, static_cast<long>(start), SEEK_SET) != 0)
        return false;

    unsigned char buffer[16384];

    while (remaining > 0) {
        const size_t count =
            remaining < sizeof(buffer)
                ? static_cast<size_t>(remaining)
                : sizeof(buffer);

        if (fread(buffer, 1, count, file) != count ||
            ferror(file))
            return false;

        for (size_t i = 0; i < count; ++i) {
            if (buffer[i] != 0)
                return false;
        }

        remaining -= count;
    }

    return true;
}

bool AllocateFileRange(
    FILE* file, unsigned int offset, unsigned int length)
{
    if (file == NULL)
        return false;

    if (length == 0)
        return true;

    const uint64_t target =
        static_cast<uint64_t>(offset) + length;

    // Keep file positioning within the supported portable range.
    if (target > 0x7fffffffULL)
        return false;

    if (fflush(file) != 0)
        return false;

    if (fseek(file, 0, SEEK_END) != 0)
        return false;

    const long current = ftell(file);

    if (current < 0)
        return false;

    const uint64_t currentSize =
        static_cast<uint64_t>(current);

    // Preallocation must never shrink an existing file.
    if (target <= currentSize)
        return true;

#if defined(WIN32)

    HANDLE hFile =
        (HANDLE)_get_osfhandle(_fileno(file));

    if (hFile == INVALID_HANDLE_VALUE)
        return false;

    LARGE_INTEGER endPosition;
    endPosition.QuadPart = target;

    if (!SetFilePointerEx(
            hFile, endPosition, NULL, FILE_BEGIN))
        return false;

    if (!SetEndOfFile(hFile))
        return false;

#elif defined(MAC_OSX)

    fstore_t fst = {};

    fst.fst_flags = F_ALLOCATECONTIG;
    fst.fst_posmode = F_PEOFPOSMODE;
    fst.fst_offset = 0;
    fst.fst_length =
        static_cast<off_t>(target - currentSize);

    if (fcntl(fileno(file), F_PREALLOCATE, &fst) == -1) {
        fst.fst_flags = F_ALLOCATEALL;
        fst.fst_bytesalloc = 0;

        if (fcntl(fileno(file), F_PREALLOCATE, &fst) == -1)
            return false;
    }

    if (ftruncate(
            fileno(file),
            static_cast<off_t>(target)) != 0)
        return false;

#elif defined(__linux__)

    const int result = posix_fallocate(
        fileno(file),
        static_cast<off_t>(currentSize),
        static_cast<off_t>(target - currentSize));

    if (result != 0) {
        errno = result;
        return false;
    }

#else

    // Extend only from physical EOF.
    // Never write over existing file contents.
    static const char buffer[65536] = {};

    if (fseek(file, current, SEEK_SET) != 0)
        return false;

    uint64_t remaining = target - currentSize;

    while (remaining > 0) {
        const size_t count =
            remaining < sizeof(buffer)
                ? static_cast<size_t>(remaining)
                : sizeof(buffer);

        if (fwrite(buffer, 1, count, file) != count)
            return false;

        remaining -= count;
    }

#endif

    if (fflush(file) != 0)
        return false;

    if (fseek(file, 0, SEEK_END) != 0)
        return false;

    const long finalSize = ftell(file);

    if (finalSize < 0)
        return false;

    return static_cast<uint64_t>(finalSize) >= target;
}

void ShrinkDebugFile()
{
    // Scroll debug.log if it's getting too big
    boost::filesystem::path pathLog = GetDataDir() / "debug.log";
    FILE* file = fopen(pathLog.string().c_str(), "r");
    if (file && boost::filesystem::file_size(pathLog) > 10 * 1000000) {
        // Restart the file with some of the end
        std::vector<char> vch(200000, 0);
        fseek(file, -((long)vch.size()), SEEK_END);
        int nBytes = fread(begin_ptr(vch), 1, vch.size(), file);
        fclose(file);

        file = fopen(pathLog.string().c_str(), "w");
        if (file) {
            fwrite(begin_ptr(vch), 1, nBytes, file);
            fclose(file);
        }
    } else if (file != NULL)
        fclose(file);
}

#ifdef WIN32
boost::filesystem::path GetSpecialFolderPath(int nFolder, bool fCreate)
{
    namespace fs = boost::filesystem;

    char pszPath[MAX_PATH] = "";

    if (SHGetSpecialFolderPathA(NULL, pszPath, nFolder, fCreate)) {
        return fs::path(pszPath);
    }

    LogPrintf("SHGetSpecialFolderPathA() failed, could not obtain requested path.\n");
    return fs::path("");
}
#endif

boost::filesystem::path GetTempPath()
{
#if BOOST_FILESYSTEM_VERSION == 3
    return boost::filesystem::temp_directory_path();
#else
    // TODO: remove when we don't support filesystem v2 anymore
    boost::filesystem::path path;
#ifdef WIN32
    char pszPath[MAX_PATH] = "";

    if (GetTempPathA(MAX_PATH, pszPath))
        path = boost::filesystem::path(pszPath);
#else
    path = boost::filesystem::path("/tmp");
#endif
    if (path.empty() || !boost::filesystem::is_directory(path)) {
        LogPrintf("GetTempPath(): failed to find temp path\n");
        return boost::filesystem::path("");
    }
    return path;
#endif
}

void runCommand(std::string strCommand)
{
    int nErr = ::system(strCommand.c_str());
    if (nErr)
        LogPrintf("runCommand error: system(%s) returned %d\n", strCommand, nErr);
}

void RenameThread(const char* name)
{
#if defined(PR_SET_NAME)
    // Only the first 15 characters are used (16 - NUL terminator)
    ::prctl(PR_SET_NAME, name, 0, 0, 0);
#elif 0 && (defined(__FreeBSD__) || defined(__OpenBSD__))
    // TODO: This is currently disabled because it needs to be verified to work
    //       on FreeBSD or OpenBSD first. When verified the '0 &&' part can be
    //       removed.
    pthread_set_name_np(pthread_self(), name);

#elif defined(MAC_OSX) && defined(__MAC_OS_X_VERSION_MAX_ALLOWED)

// pthread_setname_np is XCode 10.6-and-later
#if __MAC_OS_X_VERSION_MAX_ALLOWED >= 1060
    pthread_setname_np(name);
#endif

#else
    // Prevent warnings for unused parameters...
    (void)name;
#endif
}

void SetupEnvironment()
{
// On most POSIX systems (e.g. Linux, but not BSD) the environment's locale
// may be invalid, in which case the "C" locale is used as fallback.
#if !defined(WIN32) && !defined(MAC_OSX) && !defined(__FreeBSD__) && !defined(__OpenBSD__)
    try {
        std::locale(""); // Raises a runtime error if current locale is invalid
    } catch (const std::runtime_error&) {
        setenv("LC_ALL", "C", 1);
    }
#endif
    // The path locale is lazy initialized and to avoid deinitialization errors
    // in multithreading environments, it is set explicitly by the main thread.
    // A dummy locale is used to extract the internal default locale, used by
    // boost::filesystem::path, which is then used to explicitly imbue the path.
    std::locale loc = boost::filesystem::path::imbue(std::locale::classic());
    boost::filesystem::path::imbue(loc);
}

void SetThreadPriority(int nPriority)
{
#ifdef WIN32
    SetThreadPriority(GetCurrentThread(), nPriority);
#else // WIN32
#ifdef PRIO_THREAD
    setpriority(PRIO_THREAD, 0, nPriority);
#else  // PRIO_THREAD
    setpriority(PRIO_PROCESS, 0, nPriority);
#endif // PRIO_THREAD
#endif // WIN32
}
