# Bundled DBC files

| File | Source | License |
|---|---|---|
| `fca_giorgio.dbc` | [commaai/opendbc](https://github.com/commaai/opendbc) `opendbc/dbc/fca_giorgio.dbc`, last changed in commit `a894cc9e29f36c115874959db196ec902d159b8f` ("FCA Giorgio: CAN database (#1250)", 2024-09-18); fetched from `master` at `27fa1c5d8eed3238a0a78c52ff5abb6cdc807bd2` on 2026-11-08. Original SHA-256 `d327a7a07670016f4ecf56ae200e0239705017888134274c34fc3151d7c0e96d`. | MIT, see `LICENSE-opendbc` |
| `autocan_giulia_body_sim.dbc` | Written for AutoCAN: the made-up comfort bus (bus 1) of the simulated Giulia. Not a real car. | Same as AutoCAN |
| `obd2_responses.dbc` | Written for AutoCAN from the public OBD-II PID formulas (SAE J1979 / ISO 15031-5; formulas as listed on en.wikipedia.org/wiki/OBD-II_PIDs). | Same as AutoCAN |

## Local modification of `fca_giorgio.dbc`

One line changed so the file loads in cantools: `BO_ 506855454 CAM_UNKNOWN_6` became
`BO_ 2654339102 CAM_UNKNOWN_6`. 506855454 = 0x1E36001E is a 29-bit identifier; DBC marks extended ids with bit 31
(0x80000000), which opendbc's own parser does not need but cantools does ("Standard frame id 0x1e36001e is more
than 11 bits"). Nothing else was changed.

## Checksums (used by the simulator)

The Giorgio `CHECKSUM` signals are a CRC-8 SAE J1850 (poly 0x1D, init 0x00) over all bytes before the checksum
byte, with a final XOR per message: 0xDE (EPS_1) ^0x10, 0x106 (EPS_2) ^0xF6, 0x122 (EPS_3) ^0xF1, all others ^0x0A.
Source: opendbc `opendbc/car/chrysler/chryslercan.py::fca_giorgio_checksum` and test vectors in
`opendbc/can/tests/test_checksums.py`.
