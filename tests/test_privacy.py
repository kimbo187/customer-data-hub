from datetime import date

import pytest

from hub.privacy import Protector, normalize_personal_number

TODAY = date(2026, 12, 1)


@pytest.mark.parametrize(
    "written", ["199001012385", "19900101-2385", "900101-2385", "9001012385", " 900101-2385 "]
)
def test_every_way_of_writing_gives_the_same_number(written):
    assert normalize_personal_number(written, TODAY) == "199001012385"


def test_plus_sign_means_over_a_hundred_years_old():
    assert normalize_personal_number("900101+2385", TODAY) == "189001012385"


@pytest.mark.parametrize(
    "written",
    ["", "199001012386", "199013012385", "19900101238", "x99001012385", "209001012385"],
    ids=["empty", "checksum", "month 13", "too short", "letter", "not born yet"],
)
def test_invalid_numbers(written):
    assert normalize_personal_number(written, TODAY) is None


def test_coordination_number_has_60_added_to_the_day():
    digits = "900161238"
    valid = [
        f"19{digits}{n}" for n in range(10) if normalize_personal_number(f"19{digits}{n}", TODAY)
    ]
    assert len(valid) == 1


def test_token_needs_the_secret():
    number = "199001012385"
    one, other = Protector("a" * 32, "e" * 32), Protector("b" * 32, "e" * 32)
    assert one.token(number) == one.token(number) != other.token(number)
    assert number not in one.token(number)
    assert one.decrypt(one.encrypt(b"secret")) == b"secret"


def test_short_secrets_are_refused():
    with pytest.raises(ValueError, match="at least 32"):
        Protector("short", "e" * 32)
