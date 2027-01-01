"""Example decoder for AutoCAN: the J1939 tachograph message TCO1 (PGN 65132) of a truck, vehicle speed in km/h."""

PGN = 65132


class Tacho:
    # ids = (0x18FE6CEE,)      only these messages; leave it out to see all of them
    # every = 1.0              how often values() is asked, in seconds

    def frame(self, f):
        """One message: f.t, f.bus, f.id, f.extended, f.data. Give back a list of (name, value, unit, label), or nothing."""
        if f.extended and (f.id >> 8) & 0xFFFF == PGN and len(f.data) == 8:
            raw = f.data[6] | f.data[7] << 8
            if raw <= 0xFAFF:                                   # higher means: not available
                return [("snelheid", round(raw / 256, 1), "km/h", "Snelheid volgens de tachograaf")]


PLUGIN = Tacho()
