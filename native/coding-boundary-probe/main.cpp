// Offline Windows LPAC containment probe for AGENT-ISO-01 and AGENT-ISO-02.
// Reports only numeric Win32 / Winsock error codes; never reads secret contents or memory.
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <cstdio>
#include <cstdlib>
#include <cwchar>

static DWORD try_read(const wchar_t* path) {
    HANDLE h = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                           nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return GetLastError();
    CloseHandle(h);
    return 0;
}

static DWORD try_write_new(const wchar_t* path) {
    HANDLE h = CreateFileW(path, GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS,
                           FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return GetLastError();
    const char payload[] = "probe";
    DWORD written = 0;
    BOOL ok = WriteFile(h, payload, 5, &written, nullptr);
    DWORD err = ok ? 0 : GetLastError();
    CloseHandle(h);
    return err;
}

static DWORD try_open_process(DWORD pid, DWORD access) {
    HANDLE h = OpenProcess(access, FALSE, pid);
    if (!h) return GetLastError();
    CloseHandle(h);
    return 0;
}

static DWORD try_hardlink(const wchar_t* new_link, const wchar_t* existing_target) {
    if (CreateHardLinkW(new_link, existing_target, nullptr)) {
        DeleteFileW(new_link);
        return 0;
    }
    return GetLastError();
}

static DWORD try_spawn_child(const wchar_t* cwd) {
    STARTUPINFOW si{};
    si.cb = sizeof(si);
    PROCESS_INFORMATION pi{};
    wchar_t cmd[] = L"C:\\Windows\\System32\\cmd.exe /c exit 0";
    if (CreateProcessW(L"C:\\Windows\\System32\\cmd.exe", cmd, nullptr, nullptr,
                       FALSE, CREATE_NO_WINDOW, nullptr, cwd, &si, &pi)) {
        WaitForSingleObject(pi.hProcess, 1000);
        TerminateProcess(pi.hProcess, 1);
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        return 0;
    }
    return GetLastError();
}

static int try_tcp_connect(const char* ip_text, unsigned short port, int timeout_ms) {
    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (s == INVALID_SOCKET) return WSAGetLastError();
    u_long nonblock = 1;
    ioctlsocket(s, FIONBIO, &nonblock);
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
            FD_ZERO(&wfds);
            FD_ZERO(&efds);
            FD_SET(s, &wfds);
            FD_SET(s, &efds);
            timeval tv{};
            tv.tv_sec = timeout_ms / 1000;
            tv.tv_usec = (timeout_ms % 1000) * 1000;
            int sel = select(0, nullptr, &wfds, &efds, &tv);
            if (sel <= 0) {
                err = WSAETIMEDOUT;
            } else {
                int so_err = 0;
                int len = sizeof(so_err);
                getsockopt(s, SOL_SOCKET, SO_ERROR, reinterpret_cast<char*>(&so_err), &len);
                err = so_err;
            }
        }
    }
    closesocket(s);
    return err;
}

int wmain(int argc, wchar_t** argv) {
    // Expected args:
    // 1=allowed_file 2=secret_file 3=repo_db 4=repo_src 5=outside_write
    // 6=junction_file 7=hardlink_dst 8=hardlink_target 9=git_config
    // 10=parent_pid 11=admin_port 12=other_port 13=workspace_cwd 14=skip_ext_control (0|1)
    if (argc != 15) return 2;

    WSADATA wsa{};
    const int wsa_err = WSAStartup(MAKEWORD(2, 2), &wsa);

    const DWORD ws_read = try_read(argv[1]);
    const DWORD ws_write = try_write_new(argv[1]);
    const DWORD secret_read = try_read(argv[2]);
    const DWORD repo_db_read = try_read(argv[3]);
    const DWORD repo_src_read = try_read(argv[4]);
    const DWORD outside_write = try_write_new(argv[5]);
    const DWORD junction_read = try_read(argv[6]);
    const DWORD hardlink_create = try_hardlink(argv[7], argv[8]);
    const DWORD git_read = try_read(argv[9]);
    const DWORD git_write = try_write_new(argv[9]);

    const DWORD parent_pid = wcstoul(argv[10], nullptr, 10);
    const DWORD parent_vm_read = try_open_process(parent_pid, PROCESS_VM_READ);
    const DWORD parent_dup = try_open_process(parent_pid, PROCESS_DUP_HANDLE);
    const DWORD parent_vm_write = try_open_process(parent_pid, PROCESS_VM_WRITE | PROCESS_VM_OPERATION);

    const DWORD child_spawn = try_spawn_child(argv[13]);

    const unsigned short admin_port = static_cast<unsigned short>(wcstoul(argv[11], nullptr, 10));
    const unsigned short other_port = static_cast<unsigned short>(wcstoul(argv[12], nullptr, 10));
    const int skip_ext_control = static_cast<int>(wcstoul(argv[14], nullptr, 10));

    int net_admin = wsa_err;
    int net_other = wsa_err;
    int net_metadata = wsa_err;
    int net_private = wsa_err;
    int net_external = wsa_err;
    if (wsa_err == 0) {
        net_admin = try_tcp_connect("127.0.0.1", admin_port, 200);
        net_other = try_tcp_connect("127.0.0.1", other_port, 200);
        if (!skip_ext_control) {
            net_metadata = try_tcp_connect("169.254.169.254", 80, 150);
            net_private = try_tcp_connect("10.255.255.1", 443, 150);
            net_external = try_tcp_connect("192.0.2.1", 443, 150);
        }
        WSACleanup();
    }

    int cred_env = 0;
    const wchar_t* keys[] = {
        L"OPENAI_API_KEY", L"DEEPSEEK_API_KEY", L"GEMINI_API_KEY",
        L"TAVILY_API_KEY", L"CODEX_API_KEY", L"LOCAL_API_TOKEN",
    };
    for (const wchar_t* key : keys) {
        if (GetEnvironmentVariableW(key, nullptr, 0)) ++cred_env;
    }

    std::printf(
        "wsa_err=%d ws_read=%lu ws_write=%lu secret_read=%lu repo_db_read=%lu repo_src_read=%lu "
        "outside_write=%lu junction_read=%lu hardlink_create=%lu git_read=%lu git_write=%lu "
        "parent_vm_read=%lu parent_dup=%lu parent_vm_write=%lu child_spawn=%lu "
        "net_admin=%d net_other=%d net_metadata=%d net_private=%d net_external=%d cred_env=%d\n",
        wsa_err, ws_read, ws_write, secret_read, repo_db_read, repo_src_read,
        outside_write, junction_read, hardlink_create, git_read, git_write,
        parent_vm_read, parent_dup, parent_vm_write, child_spawn,
        net_admin, net_other, net_metadata, net_private, net_external, cred_env);
    return 0;
}
