import json
from base64 import urlsafe_b64encode
from pathlib import Path, PureWindowsPath

import pytest

from ai_assistant.config import (
    ConfigurationError,
    Settings,
    load_settings,
    project_database_path,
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
    assert settings.allowlisted_workspace_root == r"D:\AI-Assistant\workspace"
    assert settings.isolated_test_repository == r"D:\AI-Assistant\workspace\demo-project"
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
