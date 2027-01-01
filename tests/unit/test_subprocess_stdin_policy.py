"""Enforce explicit stdin= on every subprocess spawn under src/ai_assistant/ (P3-06)."""

from __future__ import annotations

import ast
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[2] / "src" / "ai_assistant"

_SUBPROCESS_FUNCS = frozenset({"run", "Popen", "call", "check_call", "check_output"})
_ASYNCIO_FUNCS = frozenset({"create_subprocess_exec", "create_subprocess_shell"})

# Only calls that genuinely stream input to the child process belong here, with a reason.
_STDIN_PIPE_ALLOWLIST: dict[tuple[str, str], str] = {
    (
        "runtime/policy_verifier.py",
        "Popen",
    ): "Streams verification JSON payload over stdin to --verify-stdin-v1.",
    (
        "computer/windows.py",
        "Popen",
    ): "Hands the helper its one job at the last moment, so nothing happens before that.",
}


def _enclosing_name(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> str:
    cur = node
    while cur in parents:
        cur = parents[cur]
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return cur.name
    return "<module>"


def _is_devnull(expr: ast.expr) -> bool:
    unparsed = ast.unparse(expr)
    return unparsed in {
        "subprocess.DEVNULL",
        "asyncio.subprocess.DEVNULL",
        "DEVNULL",
    }


def _is_pipe(expr: ast.expr) -> bool:
    unparsed = ast.unparse(expr)
    return unparsed in {
        "subprocess.PIPE",
        "asyncio.subprocess.PIPE",
        "PIPE",
    }


def _scan_file(path: Path) -> tuple[list[str], set[tuple[str, str]]]:
    rel = path.relative_to(SRC_ROOT).as_posix()
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=rel)
    parents: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent

    sub_aliases: set[str] = set()
    async_aliases: set[str] = set()
    direct_sub: dict[str, str] = {}
    direct_async: dict[str, str] = {}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "subprocess":
                    sub_aliases.add(alias.asname or "subprocess")
                elif alias.name == "asyncio":
                    async_aliases.add(alias.asname or "asyncio")
        elif isinstance(node, ast.ImportFrom):
            if node.module == "subprocess":
                for alias in node.names:
                    if alias.name in _SUBPROCESS_FUNCS:
                        direct_sub[alias.asname or alias.name] = alias.name
            elif node.module == "asyncio":
                for alias in node.names:
                    if alias.name in _ASYNCIO_FUNCS:
                        direct_async[alias.asname or alias.name] = alias.name

    violations: list[str] = []
    seen_pipe_keys: set[tuple[str, str]] = set()

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func_name: str | None = None
        if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            if node.func.value.id in sub_aliases and node.func.attr in _SUBPROCESS_FUNCS:
                func_name = node.func.attr
            elif node.func.value.id in async_aliases and node.func.attr in _ASYNCIO_FUNCS:
                func_name = node.func.attr
        elif isinstance(node.func, ast.Name):
            func_name = direct_sub.get(node.func.id) or direct_async.get(node.func.id)

        if func_name is None:
            continue

        stdin_kw = next((kw for kw in node.keywords if kw.arg == "stdin"), None)
        if stdin_kw is None:
            violations.append(
                f"{rel}:{node.lineno} ({_enclosing_name(node, parents)}): "
                f"{func_name} missing explicit stdin="
            )
            continue

        if _is_devnull(stdin_kw.value):
            continue

        key = (rel, func_name)
        if _is_pipe(stdin_kw.value) and key in _STDIN_PIPE_ALLOWLIST:
            seen_pipe_keys.add(key)
            continue

        violations.append(
            f"{rel}:{node.lineno} ({_enclosing_name(node, parents)}): "
            f"{func_name} uses non-allowlisted stdin={ast.unparse(stdin_kw.value)}"
        )

    return violations, seen_pipe_keys


def test_all_src_subprocess_calls_declare_explicit_stdin() -> None:
    violations: list[str] = []
    seen_allowlisted: set[tuple[str, str]] = set()

    for py_file in sorted(SRC_ROOT.rglob("*.py")):
        file_violations, file_pipes = _scan_file(py_file)
        violations.extend(file_violations)
        seen_allowlisted.update(file_pipes)

    assert not violations, "Subprocess stdin policy violations:\n" + "\n".join(violations)
    stale = set(_STDIN_PIPE_ALLOWLIST) - seen_allowlisted
    assert not stale, f"Stale entries in _STDIN_PIPE_ALLOWLIST: {sorted(stale)}"
