# -*- coding: utf-8 -*-
"""Every number shape × every neighbour × every separator (2026-12-22).

Masking went wrong in three general ways, whatever the example:

  A. something that is no identifier was masked → the model read a wrong fact;
  B. several numbers were read as one, or one as several → no match, no restore;
  C. the text came back in another shape.

So the matrix asks the same questions of every combination: an ordinary figure
reaches the model unchanged, an identifier never does, and everything comes back
exactly as written. Add a new shape to a list here and it meets all the others.
"""
import itertools
import random

import pytest

from shared.privacy.codec import PrivacyCodec, normalize_digits
from shared.privacy.stream import StreamDecoder

ORDINARY = [
    "12500", "8300", "4700", "7", "2020", "1446", "123", "1234567",
    "12,500", "1,250,000", "12500.50", "12543750.50", "150000000",
    "2024-05-12", "12/3/1446", "1445/1446", "20240512", "14460915", "12052024",
    "12 05 2024", "12-05-24", "2020-2021", "50000-75000", "101-105",
    "2019 2020 2021 2022",
]
IDENTIFIERS = [
    "1023456789", "4570123456", "7001234567", "12345678", "1023456000",
    "0501234567", "+966501234567", "00966559876543",
    "050 123 4567", "050-123-4567", "0501 234 567", "+966 50 123 4567",
    "00966 50 123 4567", "966 55 987 6543", "+966-50-123-4567", "011 456 7890",
    "+971 50 123 4567",
    "SA0380000000608010167519", "SA03 8000 0000 6080 1016 7519",
    "SA03-8000-0000-6080-1016-7519",
]
SEPARATORS = [" ", "  ", " - ", "، ", ", ", " | ", "\t", "\n", " / ", "\u00a0", " – ", " و "]


def _codec(seed=1):
    return PrivacyCodec(rng=random.Random(seed))


def _digits(text):
    return "".join(c for c in normalize_digits(text) if c.isdigit())


@pytest.mark.parametrize("sep", SEPARATORS)
def test_ordinary_figures_reach_the_model_unchanged(sep):
    codec = _codec()
    for a in ORDINARY:  # one text per first figure: every triple, few calls
        texts = [
            f"القيم {sep.join((a, b, c))} انتهى"
            for b, c in itertools.product(ORDINARY, repeat=2)
        ]
        text = "\n".join(texts)
        assert codec.encode(text) == text
        assert codec.new_mappings == []
        assert codec.decode(text).text == text


@pytest.mark.parametrize("sep", SEPARATORS)
def test_an_identifier_is_masked_beside_anything_and_comes_back_as_written(sep):
    for ident, other in itertools.product(IDENTIFIERS, ORDINARY + IDENTIFIERS):
        for first, second in ((ident, other), (other, ident)):
            text = f"القيم {first}{sep}{second} انتهى"
            codec = _codec()
            encoded = codec.encode(text)
            assert _digits(ident) in codec.real_to_fake, text
            assert ident not in encoded, text
            if other in ORDINARY:
                assert other in encoded, text
            assert codec.known_reals_in(encoded) == 0, text
            assert codec.encode(encoded) == encoded, text
            out = codec.decode(encoded)
            assert out.text == text
            assert out.tripwires == []


def test_a_row_streamed_in_any_chunks_restores():
    text = "الصف 1023456789 12500 8300 4700 0501234567 2020-2021 +966 50 123 4567 90 SA03 8000 0000 6080 1016 7519 5 ثم"
    codec = _codec()
    encoded = codec.encode(text)
    for size in range(1, 45):
        sd = StreamDecoder(codec)
        parts = [encoded[i:i + size] for i in range(0, len(encoded), size)]
        assert "".join(map(sd.feed, parts)) + sd.finalize() == text, size


def test_editing_one_line_leaves_the_rest_byte_identical():
    """The editor masks the whole document, edits it, and restores the whole."""
    rest = "الأقساط 12500 8300 4700\nالفترة 2020-2021\nجوال 050 123 4567\nSA03 8000 0000 6080 1016 7519\n"
    codec = _codec()
    masked = codec.encode("مقدمة\n" + rest)
    assert codec.decode(masked.replace("مقدمة", "تمهيد")).text == "تمهيد\n" + rest


def test_invisible_characters_do_not_hide_a_number():
    codec = _codec()
    text = "الهوية 10234\u200b56789\u200f 12500"
    encoded = codec.encode(text)
    assert "1023456789" in codec.real_to_fake and "56789" not in encoded
    assert codec.decode(encoded).text == text


# -- the accepted residual: short groups that are neither a phone nor an IBAN --


@pytest.mark.parametrize("text", ["12-345678", "1023 456 789", "ABC 1234 5678"])
def test_short_split_references_are_not_masked(text):
    assert _codec().encode(text) == text


# -- one phone, one fake ----------------------------------------------------


def test_every_form_of_a_phone_shares_its_fake():
    codec = _codec()
    forms = ["0501234567", "+966501234567", "00966501234567", "501234567", "+966 50 123 4567"]
    tails = {_digits(codec.encode(f))[-9:] for f in forms}
    assert len(tails) == 1 and tails != {"501234567"}


def test_a_phone_the_model_rewrites_in_another_form_is_restored():
    codec = _codec()
    fake = codec.encode("0501234567")
    assert codec.decode(f"+966{fake[1:]}").text == "+966501234567"
    assert codec.encode(f"+966{fake[1:]}") == f"+966{fake[1:]}"  # a fake, not a new number


# -- similar numbers, similar fakes -----------------------------------------


def _differences(a, b):
    assert len(a) == len(b)
    return [i for i, (x, y) in enumerate(zip(a, b)) if x != y]


@pytest.mark.parametrize("at", range(10))
def test_one_misread_digit_shows_in_the_same_place(at):
    codec = _codec(at)
    real = "1023456789"
    fake = codec.encode(real)
    misread = real[:at] + str((int(real[at]) + 3) % 10) + real[at + 1:]
    assert _differences(fake, codec.encode(misread)) == [at]
    assert codec.decode(f"{fake} {codec.encode(misread)}").text == f"{real} {misread}"


def test_a_dropped_digit_is_dropped_from_the_fake():
    codec = _codec()
    fake = codec.encode("1023456789")
    assert codec.encode("102345679") == fake[:8] + fake[9:]


def test_an_added_digit_is_added_to_the_fake():
    codec = _codec()
    fake = codec.encode("1023456789")
    longer = codec.encode("10234567989")
    assert longer[:8] + longer[9:] == fake


def test_two_digits_apart_is_an_unrelated_number():
    codec = _codec()
    codec.encode("1023456789")
    codec.encode("1023456111")
    assert codec._like_a_known_number("1023456333", set()) is None


def test_serial_numbers_all_get_their_own_fake():
    codec = _codec()
    reals = [str(4570123000 + i) for i in range(300)]
    text = "\n".join(reals)
    encoded = codec.encode(text)
    assert len(set(codec.real_to_fake.values())) == 300
    assert not set(encoded.split()) & set(reals)
    assert codec.decode(encoded).text == text


# -- the table as it stands: fakes minted under the old rules ---------------


@pytest.mark.parametrize("real,fake,written,expected", [
    ("1250083004700", "1250039825979", "12500 3982 5979", "12500 8300 4700"),
    ("20202021", "20202181", "2020-2181", "2020-2021"),
    ("20240512", "20240481", "20240481", "20240512"),
    ("10234567890501234567", "10234181706797850629", "1023418170 6797850629", "1023456789 0501234567"),
    ("926543", "926990", "926,990", "926,543"),
])
def test_fakes_minted_under_the_old_rules_still_restore(real, fake, written, expected):
    codec = PrivacyCodec({real: fake}, {fake: real}, rng=random.Random(1))
    assert codec.decode(f"القيمة {written} هنا").text == f"القيمة {expected} هنا"
    assert codec.encode(written) == written  # still a fake: never masked again


def test_a_row_of_figures_is_never_restored_from_a_short_old_fake():
    codec = PrivacyCodec({"12543": "12500"}, {"12500": "12543"})
    assert codec.decode("12500 8300 4700").text == "12500 8300 4700"


def test_a_new_fake_never_looks_like_a_date_or_a_known_real():
    codec = _codec()
    for i in range(200):
        codec.encode(str(20241300 + i))
    fakes = set(codec.real_to_fake.values())
    assert not fakes & set(codec.real_to_fake)
    assert all(codec.encode(f) == f for f in fakes)
    left_alone = [f for f in fakes if _codec().encode(f) == f]
    assert left_alone == []  # none reads as something encode leaves alone


# -- checks at the edges ----------------------------------------------------


def test_known_reals_in_counts_only_what_should_have_been_masked():
    codec = _codec()
    fake = codec.encode("1023456789")
    assert codec.known_reals_in("مذكرة عن الهوية 1023456789") == 1
    assert codec.known_reals_in(f"مذكرة عن الهوية {fake}") == 0
    assert codec.known_reals_in("مبلغ الهوية 1023456789") == 0
    assert codec.known_reals_in("حكم رقم 4530987654") == 0  # not this user's number
    codec.enabled = False
    assert codec.known_reals_in("1023456789") == 0


def test_partial_quotes_in_finds_the_end_of_a_fake():
    codec = PrivacyCodec({"1023456789": "1023480913"}, {"1023480913": "1023456789"})
    assert codec.partial_quotes_in("الهوية المنتهية بـ 0913") == 1
    assert codec.partial_quotes_in("الهوية ****0913") == 1
    assert codec.partial_quotes_in("الهوية ****6789") == 0
    assert codec.partial_quotes_in("القسط 0913") == 0
