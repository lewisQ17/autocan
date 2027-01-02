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
than 11 bits").

### Corrected and added after checking against real cars (2027-01-01)

Two public recordings were used: a 2017 Giulia 2.0 turbo petrol, Q4, 8-speed automatic, in which the engine computer's own OBD answers were
asked during the drive ([alfa-giulia-can-ids](https://github.com/serverkuznetsov-afk/alfa-giulia-can-ids), no licence: only its facts are
used, nothing of it is shipped) and a Giulia Veloce, engine not stated, probably diesel
([ReCAN](https://github.com/Cyberdefence-Lab-Murcia/ReCAN), MIT; 40 seconds of it are a test, `tests/decode/data/recan_giulia.csv`).

| Message, signal | Was | Is | Against the engine computer's answer (2.2 million frames) |
|---|---|---|---|
| 0x101 VEHICLE_SPEED | 11 bits, 0.017 m/s: wrong above 128 km/h | 13 bits, 1/16 km/h | median 0.12 km/h off, 0 to 124 km/h; the other recording reaches 159 km/h |
| 0x0EE WHEEL_SPEED_* | 0.017 m/s (2% low) | 1/16 km/h | equal to the vehicle speed, ratio 1.000 |
| 0x0FE LONG_ACCEL | 0.01 m/s2 (half) | 0.02 m/s2 | slope 0.99 and 0.97 against the change of speed, r 0.98 and 0.97 |
| 0x0FE LATERAL_ACCEL, 0x10E | 0.01 m/s2 | 0.02 m/s2 | same field layout as the one above; itself still an estimate |
| 0x0DE STEERING_ANGLE | zero at 716.8 | zero at 720 | straight ahead reads 0, full lock -405 and +405 degrees |
| 0x11C VEHICLE_SPEED | a speed | NEW_SIGNAL_5 | does not follow the speed at all |
| 0x2EF GEAR, BOOST_PRESSURE | - | added | engine speed per km/h fits every gear within 1%; boost median 7 mbar off up to 1.8 bar |
| 0x2ED COOLANT_TEMP, 0x417 INTAKE_AIR_TEMP | - | added | median 0 degrees off |
| 0x412 ENGINE_LOAD, PEDAL_SENSOR | - | added | equal |
| 0x4B2 OIL_TEMP, OIL_PRESSURE | - | added | temperature median 2 degrees off; pressure not comparable, 1.0 to 5.9 bar seen |
| 0x384 DNA_MODE, OUTSIDE_TEMP | 3 unnamed bits | added | outside temperature 1 degree off, only tried between -1 and 22; mode from three descriptions that agree |
| 0x1F7 TURBINE_SPEED, 0x256 PARK_BRAKE_ON, 0x1FC DAMPING_MODE, 0x73E *_TURN_LAMP | - | added | from descriptions of owners, plausible in the recordings, not compared |
| 0x416 VIN | 21 unnamed bytes | added | the ReCAN recording gives the same 17 characters in every round, starting with ZAR, followed by four zero bytes |
| 0x545 HEADLIGHTS_ON | - | added | from [GiuliaAndStelvioDPFMonitor](https://github.com/dixtone/GiuliaAndStelvioDPFMonitor) @ 2214237 (MIT); the recording only shows it as 0, so "on" was never seen |

On cars with a security gateway (from about 2018) these messages are said not to reach the OBD port. Values for which the only source forbids
commercial use (BACCAble) were not taken over.

## Checksums (used by the simulator)

The Giorgio `CHECKSUM` signals are a CRC-8 SAE J1850 (poly 0x1D, init 0x00) over all bytes before the checksum
byte, with a final XOR per message: 0xDE (EPS_1) ^0x10, 0x106 (EPS_2) ^0xF6, 0x122 (EPS_3) ^0xF1, all others ^0x0A.
Source: opendbc `opendbc/car/chrysler/chryslercan.py::fca_giorgio_checksum` and test vectors in
`opendbc/can/tests/test_checksums.py`.
