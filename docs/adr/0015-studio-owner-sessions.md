# ADR 0015 — Studio owner and loopback sessions

Accepted for P3-UX-04 after P3-04C. Revises ADR 0014's browser authentication decision.

**Amended by [ADR-0017](0017-phase4-remote-access.md), 2026-12-26:** owner sign-in stays loopback only and is never proxied. A separate remote sign-in for one phone is added in Phase 4 Stage 2, with its own store and its own failure counters.

## Trust and storage

Keep the launcher-generated native capability process-local. A fresh single-use pairing code proves control of the native launcher for initial enrollment or explicit recovery. Consume the code even on an enrollment state mismatch. The managed launcher issues codes only on request. Existing native and legacy paired clients retain their channel and TTL rules. Anyone with control of the owner terminal can request a code. Lock Windows when unattended.

Each durable application database has a separate sibling `<database>.owner.db` on the same protected NTFS path. Reuse directory and file pinning, ACL checks, single-link validation and exclusive ownership. An in-memory fixture gets an in-memory vault. Keep authentication records separate from application migrations, exports, conversation history and ledger restores. The vault starts at schema version one by construction. A future schema change needs its own migration and verified backup. Do not restore old session rows from backup. Rolling back this release requires invalidating all sessions first.

Passwords of 15–256 characters use PBKDF2-HMAC-SHA256 with 600,000 iterations, a random 128-bit salt and constant-time comparison. See [OWASP password storage guidance](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html#pbkdf2). This uses the Python standard library and requires no additional distribution. Serialize verification. Five failed password checks in a rolling five minutes block further checks until the window clears. Failures survive restarts. Audit rows contain timestamps, event names and numeric device identifiers only. Pairing retains independent issuance and exchange limits. No password hint, reset link, PIN or Windows Hello is available.

## Browser protocol

Only the canonical 127.0.0.1 owner UI can use these endpoints. Retain Host checks, no forwarded hosts, exact Origin on writes, same-origin Fetch Metadata, custom client marker, JSON body limits, denied preflights, strict CSP and no-store. Do not proxy account access through the development frontend.

The browser gets a random 256-bit Secure, HttpOnly, SameSite=Strict, host-only cookie at path /. Chromium accepts Secure on the trustworthy HTTP loopback origin tested here. HTTP does not provide TLS or server identity. Cookies are shared across ports. Bind each cookie to an independent random anti-CSRF value in origin-scoped localStorage, sent as X-Studio-CSRF. Neither value alone grants API access. Store only a digest of the fixed-length pair on the server. No browser bearer token is persisted. A hostile process controlling port 8000 or the owner OS account is outside this local trust boundary. Start the trusted launcher before entering credentials.

Normal sessions have an eight-hour idle deadline and 24-hour absolute deadline. Remembered sessions have a fixed seven-day maximum. GET, SSE and passive session checks never extend deadlines. Writes and throttled trusted keyboard or pointer activity refresh normal idle time. Negative browser epochs identify durable device rows independently of positive legacy epochs. Sign-out invalidates that device. Password rotation, recovery and revoke-all invalidate every device, pending pairing code and legacy browser session. Native launcher access remains available for recovery.

## Execution and rollback

Expired or revoked sessions lose API access and streams at the next authorization check. The UI checks periodically while open. Already accepted work retains its original permissions, deadlines, budget and cancellation rules. Pending approvals stay pending until separately authorized, revoked or expired. Sign-out neither approves work nor acts as Emergency Stop. Use Emergency Stop before leaving if work must halt. Destination consent, single-use execution and apply approvals, attestation and commissioning remain independent.

No listener, remote access, automatic fallback, persistent shell profile edits or new dependency is introduced. See the [acceptance record](../frontend/P3_UX_04_ACCEPTANCE.md) for operating instructions.
