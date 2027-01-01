# ADR 0017 — Phase 4 remote access from the owner's phone

**Status: ACCEPTED (owner, 2026-12-26), including the listed remaining risks.** Proposed 2026-12-25,
corrected 2026-12-26. Stage 1B amendment (2026-12-26) records the restricted `LocalService`
identity and provisional Stage 1 residual-risk acceptance for controlled Phase 4 development and
synthetic connectivity testing only (reassess before production remote access to sensitive data).
Each new dependency and later stage still needs its own approval.

Host: `DESKTOP-3COFRHD`. Code baseline: `51904b9` (`5cb97b9` on `feature/P4` has the same tree).
Stages, the route permission table, tests and effort are in the
[implementation plan](../phase-4/P4_IMPLEMENTATION_PLAN.md) and are not repeated here.

**Labels.** VERIFIED: read in this repository's code, run in a scratch probe, or stated by the linked
vendor source. ASSUMED: reasoned but not tested here. UNKNOWN: needs the test in
[Unknowns](#unknowns). Text under a "Decision" or "Design" heading is an accepted design, not a claim
that something exists.

## Owner decisions

Recorded and accepted on 2026-12-26.

| Topic | Decision |
| --- | --- |
| Transport | Tailscale Serve. No Funnel. No offline queue. |
| Gateway | Separate process |
| Identity | Passkey plus device key. One phone. |
| Tailscale account | MFA plus device approval. No Tailnet Lock in version 1. The company laptop never joins. |
| ADR-0011 risk | Accepted for Stages 2–4 only |
| Laptop name | `studio` |
| Time limit | 12 hours |

## Context

The laptop stays the only place where work runs. The phone is a limited remote client: Android with
Chrome first. The requirements come from
[docs/03:200-210](../03_ARCHITECTURE.md#L200-L210) and
[ADR-0001:41](0001-modular-monolith-local-first.md#L41).

### Findings about today's code

| # | Finding | Result |
| --- | --- | --- |
| a | A transport ADR is required, and earlier text assumes an outbound relay with offline queueing. | VERIFIED: [ADR-0001:14](0001-modular-monolith-local-first.md#L14), [:29](0001-modular-monolith-local-first.md#L29), [:41](0001-modular-monolith-local-first.md#L41), [:50](0001-modular-monolith-local-first.md#L50) |
| b | The phone may reach only a purpose-built gateway, never the control API or Ollama. | VERIFIED: [docs/03:202](../03_ARCHITECTURE.md#L202) |
| c | The app accepts only its own loopback host and origin, and rejects proxies. | VERIFIED, **corrected**. It rejects only `Forwarded` and `X-Forwarded-Host` ([transport.py:192-195](../../src/ai_assistant/api/transport.py#L192-L195)). `X-Forwarded-For`, `X-Forwarded-Proto` and `Tailscale-User-Login` pass (probe: HTTP 200). The frontend also accepts two development origins on port 4200 ([auth.service.ts:4](../../frontend/src/app/core/auth/auth.service.ts#L4)). |
| d | Most routes do not separate callers by channel. | VERIFIED, **more precise**. Checks exist only for pairing ([auth.py:100-102](../../src/ai_assistant/api/auth.py#L100-L102)), session revoke, chat deletion and its review ([app.py:813](../../src/ai_assistant/api/app.py#L813), [:824](../../src/ai_assistant/api/app.py#L824)), voice ([app.py:878-881](../../src/ai_assistant/api/app.py#L878-L881)) and four account routes ([account_routes.py:39-43](../../src/ai_assistant/api/account_routes.py#L39-L43)). |
| e | ADR-0011 requires the isolated cloud-credential process to be reconsidered before remote exposure. | VERIFIED: it says "reconsider", not "build" ([ADR-0011:68-71](0011-hardened-central-hybrid.md#L68-L71)). |
| f | Remote password guesses could lock the owner out. | VERIFIED, **partly overstated**. Five failures in 300 s block password login globally ([accounts.py:70-78](../../src/ai_assistant/api/accounts.py#L70-L78)). The block is temporary, open sessions continue, and laptop recovery uses a pairing code without this counter ([account_routes.py:64-80](../../src/ai_assistant/api/account_routes.py#L64-L80)). There is a second risk: password hashing holds the vault lock ([account_routes.py:60](../../src/ai_assistant/api/account_routes.py#L60)), so guesses also slow valid sessions. |
| g | The security policy blocks an installable app. | VERIFIED, **corrected**. The manifest is blocked, because `manifest-src` falls back to `default-src 'none'` ([transport.py:33-37](../../src/ai_assistant/api/transport.py#L33-L37)), and no route serves `.webmanifest` ([transport.py:21](../../src/ai_assistant/api/transport.py#L21)). A service worker is not blocked, because `worker-src` falls back to `script-src 'self'` ([MDN worker-src](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Content-Security-Policy/worker-src), read 2026-12-25). |
| h | Voice uses the laptop microphone, not the phone's. | VERIFIED: [capture.py:60](../../src/ai_assistant/voice/capture.py#L60). Speech also plays on the laptop. Page access to a phone microphone is disabled ([transport.py:28](../../src/ai_assistant/api/transport.py#L28)). |

New findings, all VERIFIED:

- **Existing defect, also on the laptop.** `GET /api/v1/approvals` revokes a pending coding approval.
  It retires every live approval it cannot parse
  ([approvals.py:237-240](../../src/ai_assistant/tools/approvals.py#L237-L240),
  [:404-409](../../src/ai_assistant/tools/approvals.py#L404-L409)), and coding approvals use another
  format. Probe: PENDING, then one GET, then REVOKED. The next decision returned 409.
- The coding event stream never rechecks sign-in and has no deadline, cursor or subscriber limit
  ([workflow.py:2583-2612](../../src/ai_assistant/coding/workflow.py#L2583-L2612)). A revoked device
  would keep receiving it. Chat streams do recheck
  ([events.py:268-278](../../src/ai_assistant/api/events.py#L268-L278)).
- Chat consents record the owner but not the device
  ([services.py:476-487](../../src/ai_assistant/api/services.py#L476-L487)).
- Several write routes repeat their effect when retried. The plan lists them.

## Decision

1. **Transport.** Tailscale Serve, HTTPS port 443, private network only. Funnel is prohibited.
2. **Gateway.** A separate Windows service under its own low-privilege account. It holds no API keys
   and has no file access to the database or vault. A Windows filter blocks all network connections it
   tries to open, including to Ollama, the Codex broker and the internet
   ([Network block](#network-block)).
3. **Identity.** Our own device authentication: a passkey plus a non-exportable device key. Tailscale
   identity is an extra check and never replaces it.
4. **Permissions.** Default deny. The core enforces the plan's table; the gateway enforces a copy.
5. **Off switch.** Remote access is off at every start until the owner turns it on at the laptop. It
   ends after 12 hours and is never extended silently.
6. **Offline.** No queue in version 1. If the laptop is asleep or off, the phone shows
   "Laptop offline".

```mermaid
flowchart LR
  subgraph Phone["Android phone"]
    C["Chrome<br/>passkey + device key"]
  end
  subgraph Laptop["Laptop"]
    T["Tailscale Serve<br/>HTTPS 443, private network only"]
    G["Remote gateway<br/>own service account<br/>no keys, no database<br/>no outgoing network"]
    K["Core on 127.0.0.1:8000<br/>all checks and all work"]
    R[("Remote device store")]
    D[("Database, vault, keys")]
    O["Ollama, Codex broker"]
    B["Laptop browser"]
  end
  X["Internet"]
  C -->|"end-to-end encrypted"| T
  T -->|"loopback HTTP"| G
  G -->|"named pipe, listed operations only"| K
  B -->|"unchanged local route"| K
  K --> R
  K --> D
  K --> O
  X -.->|"no public route; Funnel prohibited"| T
```

## Transport

### Options

| | Tailscale Serve | Self-managed WireGuard | Cloudflare Tunnel + Access | Self-hosted relay |
| --- | --- | --- | --- | --- |
| Result | **Chosen** | Fallback only | **Rejected** | **Rejected** |
| Public endpoint | None. Serve is limited to the private network [[1]](#sources). | One UDP port on the home router. | Public hostname. An error in the Access rules exposes the app. | Public server that we must secure. |
| Who can read content | Phone and laptop. TLS ends on the laptop. | Phone and laptop. | Also Cloudflare: visitor and origin use separate TLS connections [[13]](#sources). | Also the server, unless we add our own encryption. |
| Account takeover | Attacker may add a device. Device approval and our own sign-in are the barriers. | No account. | Attacker can change the access rules. | Attacker controls the relay. |
| Carrier-grade NAT | Handled by its relays. | Fails without a reachable address [[12]](#sources), which usually means a paid server. | Works. | Works. |
| Windows service | Yes, with unattended mode [[7]](#sources). | Yes. | Yes. | Extra client to build. |
| Android and streaming | App available. SSE is ASSUMED to work; the test is under Unknowns. | App available. No HTTPS name, so no passkeys without our own domain. | Browser only. | We must build it. |
| Revocation | Remove the device in the console and in our app. | Remove the peer key. | Remove in Access and in our app. | We must build it. |
| Cost | $0 on the Personal plan [[11]](#sources). | $0, or a paid server. | Needs a domain on Cloudflare [[14]](#sources), usually a yearly fee. | Always-on hosting. |
| Upkeep | Client updates and policy. | Keys, router, dynamic DNS. | Domain, connector, rules. | Highest: server patching. |

Cloudflare fails because the operator can read content and the hostname is public. A relay fails on
the paid-infrastructure rule. Headscale has the same problem: it replaces Tailscale's coordination
server with one that we must host and expose.

### Attempts to disprove Tailscale Serve

| Question | Answer |
| --- | --- |
| Does it interfere with the WFP rules or Codex attestation? | **No conflict found in source; live effect UNKNOWN.** In v1.106.7, Tailscale starts its own WFP session only when it receives a default route, which means an exit node ([router_windows.go:179, :336](https://github.com/tailscale/tailscale/blob/v1.106.7/wgengine/router/osrouter/router_windows.go#L336)). That sublayer has weight 0 ([firewall.go:123](https://github.com/tailscale/tailscale/blob/v1.106.7/wf/firewall.go#L123)) and sets no hard permits. Our verifier fails on a foreign hard permit ([Program.cs:1476-1480](../../native/codex-policy-enforcer/Program.cs#L1476-L1480)) or on another sublayer with weight 0xFFFF ([WindowsInspection.cs:567](../../native/policy-verifier/WindowsInspection.cs#L567)). Attestation also runs before each Codex task ([codex_sandbox.py:1268](../../src/ai_assistant/coding/codex_sandbox.py#L1268)), so a conflict would stop Codex, not weaken it. Windows decides between sublayers as described in [[19]](#sources). |
| Does it change DNS or routes? | Yes by default. **Design:** turn off its DNS, turn off subnet routes, and never use an exit node. |
| What headers does Serve send? | VERIFIED in [serve.go:1160-1196](https://github.com/tailscale/tailscale/blob/v1.106.7/ipn/ipnlocal/serve.go#L1160-L1196). It keeps the private-network host name, sets `X-Forwarded-Host/Proto/For`, replaces any incoming `Tailscale-User-*` headers, and marks Funnel traffic with `Tailscale-Funnel-Request`. Today's core rejects such requests. That is correct, and it stays that way. |
| Can other devices reach more than this port? | Yes, unless policy prevents it. The client adds a Windows Firewall rule that allows all inbound traffic to its own address ([router_windows.go:328](https://github.com/tailscale/tailscale/blob/v1.106.7/wgengine/router/osrouter/router_windows.go#L328)). **Design:** one grant only, this phone to this laptop on TCP 443, with device approval on [[4]](#sources). |
| Can local programs reach the gateway? | Yes. Any local program can open a loopback port and forge the headers. They are therefore an extra check only. |
| What if Tailscale or its sign-in account is compromised? | With the sign-in account, the attacker could approve their own device or change policy. MFA protects that account, and device approval stops a device that was only added [[4]](#sources). An added device must still fail our passkey and device-key checks. A compromised control plane is a larger remaining risk, described under [Tailnet Lock](#tailnet-lock-rejected-for-version-1). A malicious client update is not covered, because the client runs with high privilege on the laptop. **Design:** keep updates on [[5]](#sources), since missing security fixes are the larger risk. |
| Is anything public? | Yes. The machine and private-network names appear in public certificate logs [[6]](#sources). **Design:** rename the machine to `studio` first. Changing it later invalidates the passkeys. |
| Could it bypass the gateway port? | In userspace-networking mode, connections go to the same port on loopback [[8]](#sources), which could expose port 8000 if policy allowed it. **Design:** prohibit that mode and check for it at every start. |
| Can Funnel be on by mistake? | Tailscale's pages disagree about its default [[1]](#sources) [[2]](#sources). **Design:** no Funnel grant in policy, the gateway rejects its header, and a status check blocks start-up. |

### Tailnet Lock: rejected for version 1

VERIFIED on Tailscale's page [[3]](#sources): it cannot be enabled together with device approval, it
needs at least two signing nodes, and an Android device cannot be one. We have one laptop and one
Android phone, and the company laptop must never join. It therefore cannot be used. Version 1 uses MFA
plus device approval.

**Remaining risk.** A compromised Tailscale control plane could add a device without us. That device
must still fail our passkey and device-key checks.

**Limit of those checks (ASSUMED, reasoned from the vendor's design).** They stop a false phone. They do
not fully stop a false laptop. Tailscale controls the `ts.net` names and creates the DNS records used
to issue certificates [[6]](#sources). A compromised control plane could therefore point `studio` at
another machine with a valid certificate. The phone would treat that page as our trusted site, and
the page could use the device key and ask for the passkey. We have no version 1 control for this. The
owner should turn remote off if Tailscale reports a control-plane compromise.

### Android

| Topic | Result |
| --- | --- |
| Minimum version | **Android 10**, set by current Chrome [[17]](#sources). Tailscale needs 8.0 [[10]](#sources) and passkeys need 9 [[18]](#sources). The owner's version and model are UNKNOWN. |
| One VPN at a time | VERIFIED: starting another VPN stops the first [[15]](#sources). Remote access cannot run alongside a work, privacy or ad-blocking VPN. |
| Battery limits | Doze restricts background network access, and an app can be exempted [[16]](#sources). Tailscale documents battery drain mainly with exit nodes [[9]](#sources), which this design does not use. The effect on this phone is UNKNOWN. If the VPN is paused, the phone loses live updates; the laptop is unaffected. |
| iPhone | No architecture change for version 1. |

### Checked in Stage 2 (2026-12-26, version 1.106.6)

Read in the source of the installed version, and on this laptop where marked (L).

- Serve **removes** an incoming `Tailscale-Funnel-Request` header, as it does with the identity headers. A
  forged one from the private network therefore never reaches the gateway. The gateway still refuses it.
- Serve chooses its handler by the TLS name and passes the `Host` header on unchanged, so the gateway's
  exact host check is needed.
- (L) MagicDNS and the HTTPS certificates are on. `CorpDNS` and `RouteAll` are off. The Codex digest is
  the same before and after the installation.
- From Tailscale's documentation: `{}` or a policy without `acls` allows everything. (L) `{"acls": []}` denies
  everything: no rule and no other device reaches this laptop.
- (L) The Tailscale adapter is a *Private* network for Windows, and Windows Firewall allows file sharing on
  Private networks. While Shields Up is off, the policy alone keeps port 445 closed.

## Gateway

| | 1. Separate low-privilege process | 2. Second listener inside the core |
| --- | --- | --- |
| If the network-facing code is taken over | Attacker gets the gateway's rights: no keys, no database. | Attacker gets every key and the database. |
| How requests are marked remote | By the pipe they arrive on. | By a listener flag in shared code. |
| Cost | New service, one administrator setup, IPC work. | Smaller change. |
| Result | **Chosen** | Rejected: puts all keys behind the remote parser. |

**Design:**

- **Account.** Originally specified as a Windows virtual service account; **amended in Stage 1B
  (2026-12-26)** to **`NT AUTHORITY\LocalService` with `SERVICE_SID_TYPE_RESTRICTED`** (`ServiceSidType = 3`,
  per-service SID `S-1-5-80-737881787-681405374-4183304525-80416743-1599490188` plus `S-1-5-33`
  `WRITE RESTRICTED`, `SeChangeNotifyPrivilege` only, no password). On real Windows, the earlier
  virtual service account opened default SMB shares (`C$`, `D$`, `ADMIN$`, `Users`, `IPC$`) using
  machine credentials and could create files in `D:\` root. Switching to restricted `LocalService`
  eliminated machine-credential SMB access and unauthorized `D:\` / `LocalService` profile writes
  while keeping the gateway folder ACL, named-pipe DACL, WFP filters, and service DACL strictly
  scoped to the per-service SID (**zero** broadening to other `LocalService` processes). Pipe
  authentication (`winpipe.py`) resolves `LocalService` peers to the per-service SID only when
  `S-1-5-33` and exactly one enabled, non-deny-only `S-1-5-80-<5 parts>` SID are present in both
  `TokenGroups` and `TokenRestrictedSids`. Today only Administrators, SYSTEM and the owner are listed
  on the project and data folders (VERIFIED). The gateway runs from its own folder outside the
  repository.
- **Not a proxy.** The gateway sends typed operations from a fixed list. It cannot forward a URL,
  method or header that the core does not know.
- **Link to the core.** A local named pipe created by the core, following
  [ADR-0007:15-18](0007-windows-interactive-execution-and-local-voice.md#L15-L18): first instance
  only, no remote clients, strict JSON, 64 KiB frames, sequence numbers. The existing pipe code
  ([ipc.py:55-82](../../src/ai_assistant/desktop/ipc.py#L55-L82)) is a starting point but accepts
  only a logon SID today.
- **Why the phone cannot claim to be local.** The core assigns `channel="remote"` because the request
  came through that pipe. No header or field can change it. `Principal` has only `native` and
  `browser` today ([auth.py:22-26](../../src/ai_assistant/api/auth.py#L22-L26)).
- **Why another program cannot pose as the gateway.** Windows allows only the gateway's service
  identity to open the pipe, and the core checks the caller. The gateway checks that the owner's
  account created the pipe. Malware already running as the owner or an administrator is outside this
  boundary. It can read the keys today ([ADR-0011:61-66](0011-hardened-central-hybrid.md#L61-L66)).
- **Who decides.** The core checks the device, session, permission and fresh confirmation. A
  compromised gateway cannot create an approval by itself.
- **Limits (starting values).** 32 KiB request body, 8 KiB headers, 16 connections, 2 streams per
  phone, 60 reads and 10 writes per minute. Emergency Stop has its own allowance, so no other limit
  can block it.
- **Separate lockout.** Remote failures are counted in the remote store. They never touch the owner
  vault counters. The owner password is never accepted from the phone.
- **Off switch.** See [Turning remote on and off](#turning-remote-on-and-off).

### Network block

A low-privilege account does not stop loopback connections. Ollama on port 11434 has no login, so
without a block a compromised gateway could use it.

**Design:**

- One-time setup adds a separate Windows filter (WFP) provider and sublayer. It blocks every outgoing
  connection from the gateway's service account, IPv4 and IPv6, loopback and internet. Windows offers
  the needed layer and a condition on the user account [[23]](#sources) [[24]](#sources).
- The gateway needs no outgoing connection. It answers connections that Tailscale opens and reaches
  the core through the named pipe.
- The core enables Serve only after a self-test: the gateway tries to connect to port 8000, where the
  core is listening, and must be refused.
- **The Codex policy and its digest do not change.** VERIFIED: the digest covers only its own provider,
  sublayer and filters ([Program.cs:1487-1495](../../native/codex-policy-enforcer/Program.cs#L1487-L1495)),
  and its check of other products looks only for hard permits
  ([Program.cs:797-802](../../native/codex-policy-enforcer/Program.cs#L797-L802)). Our filters only
  block, and their sublayer weight stays below `0xFFFC`. A block still applies from a lower sublayer
  unless another product sets a hard permit [[19]](#sources). The live result is UNKNOWN until
  attestation is compared before and after setup in Stage 1.

**Two indirect routes:**

- *Tailscale's local control pipe.* All Windows users can open it
  ([pipe_windows.go:112](https://github.com/tailscale/tailscale/blob/v1.106.7/safesocket/pipe_windows.go#L112)). Changing Serve to point at port 11434
  would avoid the filter. VERIFIED in source: while the owner's profile is active, Tailscale refuses
  other accounts
  ([local.go:4961-4994](https://github.com/tailscale/tailscale/blob/v1.106.7/ipn/ipnlocal/local.go#L4961-L4994)).
  Tailscale plans to change this model, so the test is repeated after each update.
- *Windows services that act for a program*, such as DNS lookup and file sharing. **VERIFIED in
  Stage 1B (2026-12-26):** per-SID WFP blocks all 10 direct TCP probes (including loopback `8000`,
  `11434`, `49871`, TCP `445` v4/v6, external `192.0.2.1:443`/`2001:db8::1:443`, and live reachable
  ephemeral loopback listeners) with `WSAEACCES 10013`, leaving Codex attestation unchanged
  (`6252f5e2...`). Two OS-level indirect transports remain reachable:
  1. **Windows DNS Client (`Dnscache` ALPC):** `example.com` returned `ANSWERED` and synthetic
     `.invalid` lookup reached `Dnscache` (`error 11001`) because `svchost.exe (Dnscache)` executes
     UDP/TCP 53 outside the gateway token's WFP filter.
  2. **Kernel SMB transport (`mrxsmb.sys` PID `4` → local `LanmanServer`):** all 5 default shares
     (`C$`, `D$`, `ADMIN$`, `Users`, `IPC$`), `gateway.json` SMB read, all 10 indirect UNC paths,
     synthetic share, and synthetic SMB checks returned `REACHED 5` (Access Denied, anonymous only,
     zero opened shares). Host audit confirmed zero custom or anonymous shares (`NullSessionShares`
     empty, `NullSessionPipes = {}`, `RestrictNullSessAccess = 1`, `RestrictAnonymousSAM = 1`,
     `EveryoneIncludesAnonymous = 0`).
  **Owner decision (2026-12-26):** provisionally accepted for **controlled Phase 4 development and
  synthetic connectivity testing only**. Both residual risks must be reassessed before production
  remote access to sensitive data. Unrelated Windows services were left unchanged.
  **Stage 2 (2026-12-26) found a third service of this kind:** the WebDAV client (`WebClient`), which any
  account can start and use to send HTTP requests, also to loopback ports. Options and recommendation are in
  [P4_STAGE2.md](../phase-4/P4_STAGE2.md#dns-file-sharing-and-webdav). **Owner decision (2026-12-28):** the
  WebDAV client is turned off and the file sharing limits are in place. The DNS risk and the remaining file
  sharing risk are accepted temporarily, for the Stage 3 and Stage 4 tests with synthetic data only. This no
  longer blocks Stage 3. Reassess before production remote access to sensitive data. **Owner decision (2026-12-29,
  verbatim):** "DNS and file sharing risks stay accepted for Stage 5 tests with invented data only: YES".

### Turning remote on and off

If Serve stayed on while the gateway was stopped, another local program could take the port and show a
page on our trusted phone address. It could also install a service worker that stays on the phone.

**Design:** Serve runs in foreground mode, never with `--bg`. The core starts that command inside a
Windows job that ends it if the core dies, as
[windows_job.py:66](../../src/ai_assistant/runtime/windows_job.py#L66) does today. VERIFIED in source:
Tailscale removes a foreground Serve when its command ends
([local.go:4063](https://github.com/tailscale/tailscale/blob/v1.106.7/ipn/ipnlocal/local.go#L4063)) and discards leftover foreground entries when it loads
its settings
([serve.go:1853-1856](https://github.com/tailscale/tailscale/blob/v1.106.7/ipn/ipnlocal/serve.go#L1853-L1856)).
Background mode would return after a reboot [[25]](#sources).

| Event | Order |
| --- | --- |
| Core start | 1. Remove any leftover Serve setting and confirm none remains. 2. Stop any leftover gateway. 3. Continue starting with remote off. If step 1 cannot be confirmed, remote stays unavailable and the laptop shows a warning. |
| Turn on | 1. Create the pipe. 2. Start the gateway, which takes its port exclusively. 3. Confirm that the port belongs to the gateway service, the pipe is connected and the network self-test passes. 4. Enable Serve. |
| Turn off, 12-hour limit or normal core shutdown | 1. Refuse new remote requests and end sessions. 2. Disable Serve and confirm it. 3. Stop the gateway. If Serve cannot be disabled, the gateway keeps the port and refuses everything, and the laptop shows a warning. |

| Failure | Result | What remains |
| --- | --- | --- |
| Gateway crash | The pipe closes, so the core disables Serve. Target: 2 seconds. It never restarts by itself. | **A short gap in which another local program could take the port.** The core records which program holds it. If it is not the gateway, the core revokes the phone and tells the owner to clear the site's data and pair again. |
| Core crash | Windows ends the Serve command, which removes Serve. The gateway loses the pipe, refuses everything and keeps the port for 30 seconds before stopping. | If the Serve command survived, a gap would start after 30 seconds. The next core start removes it. |
| Core hangs | The gateway misses heartbeats and refuses everything. It also knows the 12-hour end time. | Serve stays on, but the gateway holds the port. |
| Power loss or reboot | The gateway service does not start automatically, and the foreground Serve entry is discarded. | A background Serve setting made by someone else would be active until the core starts and removes it. |

**As built in Stage 2.** An unknown Serve setting found at start is removed, and the owner is told what was
found. Studio also checks Shields Up, Funnel, exit node, subnet routes, userspace networking and the
laptop's name before each start, and watches Serve while it is on. A changed setting turns remote off.

A program running as the owner can change Serve at any time. That is outside the boundary, like the
other cases above.

**Windows permissions.** One administrator setup creates the service, its folder, its network block
and one permission entry. After that, no administrator prompt is needed:

- *Service:* the owner's account gets only `SERVICE_START`, `SERVICE_STOP` and `SERVICE_QUERY_STATUS`
  on this one service [[26]](#sources). It does not get `SERVICE_CHANGE_CONFIG`, which could be used to
  run another program as the service. The gateway folder is writable only by administrators.
- *Serve:* VERIFIED in source: the Windows user whose Tailscale profile is active may change it, and
  administrator rights are needed only to serve a file path or Unix socket
  ([serve.go:112-117](https://github.com/tailscale/tailscale/blob/v1.106.7/ipn/localapi/serve.go#L112-L117)). We serve a loopback address.

### When the 12 hours end

The clock includes time asleep. The core owns it, and a session cannot outlast it.

| Event | Running work | Remote access |
| --- | --- | --- |
| 12 hours end | Work already started continues on the laptop with its own deadline, budget and permissions, as [ADR-0015:23](0015-studio-owner-sessions.md#L23) already says for ended sessions. Approvals stay pending until they expire or are decided at the laptop. | Off. **Remote Emergency Stop ends too.** The laptop's Emergency Stop still works. |
| Core shuts down normally | Active replies and coding runs are cancelled ([services.py:1419-1429](../../src/ai_assistant/api/services.py#L1419-L1429)). | Off until turned on again |
| Core crash or Windows reboot | Nothing runs while the core is down. At the next start, coding work is marked interrupted ([workflow.py:1538-1553](../../src/ai_assistant/coding/workflow.py#L1538-L1553)) and unclear outcomes are marked for review. Planner tasks that were only queued can still start if their deadline has not passed ([tasks.py:813-840](../../src/ai_assistant/domain/tasks.py#L813-L840)). | Off until turned on again |

**Design:**

- The phone cannot start work whose longest run time is more than the time left. Today's limits are 60
  seconds for a coding run and at most 20 minutes for a plan. Remote Emergency Stop then covers
  phone-started work during a normal 12-hour window.
- After a restart, phone-started work that had not begun is cancelled, because remote Emergency Stop is
  off at that point.
- The phone always shows the time left, using the laptop's clock. It warns at 30 and 5 minutes:
  "Remote access and remote Emergency Stop end at 21:40. Running work will continue on the laptop."
- Time is never extended silently or from the phone. Only the owner at the laptop can start a new
  12-hour period, with a clear button press.

**ADR-0011.** The gateway keeps keys away from the network-facing process, but the core still holds
them. A flaw in the core's handling of a remote message could still reach them, so this **does not
fully satisfy** the reconsideration. The owner accepts that remaining risk for Stages 2–4 only, with
strict pipe parsing, the network block and proven file permissions. Before Stage 5, the isolated
cloud-credential process is built, or the owner decides again in a new ADR amendment.

### Stage 5 only for the phone test (2026-12-29)

Amendment. Owner decision, verbatim:

> Stage 5 may be turned on only for the phone test, with invented data and invented keys, in the disposable test
> environment. In the ordinary Studio it stays off, also without any key. The decision about real keys (ADR-0011) is
> still open.

- **Lock.** While the decision about real keys is open, the ordinary Studio works at most at Stage 4, with or without keys, whatever
  `ENABLED_STAGE` says. This is `STAGE_5_LOCKED` in `production()` ([controller.py](../../src/ai_assistant/remote/controller.py)). Only a reviewed
  code change ends it. No request, setting, environment variable or start option does.
- **The core decides.** The gateway may say Stage 5. The core still reports Stage 4 and refuses the 28 operations of Stage 5.
- **Phone test.** Only its disposable process goes past the lock, in memory, with a disposable database and invented keys.
- **Result (2026-12-30).** The phone test passed. Owner decision, verbatim: `Stage 5: "I ACCEPT IT, for the phone test with invented data only. My
  ordinary Studio stays at Stage 4."` The lock stays.
- **Not decided.** This amendment is not the decision that ADR-0011 asks for. Details: [P4_STAGE5.md](../phase-4/P4_STAGE5.md#the-lock).

## Identity, sessions and reconnect

| Option | For | Against | Use |
| --- | --- | --- | --- |
| Passkey | Resists phishing. Needs fingerprint, face or screen lock. | May sync through the owner's Google account. | Sign-in and fresh confirmation |
| Non-exportable device key | Tied to this browser. Never leaves it. | Proves the device, not the person. | Signs every write; detects a synced passkey on another device |
| Existing cookie + CSRF | Built and tested. | A stolen cookie alone would work. | Reused as the session layer, with a new cookie name |

**Design:**

- **Pairing.** The owner signs in at the laptop and requests a one-time code, valid for 60 seconds.
  The phone scans it and creates the passkey and device key. The laptop shows a matching number, and
  the owner confirms there. The first release allows one phone.
- **Storage.** A new sibling file, `<database>.remote.db`. The owner vault is not migrated, which
  avoids the separate backup and migration that [ADR-0015:9](0015-studio-owner-sessions.md#L9)
  requires. Deleting the file removes all remote access.
- **Session.** 30 minutes idle, and never longer than the time left in the 12-hour period. Background
  refreshes do not extend it.
- **Replay (as built in Stage 2).** Each signed request carries a counter and a random value. The counter
  must always rise, so a repeated, reordered or old request is refused. The random value is signed with it.
  The counter is stored, so it also holds after a restart.
- **Fresh confirmation.** A passkey check bound to the exact action, item, version, fingerprint and
  decision. It works once and expires in 60 seconds. Existing approval rules still apply on top
  ([workflow.py:1608-1770](../../src/ai_assistant/coding/workflow.py#L1608-L1770)).
- **Same details, first decision wins.** The phone shows every field the laptop shows. If it cannot,
  it offers no Approve button. The database accepts only the first valid decision.
- **Emergency Stop.** Works with the device key alone, even after the session expires, but not after
  remote access itself ends. Repeating it
  is safe ([control.py:45-113](../../src/ai_assistant/runtime/control.py#L45-L113)).
- **Lost phone.** At the laptop: turn remote off, then revoke the phone. Then remove it in the
  Tailscale console and sign it out of the Google account. If the laptop is out of reach, removing
  the device in the Tailscale console cuts access.
- **Revocation time.** New requests fail at once. Open streams must close within 2 seconds. Chat
  streams already recheck several times a second; the coding stream must be fixed first.
- **Audit events.** Remote on and off, expiry, gateway crash, port taken by another program, pairing started, completed and failed, sign-in, failed
  sign-in, confirmation used and refused, denied operation, revoke, Emergency Stop (since 2026-12-30 with its source: laptop,
  phone or unknown). Failures are
  counted, not stored one row each, because today each throttled attempt adds a row
  ([accounts.py:75-77](../../src/ai_assistant/api/accounts.py#L75-L77)).
- **After reconnect.** Resume from the last event cursor. If the core reports that a resync is
  needed ([events.py:154-163](../../src/ai_assistant/api/events.py#L154-L163)), reload the state.
  Never resend an approval. Retry a message only with its original idempotency key.
- **Phone storage.** App shell and offline page only. No chat text, approvals or API replies. The
  session marker and device key are kept; clearing site data means pairing again.
- **Notifications.** Not in the first stages. Web Push encrypts its content [[21]](#sources), but
  Google (Android) or Apple (iPhone) still sees that a message was sent, when, and its size. Android
  may delay it to save battery. An iPhone would need the app on its Home Screen [[22]](#sources).
  Any later notification says only "Open Studio".

## Threat model

Controls are accepted designs. Test IDs are defined in the
[plan](../phase-4/P4_IMPLEMENTATION_PLAN.md#security-tests).

| Threat | Impact | Control | Test | Remaining risk |
| --- | --- | --- | --- | --- |
| Lost, unlocked phone | Chats can be read; work can be stopped | 30-minute idle limit; passkey for spend, code and approvals; revoke | T01 | Reading until idle or revoked. Someone who knows the screen lock can also approve. |
| Stolen session cookie | Attacker acts as the phone | Every write and stream start signed by the device key; short session | T02 | Reads until expiry if the attacker is also on the private network |
| VPN or its sign-in account taken over | Attacker's device joins the network | MFA, device approval, our own sign-in | T03 | Denial of service; malicious client update |
| Tailscale control plane compromised | A device is added without us, or `studio` points to another machine | An added device must still fail the passkey and device-key checks | T03 | **A false laptop page with a valid certificate.** No version 1 control; Tailnet Lock is not possible here. |
| Malicious device on the network | Scans or attacks the laptop | One grant: phone to laptop, TCP 443 | T04 | A wrong policy edit |
| Malicious local program | Poses as the gateway or phone | Service-only pipe; headers never trusted alone | T05 | Malware running as the owner is outside the boundary |
| Script injection from model or web text | Acts inside the phone page | Current renderer uses no raw HTML ([markdown.util.ts:3](../../frontend/src/app/core/utils/markdown.util.ts#L3)); strict CSP; passkey for risky actions | T06 | A successful script could read visible chats and make ALLOWED writes |
| Cross-site request | Unwanted action | SameSite cookie, exact origin, CSRF value, signed writes | T07 | Low |
| Replay | Repeats an action | Nonce and counter on writes; single-use confirmations; idempotency keys | T08 | Low after the retry fixes |
| Double approval | Runs twice, or conflicting decisions | One database compare-and-swap; first decision wins | T09 | None known |
| DNS rebinding | A website reaches the gateway | Exact host and origin | T10 | Low |
| Gateway taken over | Sees remote traffic; can change what the phone shows; could use Ollama, which has no login | No keys or database; network block; core checks everything; confirmation bound to the core's own fingerprint | T11, T16 | **Can mislead the owner about what is being approved.** VERIFIED Stage 1B (2026-12-26): direct files, writes, and all 10 direct TCP probes blocked; residual `Dnscache` DNS lookup (`ANSWERED`) and anonymous kernel SMB (`REACHED 5`, zero shares opened) are provisionally accepted for Phase 4 dev/synthetic testing only and must be reassessed before production remote access to sensitive data. |
| Serve on without the gateway | Another local program shows a page on our trusted address and may leave a service worker | Foreground Serve; fixed on and off order; exclusive port; clean-up at start | T15 | Up to about 2 seconds after a gateway crash |
| Time limit ends during work | Remote Emergency Stop is lost while work runs | Time left shown; warnings; no phone start that could outlast the period | T17 | Work started at the laptop continues; stop it at the laptop |
| Owner lockout | Owner cannot sign in | Separate counters; no password on the phone; laptop recovery | T12 | Another local program can still trigger the 5-minute block. The gateway cannot, because of its network block. |
| Funnel on by mistake | Gateway becomes public | No policy grant; header rejected; start-up check | T13 | Sign-in page briefly visible; still needs the passkey |
| Laptop theft | Attacker has all data | Outside remote access: disk encryption, Windows sign-in. Remote is off after restart. | T14 | Disk encryption state on this laptop was not checked (UNKNOWN) |

## Changes to accepted decisions

In effect since acceptance on 2026-12-26. Each original file has a short dated note.

| Text | Change |
| --- | --- |
| [ADR-0001:14](0001-modular-monolith-local-first.md#L14), [:29](0001-modular-monolith-local-first.md#L29), [:41](0001-modular-monolith-local-first.md#L41) | Hosted Remote Relay replaced by Tailscale Serve and a local gateway. Device identity, short credentials, replay protection, revocation and "PWA before native" stay. |
| [ADR-0001:11](0001-modular-monolith-local-first.md#L11), [:50](0001-modular-monolith-local-first.md#L50), [PRD:13](../01_PRD.md#L13) | Offline queueing deferred; not in version 1. |
| [ADR-0001:14](0001-modular-monolith-local-first.md#L14), [:55](0001-modular-monolith-local-first.md#L55) | "One application process" gains one exception: the gateway. No Docker, Redis or PostgreSQL. |
| [ADR-0001:34](0001-modular-monolith-local-first.md#L34) | Core stays on `127.0.0.1` in Phase 4 too. |
| [ADR-0011:68-71](0011-hardened-central-hybrid.md#L68-L71) | Reconsidered as described above. Must be decided again before Stage 5 works with real keys ([amendment](#stage-5-only-for-the-phone-test-2026-12-29)). |
| [ADR-0015:15](0015-studio-owner-sessions.md#L15), [:25](0015-studio-owner-sessions.md#L25) | Owner sign-in stays loopback only and is never proxied. A separate remote sign-in is added. |

## Cost and rollback

Expected new cost: $0. The $27 ceiling and $3 reserve do not change. Tailscale's free plan is for
personal use; if its terms change, remote access is turned off rather than paid for without approval.

The gateway and its network block need a one-time administrator setup. The passkey check would make `cryptography` a
direct dependency; it is already in the lock file through another package
([uv.lock:277](../../uv.lock#L277)). Both need owner approval in their stage.

Rollback, in order: turn remote off; `tailscale serve reset`; remove the gateway service, its network
block and folder;
delete the remote device file; uninstall Tailscale; confirm Codex attestation passes. The main
database, vault and laptop sign-in need no rollback.

## Unknowns

| Unknown | Smallest safe test | Stage |
| --- | --- | --- |
| Android version and model | Settings, About phone | Before 2 |
| Effect of Tailscale on live Codex attestation | Run the read-only policy check before install, after install, and after connecting | 2 |
| Whether the gateway account can read any secret file | **VERIFIED Stage 1B (2026-12-26):** all 7 direct protected paths, `installed_write`, `write_restriction_checks`, and synthetic canary direct checks returned `denied`; all 10 indirect SMB paths and synthetic SMB checks returned `REACHED 5` (Access Denied, anonymous only). | 1 (done) |
| Whether the network block works for this account on loopback, and leaves Codex attestation unchanged | **VERIFIED Stage 1B (2026-12-26):** all 10 direct TCP probes (incl. live reachable ephemeral loopback listeners and TCP `445` v4/v6) returned `blocked` (`10013`); Codex digest unchanged (`6252f5e2...`). | 1 (done) |
| Whether Windows DNS or file sharing can bypass the block | **VERIFIED Stage 1B (2026-12-26):** `Dnscache` DNS (`ANSWERED`) and kernel SMB `mrxsmb.sys` (`REACHED 5`, zero shares opened, zero anonymous host shares) remain reachable as OS-level transports. Provisionally accepted for Phase 4 dev/synthetic testing only; reassess before production remote access to sensitive data. | 1 (done) |
| Whether foreground Serve disappears after a forced core stop and a power cut | End the core process; later hold the power button; check the Serve status each time | 2 |
| Whether Python runs well as this kind of service | **VERIFIED Stage 1B (2026-12-26):** CPython 3.12.16 gateway ran cleanly under `NT AUTHORITY\LocalService` + `SERVICE_SID_TYPE_RESTRICTED` across enable/disable, UI, crash, shutdown, restart, and expiry checks (`owner-lifecycle.json`). | 1 (done) |
| Streaming through Serve on mobile data | One 10-minute test stream | 2 |
| Battery use and background disconnects | One day with the phone's default setting, one day unrestricted | 2 |
| Behaviour after laptop sleep | Sleep, wake, measure time to reconnect | 2 |
| Another VPN on the phone | Ask the owner | Before 2 |
| Installed app with per-app VPN | Test only if per-app VPN is wanted | 6 |
| Carrier-grade NAT at home | Only matters for WireGuard: compare the router's address with the public one | Only if needed |

## Sources

Sources 1–22 were read on 2026-12-25 and 23–26 on 2026-12-26. The date shown is the vendor's own "validated" or "updated" date. "n/d" means
the page shows none.

1. [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve), 2026-01-20
2. [Tailscale Funnel](https://tailscale.com/docs/features/tailscale-funnel), 2026-01-20
3. [Tailnet Lock](https://tailscale.com/docs/features/tailnet-lock), 2025-12-02
4. [Device approval](https://tailscale.com/docs/features/access-control/device-management/device-approval), 2026-01-05
5. [Client updates](https://tailscale.com/docs/features/client/update), 2025-12-04
6. [HTTPS certificates](https://tailscale.com/docs/how-to/set-up-https-certificates), 2025-12-10
7. [Unattended mode](https://tailscale.com/docs/how-to/run-unattended), 2026-09-25
8. [Other VPNs](https://tailscale.com/docs/reference/faq/other-vpns), 2026-01-12
9. [Mobile battery drain](https://tailscale.com/docs/reference/troubleshooting/mobile/battery-drains), 2026-03-20
10. [Tailscale on Android](https://tailscale.com/docs/install/android), 2026-01-05
11. [Tailscale pricing](https://tailscale.com/pricing), n/d
12. [WireGuard quick start](https://www.wireguard.com/quickstart/), n/d
13. [Cloudflare SSL/TLS concepts](https://developers.cloudflare.com/ssl/concepts/), 2026-04-17
14. [Cloudflare Access for a self-hosted app](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/), 2026-12-09
15. [Android VpnService](https://developer.android.com/reference/android/net/VpnService), 2026-12-17
16. [Android Doze and App Standby](https://developer.android.com/training/monitoring-device-state/doze-standby), 2026-10-22
17. [Chrome system requirements](https://support.google.com/chrome/a/answer/7100626), n/d
18. [Passkey support](https://developers.google.com/identity/passkeys/supported-environments), 2025-05-19
19. [Windows filter arbitration](https://learn.microsoft.com/en-us/windows/win32/fwp/filter-arbitration), 2018-05-31
20. [Windows service accounts](https://learn.microsoft.com/en-us/windows-server/identity/ad-ds/manage/understand-service-accounts), 2026-09-14
21. [RFC 8291, Web Push encryption](https://www.rfc-editor.org/rfc/rfc8291.txt), 2017-11
22. [Web Push on iPhone](https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/), n/d
23. [Windows filtering layers](https://learn.microsoft.com/en-us/windows/win32/fwp/management-filtering-layer-identifiers-), 2024-05-02
24. [Windows filtering conditions](https://learn.microsoft.com/en-us/windows/win32/fwp/filtering-condition-identifiers-), 2024-05-02
25. [Tailscale serve command](https://tailscale.com/docs/reference/tailscale-cli/serve), 2026-01-26
26. [Windows service access rights](https://learn.microsoft.com/en-us/windows/win32/services/service-security-and-access-rights), 2018-05-31
