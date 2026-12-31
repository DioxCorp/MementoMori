"""Constants of MementoMori."""

from __future__ import annotations

DOMAIN = "mementomori"
NAME = "MementoMori"

CONF_TIME = "time"
CONF_DESTINATIONS = "destinations"
CONF_LOCATIONS = "locations"  # Home Assistant backup locations (agent ids)
DEFAULT_TIME = "03:30:00"

LOCAL_FOLDER = "mementomori"  # under /config: also inside Home Assistant's own backups

READ_BATCH = 20  # series per recorder query
MAX_SPIKES = 10  # spikes offered per pass of *Fix spikes*
VERIFY_EVERY_DAYS = 7
RUNS_KEPT = 30
FREE_SPACE_MARGIN_MB = 50
LOCATION_TIMEOUT = 1800  # seconds for one upload or download

STORAGE_KEY = f"{DOMAIN}.status"
STORAGE_VERSION = 1

SERVICE_BACKUP = "backup"
SERVICE_VERIFY = "verify"
SERVICE_RESTORE = "restore"
SERVICE_REPORT = "performance_report"

SIGNAL_UPDATED = f"{DOMAIN}_updated"
