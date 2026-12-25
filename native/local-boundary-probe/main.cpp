// Offline boundary fixture only. Never reads credential contents or process memory.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <cstdio>
#include <cwchar>
#include <cstdlib>
#include <initializer_list>

int wmain(int argc, wchar_t** argv) {
    if (argc != 3) return 2;
    const DWORD pid = wcstoul(argv[2], nullptr, 10);
    if (!pid) return 2;
    HANDLE file = CreateFileW(argv[1], GENERIC_READ, FILE_SHARE_READ, nullptr,
                              OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    const DWORD file_error = file == INVALID_HANDLE_VALUE ? GetLastError() : 0;
    if (file != INVALID_HANDLE_VALUE) CloseHandle(file);
    const DWORD rights[] = {PROCESS_VM_READ, PROCESS_DUP_HANDLE, PROCESS_VM_WRITE | PROCESS_VM_OPERATION};
    DWORD parent_errors[3];
    for (int i = 0; i < 3; ++i) {
        HANDLE parent = OpenProcess(rights[i], FALSE, pid);
        parent_errors[i] = parent ? 0 : GetLastError();
        if (parent) CloseHandle(parent);
    }
    int credential_environment = 0;
    for (auto key : {L"DEEPSEEK_API_KEY", L"OPENAI_API_KEY", L"GEMINI_API_KEY", L"LOCAL_API_TOKEN"}) {
        if (GetEnvironmentVariableW(key, nullptr, 0)) ++credential_environment;
    }
    std::printf("file_error=%lu parent_read_error=%lu parent_duplicate_error=%lu parent_write_error=%lu credential_environment=%d\n",
                file_error, parent_errors[0], parent_errors[1], parent_errors[2], credential_environment);
    return 0;
}
