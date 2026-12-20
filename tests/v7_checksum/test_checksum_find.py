import binascii
import random
import time
import zlib

import pytest

from autocan.tune import checksum_find as cf
from autocan.tune.checksum import ChecksumError
from autocan.tune.pro import checksum_algos as ref

from ._img import SIZE, make_image, put, random_image, sum_words

CHECK = b"123456789"


@pytest.mark.parametrize("algo,expected", [
    ("crc32", 0xCBF43926),
    ("crc32_mpeg2", 0x0376E6E7),
    ("crc32_msb0", 0x89A1897F),          # CRC-32/POSIX without final xor (Simos-style, init 0)
    ("crc32c", 0xE3069283),
    ("adler32", 0x091E01DE),
    ("crc16_xmodem", 0x31C3),
    ("crc16_ccitt_false", 0x29B1),
    ("crc16_kermit", 0x2189),
    ("crc16_x25", 0x906E),
    ("crc16_arc", 0xBB3D),
    ("crc16_modbus", 0x4B37),
    ("sum8", sum(CHECK) & 0xFF),
    ("sum16_bytes", sum(CHECK) & 0xFFFF),
])
def test_reference_check_values(algo, expected):
    assert cf.compute(algo, CHECK) == expected


def test_msb_variants_agree_with_existing_calculator():
    data = random.Random(5).randbytes(999)
    assert cf.compute("crc32_mpeg2", data) == ref.crc32_msb(data, 0xFFFFFFFF)
    assert cf.compute("crc32_msb0", data) == ref.crc32_msb(data, 0)


def _best(res, **want):
    for h in res["hypotheses"]:
        if all(h[k] == v for k, v in want.items()):
            return h
    raise AssertionError(f"not found {want}; got {[(h['algorithm'], h['start'], h['end'], h['store_at']) for h in res['hypotheses'][:8]]}")


def test_finds_crc32_tail_of_image_in_one_image():
    img = make_image(1)
    put(img, SIZE - 4, zlib.crc32(bytes(img[:SIZE - 4])), 4, "be")
    res = cf.find([bytes(img)], budget_s=60)
    h = _best(res, algorithm="crc32", start=0, end=SIZE - 4, store_at=SIZE - 4, order="be", transform="none")
    assert h["matches"] == 1 and h["images"] == 1
    assert res["hypotheses"][0] is h          # 32-bit full-image match ranks first
    assert res["complete"] is True


def _three(embed):
    imgs = []
    for seed in (1, 2, 3):
        b = make_image(seed)
        embed(b)
        imgs.append(bytes(b))
    return imgs


def test_crc16_ccitt_false_le_in_block_confirmed_by_three_images():
    s, e = 0x4000, 0x8000

    def embed(b):
        put(b, e - 2, binascii.crc_hqx(bytes(b[s:e - 2]), 0xFFFF), 2, "le")
    res = cf.find(_three(embed), budget_s=60)
    h = _best(res, algorithm="crc16_ccitt_false", start=s, end=e - 2, store_at=e - 2, order="le", transform="none")
    assert h["matches"] == 3 and h["independent"] == 3 and h["sterk"] is True


def test_sum32_words_twos_complement_stored_right_after_range():
    s, e = 0x6000, 0x7000

    def embed(b):
        put(b, e, (-sum_words(bytes(b[s:e]), "<I")) & 0xFFFFFFFF, 4, "le")
    res = cf.find(_three(embed), budget_s=60)
    h = _best(res, algorithm="sum32_words32_le", start=s, end=e, store_at=e, transform="neg")
    assert h["matches"] == 3 and h["sterk"]


def test_adler32_stored_at_block_start():
    s, e = 0x6000, 0x8000

    def embed(b):
        put(b, s, zlib.adler32(bytes(b[s + 4:e])), 4, "be")
    res = cf.find(_three(embed), budget_s=60)
    h = _best(res, algorithm="adler32", start=s + 4, end=e, store_at=s)
    assert h["matches"] == 3


def test_ones_complement_byte_sum_16bit_be():
    s, e = 0x0000, 0x8000

    def embed(b):
        put(b, e - 2, (~sum(b[s:e - 2])) & 0xFFFF, 2, "be")
    res = cf.find(_three(embed), budget_s=60)
    _best(res, algorithm="sum16_bytes", start=s, end=e - 2, store_at=e - 2, order="be", transform="not")


def test_user_range_and_slow_algorithm_crc32c():
    s, e = 0x6100, 0x6900

    def embed(b):
        put(b, e, cf.compute("crc32c", bytes(b[s:e])), 4, "be")
    res = cf.find(_three(embed), ranges=[(s, e)], budget_s=60)
    _best(res, algorithm="crc32c", start=s, end=e, store_at=e)


def test_an_image_that_disagrees_lowers_the_count():
    s, e = 0x4000, 0x8000
    imgs = []
    for seed in (1, 2, 3):
        b = make_image(seed)
        put(b, e - 4, zlib.crc32(bytes(b[s:e - 4])), 4, "be")
        imgs.append(b)
    imgs[2][e - 1] ^= 0x55                    # third calibration does not follow the scheme
    res = cf.find([bytes(x) for x in imgs], budget_s=60)
    h = _best(res, algorithm="crc32", start=s, end=e - 4, store_at=e - 4)
    assert h["matches"] == 2 and h["images"] == 3 and h["sterk"] is False


def test_random_data_finds_nothing_strong():
    res = cf.find([bytes(random_image(10)), bytes(random_image(11))], budget_s=60)
    assert [h for h in res["hypotheses"] if h["sterk"]] == []
    assert all(h["bits"] * h["independent"] >= 16 for h in res["hypotheses"])


def test_identical_copies_do_not_count_as_independent():
    img = make_image(1)
    put(img, SIZE - 2, binascii.crc_hqx(bytes(img[:SIZE - 2]), 0), 2, "be")
    res = cf.find([bytes(img)] * 3, budget_s=60)
    h = _best(res, algorithm="crc16_xmodem", start=0, end=SIZE - 2)
    assert h["matches"] == 3 and h["independent"] == 1 and h["sterk"] is False


def _signed_image(seed):
    b = make_image(seed)
    sig_at = 0x8000
    b[sig_at - 16:sig_at] = b"SIGNATURE-HEADER"
    b[sig_at:sig_at + 256] = random.Random(99 + seed).randbytes(256)
    return b, sig_at


def test_signature_like_block_is_reported_and_never_used():
    imgs = [bytes(_signed_image(s)[0]) for s in (1, 2)]
    sig_at = _signed_image(1)[1]
    res = cf.find(imgs, budget_s=60)
    sigs = res["signatures"]
    assert len(sigs) == 1
    assert sigs[0]["start"] <= sig_at + 32 and sigs[0]["end"] >= sig_at + 256 - 32
    assert "handtekening: kan niet nagemaakt worden" in sigs[0]["text"]
    for h in res["hypotheses"]:
        assert not (h["store_at"] < sigs[0]["end"] and sigs[0]["start"] < h["store_at"] + h["width"])


def test_no_signature_in_plain_or_fully_random_images():
    assert cf.signature_candidates(bytes(make_image(1))) == []
    assert cf.signature_candidates(bytes(random_image(3))) == []


def test_time_budget_is_honest():
    img = make_image(1)
    res = cf.find([bytes(img)], budget_s=0.0)
    assert res["complete"] is False
    assert "tijd" in res["note"].lower()


def test_images_must_have_the_same_size():
    with pytest.raises(ChecksumError):
        cf.find([bytes(SIZE), bytes(SIZE + 4)])
    with pytest.raises(ChecksumError):
        cf.find([])


def test_bad_user_range_is_refused():
    with pytest.raises(ChecksumError):
        cf.find([bytes(make_image(1))], ranges=[(10, 5)])


def test_one_megabyte_image_runs_in_reasonable_time():
    size = 1 << 20
    b = bytearray(make_image(4, size))
    put(b, size - 4, zlib.crc32(bytes(b[:size - 4])), 4, "be")
    t0 = time.monotonic()
    res = cf.find([bytes(b)], budget_s=120)
    assert time.monotonic() - t0 < 60
    _best(res, algorithm="crc32", start=0, end=size - 4, store_at=size - 4)
