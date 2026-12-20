"""TEST-ONLY key file for the simulated IPC routine (never shipped, no real ECU): key = seed bytes XOR 0xA5 + level."""


def security_key(seed: bytes, level: int) -> bytes:
    return bytes((b ^ 0xA5) for b in seed) + bytes([level])
