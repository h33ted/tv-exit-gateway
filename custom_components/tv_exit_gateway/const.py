"""Constants for the TV Exit Gateway integration."""

from datetime import timedelta

DOMAIN = "tv_exit_gateway"

CONF_EXIT_NODES = "exit_nodes"

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
SCAN_INTERVAL = timedelta(seconds=10)

AUTO = "auto"
AUTO_LABEL = "Auto"

GATEWAY_STATES = ["starting", "disabled", "active", "degraded", "needs_login", "error"]
