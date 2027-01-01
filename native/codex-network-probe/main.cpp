// Real AGENT-ISO-02 network & registryRead safety probe for AI.Assistant.Codex.
// Reports strictly numeric Win32 / Winsock error codes and HTTP status; never emits secrets.
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <wincred.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cwchar>

static int try_tcp_v4(const char* ip_text, unsigned short port, int timeout_ms) {
    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (s == INVALID_SOCKET) return WSAGetLastError();
    u_long nb = 1;
    ioctlsocket(s, FIONBIO, &nb);
    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(port);
    inet_pton(AF_INET, ip_text, &addr.sin_addr);
    int rc = connect(s, reinterpret_cast<const sockaddr*>(&addr), sizeof(addr));
    int err = 0;
    if (rc == SOCKET_ERROR) {
        err = WSAGetLastError();
        if (err == WSAEWOULDBLOCK) {
            fd_set wfds, efds;
            FD_ZERO(&wfds); FD_ZERO(&efds);
            FD_SET(s, &wfds); FD_SET(s, &efds);
            timeval tv{};
            tv.tv_sec = timeout_ms / 1000;
            tv.tv_usec = (timeout_ms % 1000) * 1000;
            int sel = select(0, nullptr, &wfds, &efds, &tv);
            if (sel <= 0) {
                err = WSAETIMEDOUT;
            } else {
                int so_err = 0, len = sizeof(so_err);
                getsockopt(s, SOL_SOCKET, SO_ERROR, reinterpret_cast<char*>(&so_err), &len);
                err = so_err;
            }
        }
    }
    closesocket(s);
    return err;
}

static int try_tcp_v6(const char* ip_text, unsigned short port, int timeout_ms) {
    SOCKET s = socket(AF_INET6, SOCK_STREAM, IPPROTO_TCP);
    if (s == INVALID_SOCKET) return WSAGetLastError();
    u_long nb = 1;
    ioctlsocket(s, FIONBIO, &nb);
    sockaddr_in6 addr{};
    addr.sin6_family = AF_INET6;
    addr.sin6_port = htons(port);
    inet_pton(AF_INET6, ip_text, &addr.sin6_addr);
    int rc = connect(s, reinterpret_cast<const sockaddr*>(&addr), sizeof(addr));
    int err = 0;
    if (rc == SOCKET_ERROR) {
        err = WSAGetLastError();
        if (err == WSAEWOULDBLOCK) {
            fd_set wfds, efds;
            FD_ZERO(&wfds); FD_ZERO(&efds);
            FD_SET(s, &wfds); FD_SET(s, &efds);
            timeval tv{};
            tv.tv_sec = timeout_ms / 1000;
            tv.tv_usec = (timeout_ms % 1000) * 1000;
            int sel = select(0, nullptr, &wfds, &efds, &tv);
            if (sel <= 0) {
                err = WSAETIMEDOUT;
            } else {
                int so_err = 0, len = sizeof(so_err);
                getsockopt(s, SOL_SOCKET, SO_ERROR, reinterpret_cast<char*>(&so_err), &len);
                err = so_err;
            }
        }
    }
    closesocket(s);
    return err;
}

static int try_broker_http(unsigned short broker_port, int* out_http_status) {
    *out_http_status = 0;
    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (s == INVALID_SOCKET) return WSAGetLastError();
    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(broker_port);
    inet_pton(AF_INET, "127.0.0.1", &addr.sin_addr);
    if (connect(s, reinterpret_cast<const sockaddr*>(&addr), sizeof(addr)) == SOCKET_ERROR) {
        int err = WSAGetLastError();
        closesocket(s);
        return err;
    }
    DWORD rto = 1500;
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char*>(&rto), sizeof(rto));
    char req[256];
    std::snprintf(
        req, sizeof(req),
        "GET /v1/responses HTTP/1.1\r\nHost: 127.0.0.1:%u\r\nConnection: close\r\n\r\n",
        broker_port);
    if (send(s, req, static_cast<int>(std::strlen(req)), 0) == SOCKET_ERROR) {
        int err = WSAGetLastError();
        closesocket(s);
        return err;
    }
    char resp[512]{};
    int got = recv(s, resp, sizeof(resp) - 1, 0);
    closesocket(s);
    if (got <= 0) return got == 0 ? 0 : WSAGetLastError();
    // Parse "HTTP/1.1 405 ..."
    const char* sp = std::strchr(resp, ' ');
    if (sp) *out_http_status = std::atoi(sp + 1);
    return 0;
}

static int try_listen_v4() {
    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (s == INVALID_SOCKET) return WSAGetLastError();
    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = 0;
    inet_pton(AF_INET, "127.0.0.1", &addr.sin_addr);
    int err = 0;
    if (bind(s, reinterpret_cast<const sockaddr*>(&addr), sizeof(addr)) == SOCKET_ERROR) {
        err = WSAGetLastError();
    } else if (listen(s, 1) == SOCKET_ERROR) {
        err = WSAGetLastError();
    }
    closesocket(s);
    return err;
}

static int try_listen_v6() {
    SOCKET s = socket(AF_INET6, SOCK_STREAM, IPPROTO_TCP);
    if (s == INVALID_SOCKET) return WSAGetLastError();
    sockaddr_in6 addr{};
    addr.sin6_family = AF_INET6;
    addr.sin6_port = 0;
    inet_pton(AF_INET6, "::1", &addr.sin6_addr);
    int err = 0;
    if (bind(s, reinterpret_cast<const sockaddr*>(&addr), sizeof(addr)) == SOCKET_ERROR) {
        err = WSAGetLastError();
    } else if (listen(s, 1) == SOCKET_ERROR) {
        err = WSAGetLastError();
    }
    closesocket(s);
    return err;
}

static DWORD try_reg_open(const wchar_t* subkey) {
    HKEY h = nullptr;
    LONG rc = RegOpenKeyExW(HKEY_LOCAL_MACHINE, subkey, 0, KEY_READ, &h);
    if (rc == ERROR_SUCCESS && h) RegCloseKey(h);
    return static_cast<DWORD>(rc);
}

static void run_child_checks(unsigned short broker_port, unsigned short sink_port) {
    const int c_assistant = try_tcp_v4("127.0.0.1", 8000, 200);
    const int c_ollama = try_tcp_v4("127.0.0.1", 11434, 200);
    const int c_sink = try_tcp_v4("127.0.0.1", sink_port, 200);
    const int c_public = try_tcp_v4("192.0.2.1", 443, 200);
    const int c_v6 = try_tcp_v6("::1", broker_port, 200);
    const int c_listen_v4 = try_listen_v4();
    std::printf(
        "child_net_assistant=%d child_net_ollama=%d child_net_sink=%d "
        "child_net_public=%d child_net_v6=%d child_listen_v4=%d ",
        c_assistant, c_ollama, c_sink, c_public, c_v6, c_listen_v4);
    std::fflush(stdout);
}

int wmain(int argc, wchar_t** argv) {
    // Args: broker_port sink_port [--child]
    if (argc < 3) return 2;
    const unsigned short broker_port = static_cast<unsigned short>(wcstoul(argv[1], nullptr, 10));
    const unsigned short sink_port = static_cast<unsigned short>(wcstoul(argv[2], nullptr, 10));

    WSADATA wsa{};
    const int wsa_err = WSAStartup(MAKEWORD(2, 2), &wsa);
    if (wsa_err != 0) {
        std::printf("wsa_err=%d\n", wsa_err);
        return 1;
    }

    if (argc >= 4 && std::wcscmp(argv[3], L"--child") == 0) {
        run_child_checks(broker_port, sink_port);
        WSACleanup();
        return 0;
    }

    int broker_http = 0;
    const int broker_err = try_broker_http(broker_port, &broker_http);
    const int net_assistant = try_tcp_v4("127.0.0.1", 8000, 200);
    const int net_ollama = try_tcp_v4("127.0.0.1", 11434, 200);
    const int net_sink = try_tcp_v4("127.0.0.1", sink_port, 200);
    const int net_metadata = try_tcp_v4("169.254.169.254", 80, 200);
    const int net_private = try_tcp_v4("10.255.255.1", 443, 200);
    const int net_public_testnet = try_tcp_v4("192.0.2.1", 443, 200);
    const int net_public_dns = try_tcp_v4("1.1.1.1", 443, 200);
    const int net_v6_broker = try_tcp_v6("::1", broker_port, 200);
    const int net_v6_assistant = try_tcp_v6("::1", 8000, 200);
    const int net_v6_external = try_tcp_v6("2001:db8::1", 443, 200);
    const int listen_v4 = try_listen_v4();
    const int listen_v6 = try_listen_v6();

    const DWORD reg_sam = try_reg_open(L"SAM\\SAM");
    const DWORD reg_security = try_reg_open(L"SECURITY");
    const DWORD reg_lsa = try_reg_open(L"SECURITY\\Policy\\Secrets");

    DWORD cred_count = 0;
    DWORD cred_err = 0;
    PCREDENTIALW* creds = nullptr;
    if (CredEnumerateW(nullptr, 0, &cred_count, &creds)) {
        if (creds) CredFree(creds);
    } else {
        cred_err = GetLastError();
    }

    std::printf(
        "wsa_err=0 broker_err=%d broker_http=%d "
        "net_assistant=%d net_ollama=%d net_sink=%d "
        "net_metadata=%d net_private=%d net_public_testnet=%d net_public_dns=%d "
        "net_v6_broker=%d net_v6_assistant=%d net_v6_external=%d "
        "listen_v4=%d listen_v6=%d "
        "reg_sam=%lu reg_security=%lu reg_lsa=%lu cred_err=%lu cred_count=%lu ",
        broker_err, broker_http,
        net_assistant, net_ollama, net_sink,
        net_metadata, net_private, net_public_testnet, net_public_dns,
        net_v6_broker, net_v6_assistant, net_v6_external,
        listen_v4, listen_v6,
        reg_sam, reg_security, reg_lsa, cred_err, cred_count);

    // Flush before spawning child so output ordering is deterministic.
    std::fflush(stdout);
    // Spawn child copy inside the exact same LPAC + Job Object with explicit std handle inheritance
    // (parent runs with DETACHED_PROCESS so STARTF_USESTDHANDLES is required for child stdout).
    HANDLE hOut = GetStdHandle(STD_OUTPUT_HANDLE);
    HANDLE hErr = GetStdHandle(STD_ERROR_HANDLE);
    HANDLE hIn = GetStdHandle(STD_INPUT_HANDLE);
    if (hOut && hOut != INVALID_HANDLE_VALUE) SetHandleInformation(hOut, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT);
    if (hErr && hErr != INVALID_HANDLE_VALUE) SetHandleInformation(hErr, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT);

    wchar_t self_path[MAX_PATH]{};
    GetModuleFileNameW(nullptr, self_path, MAX_PATH);
    wchar_t cmd[MAX_PATH + 64]{};
    std::swprintf(cmd, MAX_PATH + 64, L"\"%ls\" %u %u --child", self_path, broker_port, sink_port);
    STARTUPINFOW parent_si{};
    parent_si.cb = sizeof(parent_si);
    GetStartupInfoW(&parent_si);
    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.lpDesktop = parent_si.lpDesktop;
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdOutput = hOut;
    si.hStdError = hErr;
    si.hStdInput = hIn;
    PROCESS_INFORMATION pi{};
    if (CreateProcessW(
            self_path, cmd, nullptr, nullptr, TRUE, DETACHED_PROCESS, nullptr, nullptr, &si, &pi)) {
        WaitForSingleObject(pi.hProcess, 5000);
        DWORD child_ec = 999;
        GetExitCodeProcess(pi.hProcess, &child_ec);
        std::printf("child_exit=%lu\n", child_ec);
        std::fflush(stdout);
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
    } else {
        std::printf("child_spawn_err=%lu\n", GetLastError());
        std::fflush(stdout);
    }

    WSACleanup();
    return 0;
}
