"""Configuration for the Cube Core connector and execution mode."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal

ExecutionMode = Literal["synthetic", "live"]


@dataclass(frozen=True)
class CubeConfig:
    """Immutable Cube Core connection and execution configuration.

    Live execution is disabled by default (`execution_mode="synthetic"`) until
    a verified Cube Core endpoint, secret, and schema metadata are supplied.
    """

    api_url: str
    api_secret: str
    execution_mode: ExecutionMode
    timeout_seconds: float
    jwt_ttl_seconds: int

    @property
    def is_live_configured(self) -> bool:
        """Return True when both a Cube API URL and signing secret are present."""
        return bool(self.api_url and self.api_secret)


def load_cube_config() -> CubeConfig:
    """Load Cube configuration from environment variables with safe defaults."""
    raw_mode = os.getenv("CUBE_EXECUTION_MODE", "synthetic").strip().lower()
    execution_mode: ExecutionMode = "live" if raw_mode == "live" else "synthetic"
    api_url = os.getenv("CUBE_API_URL", "").strip().rstrip("/")
    api_secret = os.getenv("CUBE_API_SECRET", "").strip()

    try:
        timeout_seconds = float(os.getenv("CUBE_TIMEOUT_SECONDS", "10.0"))
    except ValueError:
        timeout_seconds = 10.0

    try:
        jwt_ttl_seconds = int(os.getenv("CUBE_JWT_TTL_SECONDS", "300"))
    except ValueError:
        jwt_ttl_seconds = 300

    return CubeConfig(
        api_url=api_url,
        api_secret=api_secret,
        execution_mode=execution_mode,
        timeout_seconds=max(1.0, timeout_seconds),
        jwt_ttl_seconds=max(30, jwt_ttl_seconds),
    )
