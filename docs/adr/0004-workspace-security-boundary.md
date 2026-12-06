# ADR-0004: Confirmed Workspace Security Boundary and Isolated Test Repository

- **Status:** Accepted (Confirmed by Project Owner)
- **Date:** 2026-12-06

## Context
Before implementing Phase 1 runtime file and Git tools, the assistant requires a strictly bounded local sandbox workspace and an isolated test repository. Because `D:\AI-Assistant\workspace` sits physically inside the `D:\AI-Assistant` source repository directory on Windows, naive relative-path handling, string-prefix checks, reparse points, or Git upward directory discovery could expose the assistant's own source code, `.env` secrets, or `.git` history to runtime tools.

## Decision
The project owner has **confirmed** the following mandatory workspace boundary configuration:

- `ALLOWLISTED_WORKSPACE_ROOT`: `D:\AI-Assistant\workspace`
- `ISOLATED_TEST_REPOSITORY`: `D:\AI-Assistant\workspace\demo-project`

Non-negotiable enforcement rules:
1. **Strict Root Containment:** Initial runtime file-operation tools may access only paths whose canonical resolved target resides strictly inside `ALLOWLISTED_WORKSPACE_ROOT`, verified via hierarchical path containment (`Path.is_relative_to()`), never string prefix comparison.
2. **Source-Repository & Host Isolation:** The `D:\AI-Assistant` source repository (including `AGENTS.md`, `docs/`, `src/`, `pyproject.toml`, `.env`, and `.git/`), the entire `D:` drive, the user profile, Desktop, Documents, and Downloads must never be accessible through initial runtime file tools.
3. **Traversal, UNC, Device & ADS Rejection:** Reject `../`, `..\`, mixed/encoded traversal, Windows drive-relative paths, UNC paths (`\\server\share`, `//server/share`), device/extended-length paths (`\\?\`, `\\.\`), reserved Windows device names, and NTFS Alternate Data Streams (`:stream`).
4. **Symlink, Junction & Reparse-Point Escape Prevention:** Inspect intermediate components and resolve symlinks, NTFS directory junctions, and reparse points canonically; fail closed if any component or resolved target escapes `ALLOWLISTED_WORKSPACE_ROOT` or fails resolution.
5. **Independent Git Repository Isolation:** Treat `D:\AI-Assistant\workspace\demo-project` as an independent Git repository. Git tools must execute only inside `ISOLATED_TEST_REPOSITORY`, confirm the repository top-level matches `ISOLATED_TEST_REPOSITORY`, and set `GIT_CEILING_DIRECTORIES=D:\AI-Assistant\workspace` to block upward discovery of `D:\AI-Assistant\.git`. In the parent `D:\AI-Assistant` repository, `workspace/` is excluded via `.gitignore`.
6. **Owner-Only Expansion:** Future permission expansion requires an explicit owner-authorized configuration change. Model outputs and runtime tools cannot modify or widen allowlisted roots.

## Phase Scope (Phase 1 & Phase 2 Contract)
- **Phase 1:** Enforced by the deterministic policy engine and Windows path guard for all initial file (`list`/`read`) and Git (`status`) tools.
- **Phase 2:** Carried forward as the default file/workspace boundary for any Windows execution or UIA-assisted file workflows unless explicitly expanded by an owner-authorized configuration change and Phase 2 ADR.

## Verification
Mandatory positive and negative security test cases (`SEC-WS-01` through `SEC-WS-12`) are specified in `docs/07_TEST_STRATEGY.md` and must pass in Phase 1 before Phase 1 exit criteria can be met.

## Consequences & Trade-offs
- **Benefits:** Minimizes blast radius against prompt injection and path-escape attacks; protects assistant source code and `.env` credentials; keeps `demo-project` Git state completely decoupled from `D:\AI-Assistant`.
- **Trade-offs:** Any legitimate future project outside `D:\AI-Assistant\workspace` requires an explicit owner configuration update; Windows reparse-point/junction validation requires explicit Windows-aware path checks and tests.
