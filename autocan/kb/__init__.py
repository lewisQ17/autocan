"""AutoCAN knowledge base: PIDs, fault codes, UDS info, VIN and OBD reference texts, all in Dutch.

Pure functions; the only I/O is loading bundled JSON once (kb/data/dtc_generic.json).
"""
from . import dtc, obd_info, pids, uds_info, vin  # noqa: F401

__all__ = ["pids", "dtc", "uds_info", "vin", "obd_info"]
