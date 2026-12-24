import os
import tempfile
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

CDD_SEARCH_MODES = ("sparse", "dense", "hybrid")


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

    # The Gateway API, where the caller's dataset context grants are read
    # (e.g. https://datagems-dev.scayle.es/gw). Required when authentication is on.
    gateway_api_url: str = ""
    gateway_verify_ssl: bool = True
    gateway_timeout: float = 15.0

    data_root: str = "/s3"
    table_work_dir: str = str(Path(tempfile.gettempdir()) / "dg-chat-orchestrator-tables")
    max_table_file_mb: int = 300
    # The PostgreSQL databases datasets live in, reached with a read-only user
    database_user: str | None = None
    database_password: str | None = field(default=None, repr=False)
    duckdb_extension_dir: str | None = None

    # text_qa searches cross-dataset discovery (CDD) for its question
    cdd_base_url: str = ""
    cdd_verify_ssl: bool = True
    cdd_timeout: float = 30.0
    cdd_search_mode: str = "sparse"
    cdd_top_k: int = 10

    # In-dataset discovery (IDD): questions on the ERA5-Land dataset alone go to its
    # weather agent (GET /explore). Empty: every question goes to the agent.
    idd_base_url: str = ""
    idd_verify_ssl: bool = True
    idd_timeout: float = 180.0
    # The database a profile must name for the dataset to count as ERA5-Land
    era5land_database: str = "ds_era5_land"

    agent_max_steps: int = 8
    agent_time_budget: float = 180.0
    agent_max_tokens: int = 4096
    # False: tabular_qa asks the model to write SQL without reasoning (Qwen enable_thinking)
    tabular_qa_thinking: bool = False

    def __post_init__(self) -> None:
        if self.cdd_search_mode not in CDD_SEARCH_MODES:
            raise ValueError(
                f"CDD_SEARCH_MODE must be one of {CDD_SEARCH_MODES}, not {self.cdd_search_mode!r}"
            )
        if not 1 <= self.cdd_top_k <= 100:
            raise ValueError(f"CDD_TOP_K must be between 1 and 100, not {self.cdd_top_k}")

    def missing(self) -> list[str]:
        """The settings the service cannot run without, when they are empty."""
        required = {"DMM_BASE_URL": self.dmm_base_url, "CDD_BASE_URL": self.cdd_base_url}
        if self.enable_auth:
            required["OIDC_ISSUER"] = self.oidc_issuer
            required["GATEWAY_API_URL"] = self.gateway_api_url
        return [name for name, value in required.items() if not value]

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            base_url=_env("BASE_URL"),
            log_level=_env("LOG_LEVEL", "INFO").upper(),
            log_json=_env_bool("LOG_JSON", False),
            scayle_base_url=_env("SCAYLE_BASE_URL", "https://chat.scayle.es/api"),
            scayle_username=_env("SCAYLE_USERNAME"),
            scayle_password=_env("SCAYLE_PASSWORD"),
            scayle_verify_ssl=_env_bool("SCAYLE_VERIFY_SSL", True),
            scayle_timeout=float(_env("SCAYLE_TIMEOUT", "60")),
            agent_model=_env("AGENT_MODEL", "qwen3.8-flash-next"),
            # No default for the hosts below: they differ per environment
            dmm_base_url=_env("DMM_BASE_URL"),
            dmm_verify_ssl=_env_bool("DMM_VERIFY_SSL", True),
            dmm_timeout=float(_env("DMM_TIMEOUT", "30")),
            # Empty asks DMM for the raw MoMa graph
            dmm_profile_format=os.environ.get("DMM_PROFILE_FORMAT", "croissant").strip() or None,
            # On unless switched off explicitly, for local runs
            enable_auth=_env_bool("ENABLE_AUTH", True),
            oidc_issuer=_env("OIDC_ISSUER"),
            # Set to an empty string to skip the audience check
            oidc_audience=os.environ.get("OIDC_AUDIENCE", "dg-chat-orchestrator").strip() or None,
            oidc_verify_ssl=_env_bool("OIDC_VERIFY_SSL", True),
            gateway_api_url=_env("GATEWAY_API_URL"),
            gateway_verify_ssl=_env_bool("GATEWAY_VERIFY_SSL", True),
            gateway_timeout=float(_env("GATEWAY_TIMEOUT", "15")),
            data_root=_env("DATA_ROOT", "/s3"),
            table_work_dir=_env("TABLE_WORK_DIR")
            or str(Path(tempfile.gettempdir()) / "dg-chat-orchestrator-tables"),
            max_table_file_mb=int(_env("MAX_TABLE_FILE_MB", "300")),
            database_user=_env("DATABASE_USER") or None,
            database_password=_env("DATABASE_PASSWORD") or None,
            duckdb_extension_dir=_env("DUCKDB_EXTENSION_DIR") or None,
            cdd_base_url=_env("CDD_BASE_URL"),
            cdd_verify_ssl=_env_bool("CDD_VERIFY_SSL", True),
            cdd_timeout=float(_env("CDD_TIMEOUT", "30")),
            cdd_search_mode=_env("CDD_SEARCH_MODE", "sparse").lower(),
            cdd_top_k=int(_env("CDD_TOP_K", "10")),
            idd_base_url=_env("IDD_BASE_URL"),
            idd_verify_ssl=_env_bool("IDD_VERIFY_SSL", True),
            idd_timeout=float(_env("IDD_TIMEOUT", "180")),
            era5land_database=_env("ERA5LAND_DATABASE", "ds_era5_land"),
            agent_max_steps=int(_env("AGENT_MAX_STEPS", "8")),
            agent_time_budget=float(_env("AGENT_TIME_BUDGET", "180")),
            agent_max_tokens=int(_env("AGENT_MAX_TOKENS", "4096")),
            tabular_qa_thinking=_env_bool("TABULAR_QA_THINKING", False),
        )


@lru_cache
def get_settings() -> Settings:
    return Settings.from_env()
