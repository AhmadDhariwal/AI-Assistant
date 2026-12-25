"""Validate startup configuration without opening resources."""

import io
import json
import os
import re
from base64 import b64decode, urlsafe_b64encode
from collections.abc import Mapping
from contextvars import ContextVar
from pathlib import Path, PureWindowsPath
from typing import Annotated, Any, Literal, Self

from dotenv import dotenv_values
from dotenv.parser import parse_stream
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    SettingsError,
)

from ai_assistant.storage.ownership import (
    StorageBoundaryError,
    WindowsFiles,
    check_directory,
    check_file,
)


def _default_project_root() -> PureWindowsPath:
    """Resolve the active checkout dynamically without hardcoding a drive letter."""
    checkout = Path(__file__).absolute().parents[2]
    if (checkout / "pyproject.toml").is_file():
        return PureWindowsPath(str(checkout))
    return PureWindowsPath("D:/AI-Assistant")


PROJECT_ROOT = _default_project_root()
WORKSPACE_ROOT = PROJECT_ROOT / "workspace"
ISOLATED_REPOSITORY = WORKSPACE_ROOT / "demo-project"
_SYSTEM_ROOT_NAMES = frozenset({"windows", "program files", "program files (x86)", "programdata"})


def _valid_portable_workspace(value: str) -> PureWindowsPath | None:
    """Validate an explicit canonical local fixed-drive <root>\\workspace path."""
    if not value or not re.match(r"^[A-Za-z]:\\[^\\]", value):
        return None
    if "/" in value or ".." in value.split("\\"):
        return None
    pure = PureWindowsPath(value)
    if (
        pure.name.casefold() != "workspace"
        or pure.parent == pure
        or pure.parent.parent == pure.parent
    ):
        return None
    parts = pure.parts[1:]  # skip drive anchor
    if any(
        not part
        or part in {".", ".."}
        or part.endswith((" ", "."))
        or part[0] == " "
        or PureWindowsPath(part).is_reserved()
        for part in parts
    ):
        return None
    if parts[0].casefold() in _SYSTEM_ROOT_NAMES:
        return None
    if str(pure) != value:
        return None
    return pure


class ProjectPaths(BaseModel):
    """Canonical validated directory layout derived dynamically from a project checkout."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    project_root: Path
    workspace_root: Path
    isolated_repository: Path
    data_dir: Path
    database_path: Path
    backups_dir: Path
    logs_dir: Path
    artifacts_dir: Path
    vendor_dir: Path
    models_dir: Path
    credentials_dir: Path
    temp_dir: Path


OWNER_TOKEN_MAX_CHARS = 4096
_DOTENV_MAX_BYTES = 65_536
_OPTIONAL_EMPTY_FIELDS = frozenset(
    {
        "openai_api_key",
        "gemini_api_key",
        "deepseek_api_key",
        "tavily_api_key",
        "local_profile",
        "cloud_test_profile",
        "hybrid_profile",
        "allowlisted_workspace_root",
        "isolated_test_repository",
    }
)
_EXPLICIT_SOURCE: ContextVar[bool] = ContextVar("_EXPLICIT_SOURCE", default=False)

LocalModel = Annotated[
    str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*:[a-zA-Z0-9_.-]+$", max_length=128)
]
CloudModel = Annotated[
    str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$", max_length=128)
]
PositiveCount = Annotated[int, Field(strict=True, gt=0)]


class ConfigurationError(Exception):
    """Configuration could not be loaded safely."""


def is_ci_environment() -> bool:
    """Return True when process environment variables indicate a CI runtime."""
    ci_value = os.getenv("CI", "").strip().lower()
    app_env = os.getenv("APP_ENV", "").strip().lower()
    return ci_value not in {"", "0", "false", "no"} or app_env == "ci"


def valid_live_api_key(secret: SecretStr | None) -> bool:
    """Return True if an API key is non-placeholder, bounded, and whitespace/control free."""
    if secret is None:
        return False
    raw = secret.get_secret_value()
    return (
        bool(raw)
        and len(raw) <= 512
        and raw == raw.strip()
        and not any(ch.isspace() or ord(ch) < 32 for ch in raw)
        and raw not in {"fixture-only", "synthetic-fixture-only"}
    )


def valid_tavily_api_key(secret: SecretStr | None) -> bool:
    """Return True if a Tavily key has valid non-placeholder syntax and tvly- prefix."""
    if not valid_live_api_key(secret):
        return False
    assert secret is not None
    raw = secret.get_secret_value()
    return raw.startswith("tvly-") and len(raw) >= 16


def validate_owner_token(token: SecretStr) -> SecretStr:
    value = token.get_secret_value()
    if (
        len(value) > OWNER_TOKEN_MAX_CHARS
        or not re.fullmatch(r"[A-Za-z0-9_-]{43,}", value)
        or len(value) % 4 == 1
    ):
        raise ValueError("Invalid owner credential encoding.")
    decoded = b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    if len(decoded) < 32 or urlsafe_b64encode(decoded).decode().rstrip("=") != value:
        raise ValueError("Invalid owner credential encoding.")
    return token


class LocalProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    model: LocalModel
    artifact_sha256: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    context_tokens: PositiveCount
    input_tokens: PositiveCount
    output_tokens: PositiveCount
    queue_capacity: PositiveCount
    cpu_threads: PositiveCount
    memory_mib: PositiveCount
    timeout_seconds: PositiveCount
    resident_models: Annotated[int, Field(strict=True, ge=1, le=1)] = 1
    concurrent_inferences: Annotated[int, Field(strict=True, ge=1, le=1)] = 1

    @model_validator(mode="after")
    def validate_limits(self) -> Self:
        if "cloud" in self.model.lower():
            raise ValueError("Local model required.")
        if self.input_tokens + self.output_tokens > self.context_tokens:
            raise ValueError("Token limits exceed context.")
        return self


class CloudTestProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    provider: Literal["openai", "gemini", "deepseek"]
    model: CloudModel
    input_tokens: PositiveCount
    output_tokens: PositiveCount
    max_requests: PositiveCount
    max_retries: Annotated[int, Field(strict=True, ge=0, le=2)]
    deadline_seconds: PositiveCount
    spend_cap_micro_usd: Annotated[int, Field(strict=True, gt=0, le=27_000_000)]


class HybridProfile(BaseModel):
    """Explicit ADR-0011 composition, independent of the legacy mode flags."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)
    architecture: Literal["central-isolated-workers-v1"]
    providers: tuple[Literal["direct", "ollama", "openai", "gemini", "deepseek"], ...] = Field(
        min_length=1, max_length=5
    )

    @model_validator(mode="after")
    def unique_providers(self) -> Self:
        if len(self.providers) != len(set(self.providers)):
            raise ValueError("Duplicate hybrid provider.")
        return self


def _safe_path_parts(path: str) -> bool:
    return all(
        re.fullmatch(r"[A-Za-z0-9_. -]+", part)
        and part[0] != " "
        and not part.endswith((" ", "."))
        and not PureWindowsPath(part).is_reserved()
        for part in path.split("/")
    )


_SAFE_MODEL_ERROR_MESSAGES = frozenset(
    {
        "Invalid workspace boundary.",
        "Requested capability is unavailable.",
        "Hybrid coordination requires its exclusive explicit profile.",
        "The desktop IPC probe requires a disposable offline test runtime.",
        "CI accepts offline configuration only.",
        "The in-memory profile is reserved for tests.",
        "Configured provider and model do not match a profile.",
        "Invalid owner credential encoding.",
        "Unsupported SQLite URL.",
        "SQLite file must be inside the service data directory.",
        "Local model required.",
        "Token limits exceed context.",
        "Duplicate hybrid provider.",
        "Expected an integer.",
    }
)
_SECRET_FIELD_NAMES = frozenset(
    {
        "local_api_token",
        "openai_api_key",
        "gemini_api_key",
        "deepseek_api_key",
        "tavily_api_key",
    }
)


def _format_settings_error(exc: ValidationError) -> str:
    """Summarize Pydantic ValidationError using safe field names and fixed messages only."""
    parts: list[str] = []
    for err in exc.errors()[:4]:
        loc_items = [str(item) for item in err.get("loc", ())]
        field_name = ".".join(loc_items).upper()
        raw_msg = str(err.get("msg", "")).removeprefix("Value error, ").strip()
        if raw_msg in _SAFE_MODEL_ERROR_MESSAGES or re.fullmatch(
            r"Requested capability is unavailable \([A-Z0-9_, ]+ must be false\)\.", raw_msg
        ):
            detail = raw_msg
        elif loc_items and loc_items[0] in _SECRET_FIELD_NAMES:
            detail = "missing or invalid credential value."
        elif err.get("type") == "missing":
            detail = "required setting is missing."
        elif err.get("type") in {"bool_parsing", "bool_type"}:
            detail = "expected true or false."
        elif err.get("type") == "literal_error":
            detail = "unsupported value."
        elif err.get("type") == "extra_forbidden":
            detail = "unsupported setting."
        else:
            detail = "invalid value."
        if field_name and re.fullmatch(r"[A-Z0-9_.]{1,64}", field_name):
            parts.append(f"{field_name}: {detail}")
        else:
            parts.append(detail)
    if not parts:
        return "Assistant configuration is missing or invalid."
    return "Invalid configuration: " + "; ".join(parts)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=None,
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
    )

    app_env: Literal["local", "test", "ci"] = "local"
    ci: bool = False
    app_host: Literal["127.0.0.1"] = "127.0.0.1"
    app_port: Literal[8000] = 8000
    app_log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    local_api_token: SecretStr = Field(exclude=True, repr=False)
    openai_api_key: SecretStr | None = Field(default=None, exclude=True, repr=False)
    gemini_api_key: SecretStr | None = Field(default=None, exclude=True, repr=False)
    deepseek_api_key: SecretStr | None = Field(default=None, exclude=True, repr=False)
    tavily_api_key: SecretStr | None = Field(default=None, exclude=True, repr=False)
    default_model_provider: Literal[
        "", "mock", "ollama", "direct", "openai", "gemini", "deepseek"
    ] = ""
    default_model_name: str = ""
    database_url: str = "sqlite:///./data/assistant.db"
    allowlisted_workspace_root: str = str(WORKSPACE_ROOT)
    isolated_test_repository: str = str(ISOLATED_REPOSITORY)
    monthly_budget_usd: Literal[30] = 30
    allow_desktop_actions: bool = False
    allow_local_voice: bool = False
    enable_desktop_ipc_probe: bool = False
    allow_browser_automation: bool = False
    enable_local_inference: bool = False
    enable_unified_chat: bool = False
    hybrid_profile: HybridProfile | None = None
    enable_live_providers: bool = False
    enable_live_chat: bool = False
    allow_cloud_fallback: bool = False
    ui_frontend: Literal["legacy", "angular"] = "angular"
    ollama_endpoint: Literal["http://127.0.0.1:11434/v1"] = "http://127.0.0.1:11434/v1"
    ollama_follow_redirects: bool = False
    ollama_trust_env: bool = False
    local_profile: LocalProfile | None = None
    cloud_test_profile: CloudTestProfile | None = None
    pairing_ttl_seconds: Literal[60] = 60
    browser_session_absolute_ttl_seconds: Literal[3600] = 3600
    browser_session_idle_ttl_seconds: Literal[900] = 900

    def __init__(self, **values: Any) -> None:
        if values.keys() - type(self).model_fields.keys():
            raise ConfigurationError("Unsupported assistant configuration option.")
        if not _EXPLICIT_SOURCE.get() and "ENABLE_LIVE_CHAT" in os.environ:
            try:
                enabled = TypeAdapter(bool).validate_python(os.environ["ENABLE_LIVE_CHAT"])
                if "enable_live_chat" in values and enabled != TypeAdapter(bool).validate_python(
                    values["enable_live_chat"]
                ):
                    raise ConfigurationError("Conflicting cloud authorization sources.")
            except ValidationError:
                raise ConfigurationError("Invalid cloud authorization setting.") from None
        error_message = "Assistant configuration is missing or invalid."
        try:
            super().__init__(_env_file=None, **values)
        except ValidationError as exc:
            error_message = _format_settings_error(exc)
        except SettingsError:
            error_message = "Assistant configuration source could not be loaded."
        else:
            return
        raise ConfigurationError(error_message)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        if _EXPLICIT_SOURCE.get():
            return (init_settings,)
        return init_settings, env_settings

    @field_validator(
        "openai_api_key",
        "gemini_api_key",
        "deepseek_api_key",
        "tavily_api_key",
        mode="before",
    )
    @classmethod
    def normalize_optional_secret(cls, value: object) -> object:
        if value == "":
            return None
        return value

    @field_validator(
        "app_port",
        "monthly_budget_usd",
        "pairing_ttl_seconds",
        "browser_session_absolute_ttl_seconds",
        "browser_session_idle_ttl_seconds",
        mode="before",
    )
    @classmethod
    def parse_env_integer(cls, value: object) -> object:
        if isinstance(value, str) and re.fullmatch(r"[0-9]{1,4}", value):
            return int(value)
        if type(value) is int:
            return value
        raise ValueError("Expected an integer.")

    @field_validator("local_api_token")
    @classmethod
    def validate_token(cls, token: SecretStr) -> SecretStr:
        return validate_owner_token(token)

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        if value in {":memory:", "sqlite:///:memory:"}:
            return value
        if not value.startswith("sqlite:///"):
            raise ValueError("Unsupported SQLite URL.")
        url_path = value.removeprefix("sqlite:///")
        if url_path.startswith("./"):
            tail = url_path[2:]
            in_data = tail.casefold().startswith("data/")
        elif re.match(r"^[A-Za-z]:/", url_path):
            tail = url_path[3:]
            in_data = "data" in tail.casefold().split("/")[:-1]
        else:
            raise ValueError("Unsupported SQLite URL.")
        if not _safe_path_parts(tail) or not in_data:
            raise ValueError("SQLite file must be inside the service data directory.")
        return value

    @model_validator(mode="after")
    def validate_boundary(self) -> Self:
        default_pair = self.allowlisted_workspace_root == str(
            WORKSPACE_ROOT
        ) and self.isolated_test_repository == str(ISOLATED_REPOSITORY)
        if not default_pair:
            ws = _valid_portable_workspace(self.allowlisted_workspace_root)
            if ws is None or self.isolated_test_repository != str(ws / "demo-project"):
                raise ValueError("Invalid workspace boundary.")
        disabled_capabilities = [
            name
            for name, flag in (
                ("ALLOW_DESKTOP_ACTIONS", self.allow_desktop_actions),
                ("ALLOW_LOCAL_VOICE", self.allow_local_voice),
                ("ALLOW_BROWSER_AUTOMATION", self.allow_browser_automation),
                ("ALLOW_CLOUD_FALLBACK", self.allow_cloud_fallback),
                ("OLLAMA_FOLLOW_REDIRECTS", self.ollama_follow_redirects),
                ("OLLAMA_TRUST_ENV", self.ollama_trust_env),
            )
            if flag
        ]
        if disabled_capabilities:
            raise ValueError(
                f"Requested capability is unavailable ({', '.join(disabled_capabilities)} "
                "must be false)."
            )
        profile = self.cloud_test_profile
        hybrid = self.hybrid_profile
        if hybrid is not None and (
            self.enable_local_inference
            or self.enable_live_chat
            or self.enable_live_providers
            or not self.enable_unified_chat
            or self.cloud_test_profile is not None
            or self.local_profile is not None
            or self.default_model_provider
            or self.default_model_name
            or self.database_url in {":memory:", "sqlite:///:memory:"}
            or self.enable_desktop_ipc_probe
            or self.ci
            or self.app_env == "ci"
            or is_ci_environment()
        ):
            raise ValueError("Hybrid coordination requires its exclusive explicit profile.")
        if self.enable_desktop_ipc_probe and (
            self.app_env != "test"
            or self.ci
            or is_ci_environment()
            or self.database_url not in {":memory:", "sqlite:///:memory:"}
            or self.enable_local_inference
            or self.enable_live_providers
            or self.enable_live_chat
            or self.openai_api_key
            or self.gemini_api_key
            or self.deepseek_api_key
            or self.tavily_api_key
        ):
            raise ValueError("The desktop IPC probe requires a disposable offline test runtime.")
        ci_active = (
            self.ci
            or self.app_env == "ci"
            or (
                (self.enable_live_providers or self.enable_live_chat or self.enable_local_inference)
                and is_ci_environment()
            )
        )
        if ci_active and (
            profile is not None
            or self.openai_api_key
            or self.gemini_api_key
            or self.deepseek_api_key
            or self.tavily_api_key
            or self.enable_live_providers
            or self.enable_live_chat
            or self.enable_local_inference
        ):
            raise ValueError("CI accepts offline configuration only.")
        if (
            int(self.enable_live_providers)
            + int(self.enable_live_chat)
            + int(self.enable_local_inference)
        ) > 1:
            raise ValueError("Requested capability is unavailable.")
        if self.enable_local_inference:
            if (
                self.local_profile is None
                or self.default_model_provider not in {"ollama", "direct"}
                or self.default_model_name != self.local_profile.model
                or self.openai_api_key is not None
                or self.gemini_api_key is not None
                or self.deepseek_api_key is not None
                or self.tavily_api_key is not None
                or self.cloud_test_profile is not None
            ):
                raise ValueError("Requested capability is unavailable.")
        if self.enable_live_providers:
            if (
                profile is None
                or self.database_url in {":memory:", "sqlite:///:memory:"}
                or (self.default_model_provider, self.default_model_name)
                != (profile.provider, profile.model)
            ):
                raise ValueError("Requested capability is unavailable.")
            credential = self._cloud_credential(profile.provider)
            if not valid_live_api_key(credential):
                raise ValueError("Requested capability is unavailable.")
        if self.enable_live_chat:
            if (
                self.database_url in {":memory:", "sqlite:///:memory:"}
                or self.default_model_provider != ""
                or self.default_model_name != ""
                or (
                    not valid_live_api_key(self.openai_api_key)
                    and not valid_live_api_key(self.gemini_api_key)
                    and not valid_live_api_key(self.deepseek_api_key)
                )
            ):
                raise ValueError("Requested capability is unavailable.")
        if self.app_env == "local" and self.database_url in {":memory:", "sqlite:///:memory:"}:
            raise ValueError("The in-memory profile is reserved for tests.")
        match self.default_model_provider:
            case "ollama" | "direct":
                valid = self.local_profile is not None and self.default_model_name == (
                    self.local_profile.model
                )
            case "openai" | "gemini" | "deepseek":
                valid = profile is not None and (
                    self.default_model_provider,
                    self.default_model_name,
                ) == (profile.provider, profile.model)
            case _:
                valid = not self.default_model_name
        if not valid:
            raise ValueError("Configured provider and model do not match a profile.")
        return self

    def _cloud_credential(
        self, provider: Literal["openai", "gemini", "deepseek"]
    ) -> SecretStr | None:
        return {
            "openai": self.openai_api_key,
            "gemini": self.gemini_api_key,
            "deepseek": self.deepseek_api_key,
        }.get(provider)

    def protected_credentials(self) -> tuple[SecretStr, ...]:
        return tuple(
            item
            for item in (
                self.local_api_token,
                self.openai_api_key,
                self.gemini_api_key,
                self.deepseek_api_key,
                self.tavily_api_key,
            )
            if item is not None
        )

    def tavily_credential(self) -> SecretStr:
        """Return the validated Tavily API key outside CI only."""
        if (
            self.ci
            or self.app_env == "ci"
            or is_ci_environment()
            or not valid_tavily_api_key(self.tavily_api_key)
        ):
            raise ConfigurationError("Tavily credential is unavailable.")
        assert self.tavily_api_key is not None
        return self.tavily_api_key

    def hybrid_provider(self, provider: str) -> bool:
        return self.hybrid_profile is not None and provider in self.hybrid_profile.providers

    def provider_credential(self, provider: Literal["openai", "gemini", "deepseek"]) -> SecretStr:
        """Return the validated provider credential only for an explicitly enabled live profile."""
        if (
            not self.enable_live_providers
            or self.ci
            or self.app_env == "ci"
            or is_ci_environment()
            or self.cloud_test_profile is None
            or self.cloud_test_profile.provider != provider
        ):
            raise ConfigurationError("Provider credential is unavailable.")
        credential = self._cloud_credential(provider)
        if not valid_live_api_key(credential):
            raise ConfigurationError("Provider credential is unavailable.")
        assert credential is not None
        return credential

    def has_live_chat_provider(self, provider: Literal["openai", "gemini", "deepseek"]) -> bool:
        """Return True when live browser chat is enabled and the provider credential is valid."""
        if (
            not (self.enable_live_chat or self.hybrid_provider(provider))
            or self.enable_live_providers
            or self.ci
            or self.app_env == "ci"
            or is_ci_environment()
            or self.database_url in {":memory:", "sqlite:///:memory:"}
        ):
            return False
        credential = self._cloud_credential(provider)
        return valid_live_api_key(credential)

    def live_chat_credential(self, provider: Literal["openai", "gemini", "deepseek"]) -> SecretStr:
        """Return the validated provider credential only for explicitly enabled live chat."""
        if not self.has_live_chat_provider(provider):
            raise ConfigurationError("Provider credential is unavailable.")
        credential = self._cloud_credential(provider)
        assert credential is not None
        return credential


def load_settings() -> Settings:
    """Load settings from the process environment."""
    return Settings()


def resolve_project_root(explicit: str | Path | None = None) -> Path:
    """Use launcher enrollment or the installed source checkout, never the caller's cwd."""
    checkout = Path(__file__).absolute().parents[2]
    root = (
        Path(explicit)
        if explicit is not None
        else (checkout if (checkout / "pyproject.toml").is_file() else Path(PROJECT_ROOT))
    )
    try:
        if isinstance(explicit, str) and str(root) != explicit.replace("/", "\\"):
            raise StorageBoundaryError("Project root must use its canonical spelling.")
        if root == root.parent:
            raise StorageBoundaryError("Project root must be a checkout directory.")
        check_directory(root)
        files = WindowsFiles()
        if files.drive_type(root.anchor) != 3:  # DRIVE_FIXED
            raise StorageBoundaryError("Project root must be on a fixed drive.")
        with files.pin(root) as handle:
            files.verify_ntfs(handle)
            files.verify_directory_mode(handle)
    except (StorageBoundaryError, OSError):
        raise ConfigurationError("Project root must be a canonical local NTFS directory.") from None
    return root


def resolve_project_paths(
    project_root: str | Path | None = None,
    *,
    database_url: str | None = None,
    credentials_dir: str | Path | None = None,
    models_dir: str | Path | None = None,
    temp_dir: str | Path | None = None,
    verify_filesystem: bool = True,
) -> ProjectPaths:
    """Resolve all portable project, data, backup, artifact, native, and model paths."""
    if verify_filesystem:
        root = resolve_project_root(project_root)
    else:
        checkout = Path(__file__).absolute().parents[2]
        raw = (
            Path(project_root)
            if project_root is not None
            else (checkout if (checkout / "pyproject.toml").is_file() else Path(PROJECT_ROOT))
        )
        if not raw.is_absolute() or raw == raw.parent:
            raise ConfigurationError("Project root must be an absolute checkout directory.")
        root = raw
    data_dir = root / "data"
    db_url = database_url or "sqlite:///./data/assistant.db"
    if db_url in {":memory:", "sqlite:///:memory:"}:
        db_path = data_dir / "assistant.db"
    else:
        db_path = Path(str(project_database_path(PureWindowsPath(str(root)), db_url)))
    workspace_root = root / "workspace"
    resolved_models: Path
    if models_dir is not None:
        resolved_models = Path(models_dir)
        if not resolved_models.is_absolute():
            raise ConfigurationError("Models directory must be an absolute path.")
    else:
        from ai_assistant.llm.ollama_inventory import default_model_store

        resolved_models = default_model_store() or (root / "models")
    resolved_creds = (
        Path(credentials_dir) if credentials_dir is not None else (root / "credentials")
    )
    if not resolved_creds.is_absolute():
        raise ConfigurationError("Credentials directory must be an absolute path.")
    resolved_temp = Path(temp_dir) if temp_dir is not None else (root / ".setup-staging")
    if not resolved_temp.is_absolute():
        raise ConfigurationError("Temporary directory must be an absolute path.")
    return ProjectPaths(
        project_root=root,
        workspace_root=workspace_root,
        isolated_repository=workspace_root / "demo-project",
        data_dir=data_dir,
        database_path=db_path,
        backups_dir=data_dir / "backups",
        logs_dir=root / "logs",
        artifacts_dir=root / "artifacts",
        vendor_dir=root / "vendor",
        models_dir=resolved_models,
        credentials_dir=resolved_creds,
        temp_dir=resolved_temp,
    )


def project_database_path(root: PureWindowsPath, url: str) -> PureWindowsPath:
    """Resolve a structurally validated SQLite URL inside the enrolled data directory."""
    try:
        Settings.validate_database_url(url)
    except ValueError:
        raise ConfigurationError(
            "SQLite file must reside inside the project data directory."
        ) from None
    local_path = url.removeprefix("sqlite:///")
    path = root / local_path[2:] if local_path.startswith("./") else PureWindowsPath(local_path)
    data = root / "data"
    if not root.is_absolute() or path == data or not path.is_relative_to(data):
        raise ConfigurationError("SQLite file must reside inside the project data directory.")
    return path


def read_trusted_dotenv(env_path: Path) -> dict[str, str]:
    """Read and parse an owner-restricted .env file without mutating os.environ."""
    if not isinstance(env_path, Path) or not env_path.is_absolute():
        raise ConfigurationError("Trusted configuration path must be absolute.")
    try:
        check_directory(env_path.parent)
        check_file(env_path)
        if os.name == "nt":
            files = WindowsFiles()
            with files.pin(env_path.parent) as parent_handle:
                files.verify_directory_mode(parent_handle)
                files.verify_protection(parent_handle)
                with files.pin(env_path) as file_handle:
                    files.verify_protection(file_handle)
                    if env_path.stat().st_size > _DOTENV_MAX_BYTES:
                        raise ConfigurationError("Trusted configuration file exceeds size limit.")
                    raw_bytes = env_path.read_bytes()
        else:
            if env_path.stat().st_size > _DOTENV_MAX_BYTES:
                raise ConfigurationError("Trusted configuration file exceeds size limit.")
            raw_bytes = env_path.read_bytes()
    except ConfigurationError:
        raise
    except StorageBoundaryError as exc:
        raise ConfigurationError(f"Trusted configuration failed security checks: {exc}") from None
    except OSError:
        raise ConfigurationError("Trusted configuration file could not be read.") from None

    if len(raw_bytes) > _DOTENV_MAX_BYTES:
        raise ConfigurationError("Trusted configuration file exceeds size limit.") from None
    if b"\x00" in raw_bytes:
        raise ConfigurationError("Trusted configuration file contains NUL bytes.") from None
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        raise ConfigurationError(
            "Trusted configuration uses UTF-8 BOM; save .env as UTF-8 without BOM."
        ) from None
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        raise ConfigurationError("Trusted configuration file is not valid UTF-8.") from None

    seen: set[str] = set()
    allowed_fields = set(Settings.model_fields.keys())
    try:
        for line_no, binding in enumerate(parse_stream(io.StringIO(text)), start=1):
            if binding.error:
                raise ConfigurationError(
                    f"Trusted configuration has malformed syntax at entry {line_no}."
                ) from None
            if binding.key is None:
                continue
            safe_key = (
                binding.key if re.fullmatch(r"[A-Za-z0-9_]{1,64}", binding.key) else "<invalid>"
            )
            if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", binding.key):
                raise ConfigurationError(
                    f"Trusted configuration contains invalid key format: {safe_key}."
                )
            if binding.key.lower() not in allowed_fields:
                raise ConfigurationError(
                    f"Trusted configuration contains unsupported key: {safe_key}."
                )
            if binding.value is None:
                raise ConfigurationError(
                    f"Trusted configuration has missing value for key: {safe_key}."
                )
            if binding.key in seen:
                raise ConfigurationError(
                    f"Trusted configuration contains duplicate key: {safe_key}."
                )
            seen.add(binding.key)
        parsed = dotenv_values(stream=io.StringIO(text), interpolate=False)
    except ConfigurationError:
        raise
    except Exception:
        raise ConfigurationError("Trusted configuration file could not be parsed.") from None

    result: dict[str, str] = {}
    for key, value in parsed.items():
        if key is None or value is None or key.lower() not in allowed_fields:
            raise ConfigurationError("Trusted configuration contains an invalid entry.")
        result[key.lower()] = value
    return result


def load_dotenv_settings(
    env_path: Path,
    *,
    overrides: Mapping[str, Any] | None = None,
    _scope_down_live_chat: bool = False,
) -> Settings:
    """Load Settings explicitly from a verified .env file without mutating os.environ."""
    raw = read_trusted_dotenv(env_path)
    if "ENABLE_LIVE_CHAT" in os.environ:
        try:
            if TypeAdapter(bool).validate_python(os.environ["ENABLE_LIVE_CHAT"]) != TypeAdapter(
                bool
            ).validate_python(raw.get("enable_live_chat", "false")):
                raise ConfigurationError("Conflicting cloud authorization sources.")
        except ValidationError:
            raise ConfigurationError("Invalid cloud authorization setting.") from None
    merged: dict[str, Any] = {
        key: value
        for key, value in raw.items()
        if not (key in _OPTIONAL_EMPTY_FIELDS and value == "")
    }
    if overrides:
        unknown = set(overrides.keys()) - set(Settings.model_fields.keys())
        if unknown:
            raise ConfigurationError("Unsupported assistant configuration option.")
        if "enable_live_chat" in overrides:
            try:
                override_enabled = TypeAdapter(bool).validate_python(overrides["enable_live_chat"])
                raw_enabled = TypeAdapter(bool).validate_python(
                    raw.get("enable_live_chat", "false")
                )
                allow_scope_down = _scope_down_live_chat and override_enabled is False
                if override_enabled != raw_enabled and not allow_scope_down:
                    raise ConfigurationError("Conflicting cloud authorization sources.")
            except ValidationError:
                raise ConfigurationError("Invalid cloud authorization setting.") from None
        merged.update(overrides)
    for json_field in ("local_profile", "cloud_test_profile", "hybrid_profile"):
        candidate = merged.get(json_field)
        if isinstance(candidate, str):
            try:
                merged[json_field] = json.loads(candidate)
            except ValueError:
                raise ConfigurationError(f"Invalid JSON in {json_field.upper()}.") from None
    if is_ci_environment():
        merged["ci"] = True
    token = _EXPLICIT_SOURCE.set(True)
    try:
        return Settings(**merged)
    finally:
        _EXPLICIT_SOURCE.reset(token)


def load_live_qualification_settings(
    env_path: Path,
    *,
    profile: CloudTestProfile,
    database_url: str = "sqlite:///./data/live_qualification.sqlite",
) -> Settings:
    """Load bounded live-qualification settings from a verified .env file."""
    if is_ci_environment():
        raise ConfigurationError("CI accepts offline configuration only.")
    raw = read_trusted_dotenv(env_path)
    overrides: dict[str, Any] = {
        "enable_live_providers": True,
        "cloud_test_profile": profile,
        "default_model_provider": profile.provider,
        "default_model_name": profile.model,
        "database_url": database_url,
    }
    if raw.get("local_api_token", "") == "":
        overrides["local_api_token"] = urlsafe_b64encode(os.urandom(32)).decode("ascii").rstrip("=")
    return load_dotenv_settings(env_path, overrides=overrides)


def load_live_chat_settings(
    env_path: Path,
    *,
    database_url: str = "sqlite:///./data/assistant.db",
    local_api_token: str | None = None,
    app_env: Literal["local", "test"] = "local",
    unified_chat: bool = False,
    ui_frontend: Literal["legacy", "angular"] | None = None,
) -> Settings:
    """Load bounded live browser chat settings from a verified .env file."""
    if is_ci_environment():
        raise ConfigurationError("CI accepts offline configuration only.")
    if database_url in {":memory:", "sqlite:///:memory:"}:
        raise ConfigurationError("Live chat requires a durable file-backed ledger.")
    overrides: dict[str, Any] = {
        "app_env": app_env,
        "enable_unified_chat": unified_chat,
        "enable_live_providers": False,
        "default_model_provider": "",
        "default_model_name": "",
        "cloud_test_profile": None,
        "database_url": database_url,
    }
    if local_api_token is not None:
        overrides["local_api_token"] = local_api_token
    if ui_frontend is not None:
        overrides["ui_frontend"] = ui_frontend
    if not unified_chat:
        # Cloud-only launcher (ap-clp) ignores a dormant HYBRID_PROFILE so the user can
        # switch cleanly between ap-clp and ap-hp without repeatedly editing .env.
        overrides["hybrid_profile"] = None
    settings = load_dotenv_settings(env_path, overrides=overrides)
    if settings.hybrid_profile is not None:
        raise ConfigurationError("Hybrid composition requires the explicit hybrid launcher mode.")
    return settings


def load_hybrid_settings(
    env_path: Path,
    *,
    database_url: str = "sqlite:///./data/assistant.db",
    local_api_token: str | None = None,
    ui_frontend: Literal["legacy", "angular"] | None = None,
) -> Settings:
    """Explicit ADR-0011 composition; scopes down ENABLE_LIVE_CHAT without enabling legacy flags."""
    if is_ci_environment():
        raise ConfigurationError("CI accepts offline configuration only.")
    if database_url in {":memory:", "sqlite:///:memory:"}:
        raise ConfigurationError("Hybrid mode requires a durable file-backed ledger.")
    raw = read_trusted_dotenv(env_path)
    if not raw.get("hybrid_profile"):
        raise ConfigurationError("An explicit hybrid profile (HYBRID_PROFILE) is required.")
    overrides: dict[str, Any] = {
        "enable_unified_chat": True,
        "enable_live_chat": False,
        "database_url": database_url,
    }
    if local_api_token is not None:
        overrides["local_api_token"] = local_api_token
    if ui_frontend is not None:
        overrides["ui_frontend"] = ui_frontend
    settings = load_dotenv_settings(env_path, overrides=overrides, _scope_down_live_chat=True)
    if settings.hybrid_profile is None:
        raise ConfigurationError("An explicit hybrid profile (HYBRID_PROFILE) is required.")
    return settings


def load_local_ollama_settings(
    *,
    profile: LocalProfile,
    database_url: str = "sqlite:///./data/assistant.db",
    local_api_token: str | None = None,
    app_env: Literal["local", "test"] = "local",
    ui_frontend: Literal["legacy", "angular"] | None = None,
) -> Settings:
    """Load strictly local Ollama runtime settings without reading .env or proxy env vars."""
    if is_ci_environment():
        raise ConfigurationError("CI accepts offline configuration only.")
    if app_env == "local" and database_url in {":memory:", "sqlite:///:memory:"}:
        raise ConfigurationError("Local Ollama runtime requires a file-backed database.")
    resolved_token = local_api_token or os.environ.get("LOCAL_API_TOKEN")
    if not resolved_token:
        raise ConfigurationError("Owner credential is missing.")
    values: dict[str, Any] = {
        "app_env": app_env,
        "enable_local_inference": app_env == "test",
        "enable_live_providers": False,
        "enable_live_chat": False,
        "allow_cloud_fallback": False,
        "ollama_follow_redirects": False,
        "ollama_trust_env": False,
        "ollama_endpoint": "http://127.0.0.1:11434/v1",
        "default_model_provider": "ollama",
        "default_model_name": profile.model,
        "local_profile": profile,
        "cloud_test_profile": None,
        "openai_api_key": None,
        "gemini_api_key": None,
        "deepseek_api_key": None,
        "tavily_api_key": None,
        "database_url": database_url,
        "local_api_token": resolved_token,
    }
    if ui_frontend is not None:
        values["ui_frontend"] = ui_frontend
    token = _EXPLICIT_SOURCE.set(True)
    try:
        return Settings(**values)
    finally:
        _EXPLICIT_SOURCE.reset(token)


def load_local_direct_settings(
    *,
    profile: LocalProfile,
    unified_chat: bool = False,
    database_url: str = "sqlite:///./data/assistant.db",
    local_api_token: str | None = None,
    app_env: Literal["local", "test"] = "local",
    ui_frontend: Literal["legacy", "angular"] | None = None,
) -> Settings:
    """Load strictly local controlled direct-worker settings without .env or cloud secrets."""
    if is_ci_environment():
        raise ConfigurationError("CI accepts offline configuration only.")
    if app_env == "local" and database_url in {":memory:", "sqlite:///:memory:"}:
        raise ConfigurationError("Local direct runtime requires a file-backed database.")
    resolved_token = local_api_token or os.environ.get("LOCAL_API_TOKEN")
    if not resolved_token:
        raise ConfigurationError("Owner credential is missing.")
    values: dict[str, Any] = {
        "app_env": app_env,
        "enable_local_inference": False,
        "enable_live_providers": False,
        "enable_live_chat": False,
        "allow_cloud_fallback": False,
        "ollama_follow_redirects": False,
        "ollama_trust_env": False,
        "ollama_endpoint": "http://127.0.0.1:11434/v1",
        "default_model_provider": "direct",
        "enable_unified_chat": unified_chat,
        "default_model_name": profile.model,
        "local_profile": profile,
        "cloud_test_profile": None,
        "openai_api_key": None,
        "gemini_api_key": None,
        "deepseek_api_key": None,
        "tavily_api_key": None,
        "database_url": database_url,
        "local_api_token": resolved_token,
    }
    if ui_frontend is not None:
        values["ui_frontend"] = ui_frontend
    token = _EXPLICIT_SOURCE.set(True)
    try:
        return Settings(**values)
    finally:
        _EXPLICIT_SOURCE.reset(token)


def load_live_research_settings(
    env_path: Path,
    *,
    database_url: str = "sqlite:///./data/assistant.db",
    local_api_token: str | None = None,
    app_env: Literal["local", "test"] = "local",
    ui_frontend: Literal["legacy", "angular"] | None = None,
) -> Settings:
    """Load verified .env for bounded live public research with all LLM live modes disabled."""
    if is_ci_environment():
        raise ConfigurationError("CI accepts offline configuration only.")
    if app_env == "local" and database_url in {":memory:", "sqlite:///:memory:"}:
        raise ConfigurationError("Live research requires a durable file-backed database.")
    overrides: dict[str, Any] = {
        "app_env": app_env,
        "enable_live_providers": False,
        "enable_live_chat": False,
        "enable_local_inference": False,
        "allow_browser_automation": False,
        "default_model_provider": "",
        "default_model_name": "",
        "cloud_test_profile": None,
        "hybrid_profile": None,
        "database_url": database_url,
    }
    if local_api_token is not None:
        overrides["local_api_token"] = local_api_token
    if ui_frontend is not None:
        overrides["ui_frontend"] = ui_frontend
    return load_dotenv_settings(env_path, overrides=overrides)
