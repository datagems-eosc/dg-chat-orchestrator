import os
from dataclasses import dataclass
from functools import lru_cache

# Answer modes the service knows. Only "mock" is implemented so far.
ANSWER_MODES = ("mock",)


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_bool(name: str, default: bool) -> bool:
    value = _env(name)
    if not value:
        return default
    return value.lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    base_url: str
    log_level: str
    log_json: bool

    answer_mode: str

    scayle_base_url: str
    scayle_username: str
    scayle_password: str
    scayle_verify_ssl: bool
    scayle_timeout: float
    agent_model: str

    dmm_base_url: str
    dmm_verify_ssl: bool
    dmm_timeout: float
    dmm_profile_format: str | None

    enable_auth: bool
    oidc_issuer: str
    oidc_audience: str | None
    oidc_verify_ssl: bool

    def __post_init__(self) -> None:
        if self.answer_mode not in ANSWER_MODES:
            raise ValueError(f"ANSWER_MODE must be one of {ANSWER_MODES}, not {self.answer_mode!r}")

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            base_url=_env("BASE_URL"),
            log_level=_env("LOG_LEVEL", "INFO").upper(),
            log_json=_env_bool("LOG_JSON", False),
            answer_mode=_env("ANSWER_MODE", "mock").lower(),
            scayle_base_url=_env("SCAYLE_BASE_URL", "https://chat.scayle.es/api"),
            scayle_username=_env("SCAYLE_USERNAME"),
            scayle_password=_env("SCAYLE_PASSWORD"),
            scayle_verify_ssl=_env_bool("SCAYLE_VERIFY_SSL", True),
            scayle_timeout=float(_env("SCAYLE_TIMEOUT", "60")),
            agent_model=_env("AGENT_MODEL", "qwen3.8-flash-next"),
            dmm_base_url=_env("DMM_BASE_URL", "https://datagems-dev.scayle.es/dmm"),
            dmm_verify_ssl=_env_bool("DMM_VERIFY_SSL", True),
            dmm_timeout=float(_env("DMM_TIMEOUT", "30")),
            # Empty asks DMM for the raw MoMa graph
            dmm_profile_format=os.environ.get("DMM_PROFILE_FORMAT", "croissant").strip() or None,
            enable_auth=_env_bool("ENABLE_AUTH", False),
            oidc_issuer=_env("OIDC_ISSUER", "https://datagems-dev.scayle.es/oauth/realms/dev"),
            # Set to an empty string to skip the audience check
            oidc_audience=os.environ.get("OIDC_AUDIENCE", "dg-chat-orchestrator").strip() or None,
            oidc_verify_ssl=_env_bool("OIDC_VERIFY_SSL", True),
        )


@lru_cache
def get_settings() -> Settings:
    return Settings.from_env()
