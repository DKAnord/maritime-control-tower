"""Application configuration and enterprise OS TLS truststore setup."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

_TLS_INJECTED = False


def configure_corporate_tls() -> tuple[bool, str]:
    """Safely inject the OS native certificate store into Python's ssl module.

    Allows enterprise TLS-inspecting proxies (Zscaler, Netskope, Palo Alto, etc.) to
    validate TLS without ever disabling certificate verification.
    """
    global _TLS_INJECTED
    if _TLS_INJECTED:
        return True, "OS TLS truststore already injected."
    try:
        import truststore

        truststore.inject_into_ssl()
        _TLS_INJECTED = True
        return True, "OS TLS truststore injected via truststore."
    except Exception as exc:  # pragma: no cover - platform/runtime dependent
        msg = f"truststore injection unavailable ({exc}); falling back to default certifi CA bundle."
        logger.warning(msg)
        return False, msg


class AppSettings(BaseSettings):
    """Typed environment settings loaded from `.env` and OS environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Runtime defaults
    default_milestone: Literal[
        "VESSEL_POD_BERTH",
        "CONTAINER_POD_AVAILABLE",
        "POD_GATE_OUT",
        "DC_DELIVERY",
    ] = Field(default="VESSEL_POD_BERTH", alias="CT_DEFAULT_MILESTONE")
    offline_mode: bool = Field(default=True, alias="CT_OFFLINE_MODE")
    http_timeout_sec: float = Field(default=10.0, alias="CT_HTTP_TIMEOUT_SEC")
    cache_ttl_hours: float = Field(default=6.0, alias="CT_CACHE_TTL_HOURS")
    db_path: Path = Field(default=Path("data/local/control_tower.duckdb"), alias="CT_DB_PATH")
    output_dir: Path = Field(default=Path("output"), alias="CT_OUTPUT_DIR")

    # Enterprise proxy hints (also read natively by httpx with trust_env=True)
    https_proxy: str | None = Field(default=None, alias="HTTPS_PROXY")
    http_proxy: str | None = Field(default=None, alias="HTTP_PROXY")
    no_proxy: str | None = Field(default=None, alias="NO_PROXY")

    # Optional Snowflake settings
    snowflake_account: str | None = Field(default=None, alias="SNOWFLAKE_ACCOUNT")
    snowflake_user: str | None = Field(default=None, alias="SNOWFLAKE_USER")
    snowflake_authenticator: str = Field(default="externalbrowser", alias="SNOWFLAKE_AUTHENTICATOR")
    snowflake_role: str | None = Field(default=None, alias="SNOWFLAKE_ROLE")
    snowflake_warehouse: str | None = Field(default=None, alias="SNOWFLAKE_WAREHOUSE")
    snowflake_database: str | None = Field(default=None, alias="SNOWFLAKE_DATABASE")
    snowflake_schema: str | None = Field(default=None, alias="SNOWFLAKE_SCHEMA")
    snowflake_input_view: str = Field(
        default="V_CONTAINER_TRACKING_INPUT",
        alias="SNOWFLAKE_INPUT_VIEW",
    )
    snowflake_std_lt_table: str = Field(
        default="T_LANE_STD_LEAD_TIMES",
        alias="SNOWFLAKE_STD_LT_TABLE",
    )
    snowflake_private_key_path: Path | None = Field(
        default=None,
        alias="SNOWFLAKE_PRIVATE_KEY_PATH",
    )
    snowflake_private_key_passphrase: str | None = Field(
        default=None,
        alias="SNOWFLAKE_PRIVATE_KEY_PASSPHRASE",
    )

    # Primary Carrier: Maersk Developer Portal (DCSA v2.2 + Vessel Schedules)
    maersk_consumer_key: str | None = Field(default=None, alias="MAERSK_CONSUMER_KEY")
    maersk_client_id: str | None = Field(default=None, alias="MAERSK_CLIENT_ID")
    maersk_client_secret: str | None = Field(default=None, alias="MAERSK_CLIENT_SECRET")
    maersk_env: Literal["production", "sandbox"] = Field(default="production", alias="MAERSK_ENV")
    maersk_base_url: str = Field(default="https://api.maersk.com", alias="MAERSK_BASE_URL")
    maersk_customer_code: str | None = Field(default=None, alias="MAERSK_CUSTOMER_CODE")

    # Optional BYOK live carrier / aggregator API keys
    dcsa_carrier_api_base_url: str | None = Field(default=None, alias="DCSA_CARRIER_API_BASE_URL")
    dcsa_client_id: str | None = Field(default=None, alias="DCSA_CLIENT_ID")
    dcsa_client_secret: str | None = Field(default=None, alias="DCSA_CLIENT_SECRET")
    dcsa_token_url: str | None = Field(default=None, alias="DCSA_TOKEN_URL")
    dcsa_api_key: str | None = Field(default=None, alias="DCSA_API_KEY")
    safecube_api_key: str | None = Field(default=None, alias="SAFECUBE_API_KEY")
    shipsgo_api_key: str | None = Field(default=None, alias="SHIPSGO_API_KEY")
    vesselfinder_api_key: str | None = Field(default=None, alias="VESSELFINDER_API_KEY")
    datalastic_api_key: str | None = Field(default=None, alias="DATALASTIC_API_KEY")

    def snowflake_configured(self) -> bool:
        """Return True when minimum Snowflake account/user settings are provided."""
        return bool(self.snowflake_account and self.snowflake_user)

    def maersk_configured(self) -> bool:
        """Return True when Maersk Consumer-Key and OAuth2 client credentials are set."""
        return bool(self.maersk_consumer_key and self.maersk_client_id and self.maersk_client_secret)

    def effective_maersk_base_url(self) -> str:
        """Resolve the active Maersk API base URL honoring production vs. sandbox env."""
        base = self.maersk_base_url.rstrip("/")
        if self.maersk_env == "sandbox" and base == "https://api.maersk.com":
            return "https://api-stage.maersk.com"
        return base


def get_settings() -> AppSettings:
    """Return a fresh AppSettings instance."""
    return AppSettings()
