"""Settings from the environment. Every value has a default that works on a laptop."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from fieldkit.config import Common, env_float, env_int, env_str


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


@dataclass(frozen=True)
class Settings:
    # What every app has: data directory, public address, time zone, version.
    common: Common = field(default_factory=lambda: Common.load("CURATOR"))
    # Extra names the app answers to besides the public URL's, comma-separated: the in-cluster
    # service name the judges post to. With neither set, only localhost names
    # are answered.
    allowed_hosts: str = field(default_factory=lambda: _env("CURATOR_ALLOWED_HOSTS"))
    # Where the app reaches the two services' APIs (in-cluster URLs on the cluster).
    radarr_url: str = field(default_factory=lambda: env_str("RADARR_URL").rstrip("/"))
    radarr_key: str = field(repr=False, default_factory=lambda: env_str("RADARR_API_KEY"))
    sonarr_url: str = field(default_factory=lambda: env_str("SONARR_URL").rstrip("/"))
    sonarr_key: str = field(repr=False, default_factory=lambda: env_str("SONARR_API_KEY"))
    # Where a browser reaches the two services' web UIs, for "open in Radarr" links. Empty: no link.
    radarr_link: str = field(default_factory=lambda: env_str("RADARR_LINK_URL").rstrip("/"))
    sonarr_link: str = field(default_factory=lambda: env_str("SONARR_LINK_URL").rstrip("/"))
    # The allow list is read from the two services on this schedule, and on demand from /ops.
    allow_schedule: str = field(
        default_factory=lambda: _env("CURATOR_ALLOW_SCHEDULE", "23 */6 * * *")
    )
    # How long a deleted file sits in the services' recycle bin before it is purged.
    recycle_days: int = field(default_factory=lambda: env_int("CURATOR_RECYCLE_DAYS", 14))
    # A document older than this many days is shown as stale on the pages.
    stale_days: int = field(default_factory=lambda: env_int("CURATOR_STALE_DAYS", 8))
    # Judge cost estimate, US dollars per million tokens (list price of the judge's model).
    price_in: float = field(default_factory=lambda: env_float("CURATOR_PRICE_IN_PER_MTOK", 4.0))
    price_out: float = field(default_factory=lambda: env_float("CURATOR_PRICE_OUT_PER_MTOK", 20.0))
    max_publish_bytes: int = field(
        default_factory=lambda: env_int("CURATOR_MAX_PUBLISH_BYTES", 16 * 1024 * 1024)
    )

    @property
    def data_dir(self) -> Path:
        """Where the database and the posters are kept."""
        return self.common.data_dir

    @property
    def public_url(self) -> str:
        """The address a browser reaches the app at, or empty."""
        return self.common.public_url

    @property
    def timezone(self) -> str:
        """The time zone the pages and the schedule use."""
        return self.common.timezone

    @property
    def version(self) -> str:
        """The release this is."""
        return self.common.version

    @property
    def db_path(self) -> Path:
        """The SQLite file, inside the data directory."""
        return self.common.db_path

    def key(self, library: str) -> str:
        """The API key a library's documents are signed with: the service's own."""
        return {"film": self.radarr_key, "tv": self.sonarr_key}.get(library, "")

    def link_base(self, library: str) -> str:
        """Where a browser reaches the library's service, or empty."""
        return {"film": self.radarr_link, "tv": self.sonarr_link}.get(library, "")

    def link(self, path: str) -> str:
        """An absolute link when a public URL is set, else the path."""
        return self.common.link(path)


def load() -> Settings:
    """Read the settings and make the data directory (``Common.load`` makes it)."""
    return Settings()
