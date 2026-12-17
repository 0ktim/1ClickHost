"""Shared lifecycle states used by sessions and storage validation."""
ACTIVE_STATUSES = frozenset({"STARTING", "CONNECTING", "VERIFYING", "ONLINE", "RECONNECTING", "STOPPING"})

VALID_STATUSES = frozenset({*ACTIVE_STATUSES, "OFFLINE", "ERROR"})
