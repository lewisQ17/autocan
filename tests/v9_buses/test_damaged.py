"""Every reader of a foreign file: cut, mixed-up and random input ends in a sentence, never in a crash."""
import random

import pytest

from autocan.session.errors import BadRequest
from autocan.v9.buses import a2lmeas, described, j1708, otherlog, sent

from .test_buslog import asc
from .test_canopen import EDS
from .test_described import FX, LDF
from .test_measure import A2L
from .test_old_lines import FRAMES, SPEED, as_csv, signal

READERS = {"ldf": (lambda d: described.parse(d, ".ldf"), LDF.encode()), "fibex": (lambda d: described.parse(d, ".xml"), FX.encode()),
           "eds": (lambda d: described.parse(d, ".eds"), EDS.encode()), "a2l": (a2lmeas.parse, A2L.encode()), "asc": (otherlog.read, asc().encode()),
           "j1708": (j1708.read_log, (SPEED.hex(" ") + "\n").encode() * 20), "sent": (sent.read, as_csv(signal(FRAMES[:20])))}


@pytest.mark.parametrize("kind", READERS)
def test_reader_never_crashes(kind):
    read, good = READERS[kind]
    read(good)
    rnd = random.Random(7)
    for n in range(400):
        bad = bytearray(good)
        if n % 3 == 0:
            bad = bad[:rnd.randrange(len(bad))]
        elif n % 3 == 1:
            for _ in range(rnd.randrange(1, 30)):
                bad[rnd.randrange(len(bad))] = rnd.randrange(256)
        else:
            a, b = sorted(rnd.randrange(len(bad)) for _ in range(2))
            bad = bad[:a] + bad[b:] + bad[a:b]
        try:
            read(bytes(bad))
        except BadRequest as e:
            assert len(str(e)) > 10


def test_small_files_that_unfold_end_quickly():
    import time

    from autocan.session.errors import BadRequest
    from autocan.v9.buses import fibex, ldf
    n = 400
    sig = "".join(f'<SIGNAL-INSTANCE ID="i{i}"><BIT-POSITION>{i % 8}</BIT-POSITION><SIGNAL-REF ID-REF="S"/></SIGNAL-INSTANCE>' for i in range(n))
    places = "".join(f'<PDU-INSTANCE ID="p{i}"><PDU-REF ID-REF="D"/><BIT-POSITION>0</BIT-POSITION></PDU-INSTANCE>' for i in range(n))
    doc = (f'<FIBEX><FRAME-TRIGGERING><ABSOLUTELY-SCHEDULED-TIMING><SLOT-ID>1</SLOT-ID></ABSOLUTELY-SCHEDULED-TIMING><FRAME-REF ID-REF="F"/></FRAME-TRIGGERING>'
           f'<FRAME ID="F"><SHORT-NAME>Groot</SHORT-NAME><BYTE-LENGTH>8</BYTE-LENGTH>{places}</FRAME><PDU ID="D"><SHORT-NAME>d</SHORT-NAME>{sig}</PDU></FIBEX>')
    t = time.monotonic()
    assert fibex.parse(doc.encode()).left_out == ["Groot"]
    with pytest.raises(BadRequest):
        ldf.parse("LIN_description_file; " + "/* " * 200_000)
    assert time.monotonic() - t < 3


def test_comment_signs_inside_a_text_stay_text():
    from autocan.v9.buses import ldf
    assert ldf._bare('a /* x */ "b // c /* d" // e\nf').split() == ["a", '"b', "//", "c", "/*", 'd"', "f"]


def test_many_frames_of_empty_parts_also_end():
    import time

    from autocan.v9.buses import fibex
    places = "".join('<PDU-INSTANCE><PDU-REF ID-REF="D"/></PDU-INSTANCE>' for _ in range(3000))
    triggers = "".join(f'<FRAME-TRIGGERING><ABSOLUTELY-SCHEDULED-TIMING><SLOT-ID>{i + 1}</SLOT-ID></ABSOLUTELY-SCHEDULED-TIMING><FRAME-REF ID-REF="F{i}"/></FRAME-TRIGGERING>'
                       f'<FRAME ID="F{i}"><SHORT-NAME>f{i}</SHORT-NAME><BYTE-LENGTH>8</BYTE-LENGTH>{places}</FRAME>' for i in range(60))
    t = time.monotonic()
    with pytest.raises(BadRequest, match="te groot"):
        fibex.parse(f'<FIBEX>{triggers}<PDU ID="D"><SHORT-NAME>leeg</SHORT-NAME></PDU></FIBEX>'.encode())
    assert time.monotonic() - t < 10
