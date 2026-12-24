import json
from base64 import urlsafe_b64encode
from pathlib import Path, PureWindowsPath

import pytest

from ai_assistant.config import (
    ISOLATED_REPOSITORY,
    WORKSPACE_ROOT,
    ConfigurationError,
    Settings,
    load_hybrid_settings,
    load_live_chat_settings,
    load_settings,
    project_database_path,
    read_trusted_dotenv,
    resolve_project_root,
)

TOKEN = urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
MODEL = "fixture:offline"


@pytest.mark.parametrize("drive", ["C", "D"])
def test_project_database_stays_on_the_enrolled_drive(drive: str) -> None:
    root = PureWindowsPath(f"{drive}:/Checkout With Spaces/AI-Assistant")
    expected = root / "data" / "assistant.db"
    assert project_database_path(root, "sqlite:///./data/assistant.db") == expected
    assert project_database_path(root, f"sqlite:///{expected.as_posix()}") == expected
    other = "C" if drive == "D" else "D"
    for url in (
        f"sqlite:///{other}:/Checkout With Spaces/AI-Assistant/data/assistant.db",
        f"sqlite:///{drive}:/Other Project/data/assistant.db",
        "sqlite:///./data/../assistant.db",
    ):
        with pytest.raises(ConfigurationError):
            project_database_path(root, url)


def test_project_root_rejects_missing_drives_and_invalid_paths(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="canonical local NTFS"):
        resolve_project_root(Path("not-absolute"))
    with pytest.raises(ConfigurationError, match="canonical local NTFS"):
        resolve_project_root(tmp_path / "missing")
    with pytest.raises(ConfigurationError, match="canonical local NTFS"):
        resolve_project_root(f"{tmp_path}\\.")
    absent_drive = next(
        (Path(f"{letter}:/") for letter in "ZYXWVUTSR" if not Path(f"{letter}:/").exists()),
        None,
    )
    if absent_drive is not None:
        with pytest.raises(ConfigurationError, match="canonical local NTFS"):
            resolve_project_root(absent_drive / "Checkout With Spaces")


def test_source_checkout_is_independent_of_working_directory(tmp_path: Path) -> None:
    assert Path.cwd() == tmp_path
    assert resolve_project_root() == Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def synthetic_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LOCAL_API_TOKEN", TOKEN)


def test_defaults() -> None:
    settings = load_settings()
    assert (settings.app_host, settings.app_port) == ("127.0.0.1", 8000)
    assert settings.local_api_token.get_secret_value() == TOKEN
    assert settings.database_url == "sqlite:///./data/assistant.db"
    assert settings.allowlisted_workspace_root == str(WORKSPACE_ROOT)
    assert settings.isolated_test_repository == str(ISOLATED_REPOSITORY)
    assert settings.default_model_provider == ""
    assert not settings.enable_local_inference
    assert not settings.enable_live_providers
    assert not settings.allow_desktop_actions
    assert not settings.allow_local_voice
    assert not settings.allow_browser_automation
    assert not settings.allow_cloud_fallback
    assert settings.ollama_endpoint == "http://127.0.0.1:11434/v1"
    assert (
        settings.pairing_ttl_seconds,
        settings.browser_session_absolute_ttl_seconds,
        settings.browser_session_idle_ttl_seconds,
    ) == (60, 3600, 900)


@pytest.mark.parametrize(
    "value", [None, "", "short", TOKEN + "=", TOKEN + "\n", TOKEN[:-1] + "9", "?" * 43]
)
def test_invalid_token(monkeypatch: pytest.MonkeyPatch, value: str | None) -> None:
    if value is None:
        monkeypatch.delenv("LOCAL_API_TOKEN")
    else:
        monkeypatch.setenv("LOCAL_API_TOKEN", value)
    with pytest.raises(ConfigurationError) as error:
        load_settings()
    assert error.value.__context__ is None
    if value:
        assert value not in str(error.value)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("APP_HOST", "0.0.0.0"),
        ("APP_HOST", "::1"),
        ("APP_PORT", "8001"),
        ("APP_PORT", "8000.0"),
        ("APP_ENV", "production"),
        ("APP_LOG_LEVEL", "TRACE"),
        ("ALLOWLISTED_WORKSPACE_ROOT", r"D:\AI-Assistant\workspace\.."),
        ("ISOLATED_TEST_REPOSITORY", r"D:\AI-Assistant\workspace\other"),
        ("DATABASE_URL", "sqlite:///./data/../assistant.db"),
        ("DATABASE_URL", "sqlite:///./data/db?mode=rw"),
        ("DATABASE_URL", "sqlite:///./data/db#fragment"),
        ("DATABASE_URL", "sqlite:///./data/%2e%2e/db"),
        ("DATABASE_URL", "sqlite:///D:/AI-Assistant/data/NUL.db"),
        ("DATABASE_URL", "sqlite:///D:/AI-Assistant/workspace/db"),
        ("DATABASE_URL", "sqlite:///D:relative.db"),
        ("DATABASE_URL", "sqlite://///host/share/db"),
        ("DATABASE_URL", "postgresql://fixture/db"),
        ("OLLAMA_ENDPOINT", "http://localhost:11434/v1"),
        ("OLLAMA_ENDPOINT", "http://203.0.113.2:11434/v1"),
        ("OLLAMA_ENDPOINT", "http://127.0.0.1:11434/v1/"),
        ("OLLAMA_FOLLOW_REDIRECTS", "true"),
        ("OLLAMA_TRUST_ENV", "true"),
        ("ENABLE_LOCAL_INFERENCE", "true"),
        ("ENABLE_LIVE_PROVIDERS", "true"),
        ("ALLOW_CLOUD_FALLBACK", "true"),
        ("ALLOW_DESKTOP_ACTIONS", "true"),
        ("ALLOW_LOCAL_VOICE", "true"),
        ("ALLOW_BROWSER_AUTOMATION", "true"),
        ("MONTHLY_BUDGET_USD", "31"),
        ("ALLOW_BROWSER_AUTOMATION", "maybe"),
        ("LOCAL_PROFILE", "{unparseable-private-input"),
    ],
)
def test_unsafe_settings(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigurationError) as error:
        load_settings()
    assert error.value.__context__ is None


@pytest.mark.parametrize(
    "url",
    [
        "sqlite:///./data/assistant.db",
        "sqlite:///D:/AI-Assistant/data/archive.db",
        ":memory:",
        "sqlite:///:memory:",
    ],
)
def test_accepted_database_profiles(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", url)
    assert load_settings().database_url == url


def test_api_keys_are_inert_and_secret_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-openai-key")
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-gemini-key")
    settings = load_settings()
    assert not settings.enable_live_providers
    assert settings.default_model_provider == ""
    for diagnostic in (repr(settings), settings.model_dump_json()):
        assert TOKEN not in diagnostic
        assert "synthetic-openai-key" not in diagnostic
        assert "synthetic-gemini-key" not in diagnostic
    monkeypatch.setenv("CI", "true")
    with pytest.raises(ConfigurationError):
        load_settings()


@pytest.mark.parametrize(
    "override",
    [
        {},
        {"model": "fixture:cloud"},
        {"resident_models": 2},
        {"concurrent_inferences": 2},
        {"input_tokens": 1000},
        {"artifact_sha256": "invalid"},
    ],
)
def test_local_profile(monkeypatch: pytest.MonkeyPatch, override: dict[str, object]) -> None:
    profile = {
        "model": MODEL,
        "artifact_sha256": "a" * 64,
        "context_tokens": 24,
        "input_tokens": 16,
        "output_tokens": 8,
        "queue_capacity": 2,
        "cpu_threads": 1,
        "memory_mib": 100,
        "timeout_seconds": 5,
    }
    profile.update(override)
    monkeypatch.setenv("LOCAL_PROFILE", json.dumps(profile))
    monkeypatch.setenv("DEFAULT_MODEL_PROVIDER", "ollama")
    monkeypatch.setenv("DEFAULT_MODEL_NAME", str(profile["model"]))
    if override:
        with pytest.raises(ConfigurationError):
            load_settings()
    else:
        settings = load_settings()
        assert settings.local_profile is not None
        assert settings.local_profile.resident_models == 1
        assert settings.local_profile.concurrent_inferences == 1
        assert not settings.enable_local_inference


def test_cloud_profile_is_inert_and_requires_matching_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "CLOUD_TEST_PROFILE",
        json.dumps(
            {
                "provider": "openai",
                "model": "fixture",
                "input_tokens": 8,
                "output_tokens": 4,
                "max_requests": 1,
                "max_retries": 0,
                "deadline_seconds": 10,
                "spend_cap_micro_usd": 100,
            }
        ),
    )
    monkeypatch.setenv("DEFAULT_MODEL_PROVIDER", "openai")
    monkeypatch.setenv("DEFAULT_MODEL_NAME", "fixture")
    assert not load_settings().enable_live_providers
    monkeypatch.setenv("DEFAULT_MODEL_NAME", "different")
    with pytest.raises(ConfigurationError):
        load_settings()


def _protect_file_owner_only(path: Path) -> None:
    import subprocess
    import sys

    if sys.platform != "win32":
        return
    who = subprocess.run(
        ["whoami", "/user", "/fo", "csv", "/nh"],
        capture_output=True,
        text=True,
        check=True,
    )
    sid = who.stdout.strip().split(",")[1].strip('"')
    subprocess.run(
        ["icacls", str(path), "/inheritance:r", "/grant:r", f"*{sid}:(F)"],
        capture_output=True,
        check=True,
    )


def _protect_dir_owner_only(path: Path) -> None:
    import subprocess
    import sys

    if sys.platform != "win32":
        return
    who = subprocess.run(
        ["whoami", "/user", "/fo", "csv", "/nh"],
        capture_output=True,
        text=True,
        check=True,
    )
    sid = who.stdout.strip().split(",")[1].strip('"')
    subprocess.run(
        ["icacls", str(path), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F"],
        capture_output=True,
        check=True,
    )


def test_dotenv_diagnostics_and_cloud_hybrid_coexistence(tmp_path: Path) -> None:
    from ai_assistant.runtime.doctor import diagnose

    root = tmp_path / "checkout"
    root.mkdir()
    (root / "pyproject.toml").write_text("[project]\nname='ai-assistant'\n", encoding="utf-8")
    _protect_dir_owner_only(root)
    env_file = root / ".env"

    # 1. UTF-8 BOM rejected with specific message
    env_file.write_bytes(b"\xef\xbb\xbfENABLE_LIVE_CHAT=false\n")
    _protect_file_owner_only(env_file)
    with pytest.raises(ConfigurationError, match="UTF-8 BOM"):
        read_trusted_dotenv(env_file)

    # 2. Duplicate key rejected with specific key name and no secret leakage
    secret_sentinel = "sk-synthetic-secret-never-print-987654321"
    env_file.write_text(
        f"OPENAI_API_KEY={secret_sentinel}\nALLOW_LOCAL_VOICE=false\nALLOW_LOCAL_VOICE=true\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError, match="duplicate key: ALLOW_LOCAL_VOICE") as dup_err:
        read_trusted_dotenv(env_file)
    assert secret_sentinel not in str(dup_err.value)

    # 3. Invalid JSON in HYBRID_PROFILE reports HYBRID_PROFILE specifically
    env_file.write_text(
        f"OPENAI_API_KEY={secret_sentinel}\nENABLE_LIVE_CHAT=true\nHYBRID_PROFILE={{broken\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError, match="Invalid JSON in HYBRID_PROFILE") as json_err:
        load_hybrid_settings(env_file, local_api_token=TOKEN)
    assert secret_sentinel not in str(json_err.value)

    # 4. Shared .env with blank workspace paths + ENABLE_LIVE_CHAT=true + HYBRID_PROFILE
    # works cleanly in BOTH ap-clp and ap-hp, while unified_chat=True (non-hybrid) and
    # direct Settings(...) remain strict.
    hp_json = (
        '{"architecture":"central-isolated-workers-v1",'
        '"providers":["direct","ollama","deepseek","openai","gemini"]}'
    )
    env_file.write_text(
        f"OPENAI_API_KEY={secret_sentinel}\n"
        "ALLOWLISTED_WORKSPACE_ROOT=\n"
        "ISOLATED_TEST_REPOSITORY=\n"
        "ALLOW_LOCAL_VOICE=false\n"
        "ALLOW_CLOUD_FALLBACK=false\n"
        "ENABLE_LIVE_CHAT=true\n"
        f"HYBRID_PROFILE={hp_json}\n",
        encoding="utf-8",
    )
    clp = load_live_chat_settings(env_file, local_api_token=TOKEN, ui_frontend="angular")
    assert clp.enable_live_chat is True
    assert clp.hybrid_profile is None
    assert clp.allowlisted_workspace_root == str(WORKSPACE_ROOT)
    assert clp.isolated_test_repository == str(ISOLATED_REPOSITORY)
    assert clp.has_live_chat_provider("openai") is True

    hp = load_hybrid_settings(env_file, local_api_token=TOKEN, ui_frontend="angular")
    assert hp.enable_unified_chat is True
    assert hp.enable_live_chat is False
    assert hp.hybrid_profile is not None
    assert hp.has_live_chat_provider("openai") is True

    with pytest.raises(
        ConfigurationError, match="Hybrid coordination requires its exclusive explicit profile"
    ):
        load_live_chat_settings(env_file, local_api_token=TOKEN, unified_chat=True)

    # 5. Read-only doctor reports both modes ready without printing any secret
    report = diagnose(root, env_file=env_file)
    assert report.healthy is True
    assert report.modes["ap-clp"]["ready"] is True
    assert report.modes["ap-hp"]["ready"] is True
    assert report.modes["ap-hp"]["blocked_local_providers"] == ["direct", "ollama"]
    assert secret_sentinel not in report.model_dump_json()

    # 6. ALLOW_LOCAL_VOICE=true produces specific sanitized error with __context__ is None
    env_file.write_text(
        f"OPENAI_API_KEY={secret_sentinel}\nALLOW_LOCAL_VOICE=true\nENABLE_LIVE_CHAT=true\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError, match="ALLOW_LOCAL_VOICE must be false") as voice_err:
        load_live_chat_settings(env_file, local_api_token=TOKEN)
    assert voice_err.value.__context__ is None
    assert secret_sentinel not in str(voice_err.value)


def test_doctor_unset_hybrid_profile_does_not_fail_cloud_mode(tmp_path: Path) -> None:
    from ai_assistant.runtime.doctor import diagnose

    root = tmp_path.resolve()
    (root / "data").mkdir()
    _protect_file_owner_only(root)
    env_file = root / ".env"
    secret = "sk-synthetic-doctor-cloud-only-1234567890"
    env_file.write_text(
        f"OPENAI_API_KEY={secret}\n"
        "ALLOW_LOCAL_VOICE=false\n"
        "ALLOW_CLOUD_FALLBACK=false\n"
        "ENABLE_LIVE_CHAT=true\n",
        encoding="utf-8",
    )
    _protect_file_owner_only(env_file)

    report = diagnose(root, env_file=env_file)
    assert report.healthy is True
    assert report.modes["ap-clp"]["ready"] is True
    assert report.modes["ap-hp"]["ready"] is False
    assert report.modes["ap-hp"]["configured"] is False
    hp_check = next(c for c in report.checks if c.check == "mode_ap-hp")
    assert hp_check.status == "warn"
    assert secret not in report.model_dump_json()

    # Malformed HYBRID_PROFILE MUST still fail diagnostics.
    env_file.write_text(
        f"OPENAI_API_KEY={secret}\n"
        "ALLOW_LOCAL_VOICE=false\n"
        "ALLOW_CLOUD_FALLBACK=false\n"
        "ENABLE_LIVE_CHAT=true\n"
        "HYBRID_PROFILE={invalid\n",
        encoding="utf-8",
    )
    bad_report = diagnose(root, env_file=env_file)
    assert bad_report.healthy is False
    bad_hp = next(c for c in bad_report.checks if c.check == "mode_ap-hp")
    assert bad_hp.status == "fail"
    assert secret not in bad_report.model_dump_json()


def test_listener_safe_diagnostic_redacts_secrets_and_preserves_env_names() -> None:
    from ai_assistant.api.listener import _safe_diagnostic

    msg = _safe_diagnostic(
        "Invalid key OPENAI_API_KEY sk-abcdefghij1234567890 "
        "tvly-1234567890abcdef BROWSER_SESSION_ABSOLUTE_TTL_SECONDS "
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    )
    assert "OPENAI_API_KEY" in msg
    assert "BROWSER_SESSION_ABSOLUTE_TTL_SECONDS" in msg
    assert "sk-abcdefghij1234567890" not in msg
    assert "tvly-1234567890abcdef" not in msg
    assert "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA" not in msg
