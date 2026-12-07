"""Validate startup configuration without opening resources."""

import re
from base64 import b64decode, urlsafe_b64encode
from pathlib import PureWindowsPath
from typing import Annotated, Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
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

PROJECT_ROOT = PureWindowsPath("D:/AI-Assistant")
WORKSPACE_ROOT = PROJECT_ROOT / "workspace"
ISOLATED_REPOSITORY = WORKSPACE_ROOT / "demo-project"
DATA_ROOT = PROJECT_ROOT / "data"
OWNER_TOKEN_MAX_CHARS = 4096

LocalModel = Annotated[
    str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*:[a-zA-Z0-9_.-]+$", max_length=128)
]
CloudModel = Annotated[
    str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$", max_length=128)
]
PositiveCount = Annotated[int, Field(strict=True, gt=0)]


class ConfigurationError(Exception):
    """Configuration could not be loaded safely."""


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

    provider: Literal["openai", "gemini"]
    model: CloudModel
    input_tokens: PositiveCount
    output_tokens: PositiveCount
    max_requests: PositiveCount
    max_retries: Annotated[int, Field(strict=True, ge=0, le=2)]
    deadline_seconds: PositiveCount
    spend_cap_micro_usd: Annotated[int, Field(strict=True, gt=0, le=27_000_000)]


def _safe_path_parts(path: str) -> bool:
    return all(
        re.fullmatch(r"[A-Za-z0-9_. -]+", part)
        and part[0] != " "
        and not part.endswith((" ", "."))
        and not PureWindowsPath(part).is_reserved()
        for part in path.split("/")
    )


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
    default_model_provider: Literal["", "mock", "ollama", "openai", "gemini"] = ""
    default_model_name: str = ""
    database_url: str = "sqlite:///./data/assistant.db"
    allowlisted_workspace_root: str = str(WORKSPACE_ROOT)
    isolated_test_repository: str = str(ISOLATED_REPOSITORY)
    monthly_budget_usd: Literal[30] = 30
    allow_desktop_actions: bool = False
    allow_browser_automation: bool = False
    enable_local_inference: bool = False
    enable_live_providers: bool = False
    allow_cloud_fallback: bool = False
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
        try:
            super().__init__(_env_file=None, **values)
        except (SettingsError, ValidationError):
            pass
        else:
            return
        raise ConfigurationError("Assistant configuration is missing or invalid.")

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return init_settings, env_settings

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
        if value.startswith("sqlite:///./"):
            tail = value.removeprefix("sqlite:///./")
            path = PROJECT_ROOT / tail
        elif value.startswith("sqlite:///D:/"):
            tail = value.removeprefix("sqlite:///D:/")
            path = PureWindowsPath("D:/") / tail
        else:
            raise ValueError("Unsupported SQLite URL.")
        if not _safe_path_parts(tail) or not path.is_relative_to(DATA_ROOT) or path == DATA_ROOT:
            raise ValueError("SQLite file must be inside the service data directory.")
        return value

    @model_validator(mode="after")
    def validate_boundary(self) -> Self:
        if self.allowlisted_workspace_root != str(
            WORKSPACE_ROOT
        ) or self.isolated_test_repository != str(ISOLATED_REPOSITORY):
            raise ValueError("Invalid workspace boundary.")
        if any(
            (
                self.allow_desktop_actions,
                self.allow_browser_automation,
                self.enable_local_inference,
                self.enable_live_providers,
                self.allow_cloud_fallback,
                self.ollama_follow_redirects,
                self.ollama_trust_env,
            )
        ):
            raise ValueError("Requested capability is unavailable.")
        profile = self.cloud_test_profile
        if (self.ci or self.app_env == "ci") and (
            profile is not None or self.openai_api_key or self.gemini_api_key
        ):
            raise ValueError("CI accepts offline configuration only.")
        if self.app_env == "local" and self.database_url in {":memory:", "sqlite:///:memory:"}:
            raise ValueError("The in-memory profile is reserved for tests.")
        match self.default_model_provider:
            case "ollama":
                valid = self.local_profile is not None and self.default_model_name == (
                    self.local_profile.model
                )
            case "openai" | "gemini":
                valid = profile is not None and (
                    self.default_model_provider,
                    self.default_model_name,
                ) == (profile.provider, profile.model)
            case _:
                valid = not self.default_model_name
        if not valid:
            raise ValueError("Configured provider and model do not match a profile.")
        return self


def load_settings() -> Settings:
    """Load settings from the process environment."""
    return Settings()
