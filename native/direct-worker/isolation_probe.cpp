// Qualification-only helper: fixed loopback TCP/UDP probes, never production inference.
#include <winsock2.h>
#include <ws2tcpip.h>
#include <cstdio>
#include <cstdlib>

int main(int argc, char **argv) {
    if (argc != 5)
        return 2;
    WSADATA data;
    int start = WSAStartup(MAKEWORD(2, 2), &data);
    if (start) {
        printf("startup=%d\n", start);
        return 2;
    }
    int permitted = 0, denied = 0;
    for (int i = 0; i < 4; i++) {
        int port = atoi(argv[i + 1]);
        if (port < 1024 || port > 65535)
            return 2;
        bool v6 = i % 2;
        bool udp = i >= 2;
        SOCKET s = socket(v6 ? AF_INET6 : AF_INET, udp ? SOCK_DGRAM : SOCK_STREAM,
                          udp ? IPPROTO_UDP : IPPROTO_TCP);
        if (s == INVALID_SOCKET) {
            int error = WSAGetLastError();
            if (error == WSAEACCES)
                denied++;
            else {
                printf("socket_%d=%d\n", i, error);
                return 2;
            }
            continue;
        }
        sockaddr_storage store = {};
        int size;
        if (v6) {
            auto *a = (sockaddr_in6 *)&store;
            a->sin6_family = AF_INET6;
            a->sin6_port = htons((u_short)port);
            a->sin6_addr = in6addr_loopback;
            size = sizeof(*a);
        } else {
            auto *a = (sockaddr_in *)&store;
            a->sin_family = AF_INET;
            a->sin_port = htons((u_short)port);
            a->sin_addr.s_addr = htonl(INADDR_LOOPBACK);
            size = sizeof(*a);
        }
        int rc = connect(s, (sockaddr *)&store, size);
        if (!rc)
            rc = send(s, "qualification-control", 21, 0) == 21 ? 0 : SOCKET_ERROR;
        if (!rc)
            permitted++;
        else if (WSAGetLastError() == WSAEACCES)
            denied++;
        else {
            int error = WSAGetLastError();
            closesocket(s);
            printf("connect_%d=%d\n", i, error);
            return 2;
        }
        closesocket(s);
    }
    WSACleanup();
    printf("permitted=%d denied=%d\n", permitted, denied);
    return denied == 4 ? 0 : permitted == 4 ? 3 : 2;
}
