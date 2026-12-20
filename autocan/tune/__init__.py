"""Tunen: ECU calibration (docs/V4.md). Read, import, explain, check and export calibration images; write an engine
computer only where a method plug-in exists (today: the simulator). Nothing here has been tested on a real car or ECU.

Submodules are imported lazily by their users; this package keeps no import-time side effects beyond checksum's built-in
registry.
"""
