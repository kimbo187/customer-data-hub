from datetime import date

import pytest

from hub.benchmark import make_contacts, run, score
from hub.matching import DIFFERENT, SAME, SIMILAR, Contact, _fold, _level, _Model, match

# Enough other people for the model to know which names are common.
CROWD, _ = make_contacts(seed=1, people=200)


def joined(a: Contact, b: Contact, **decisions) -> bool:
    groups = match([a, b, *CROWD], **decisions).groups
    return any({0, 1} <= set(group) for group in groups)


def asked(a: Contact, b: Contact) -> bool:
    return any({pair.a, pair.b} == {0, 1} for pair in match([a, b, *CROWD]).review)


@pytest.mark.parametrize(
    ("field", "a", "b", "level"),
    [
        ("first_name", "anna", "anna", SAME),
        ("first_name", "a", "anna", SIMILAR),
        ("first_name", "a.", "anna", SIMILAR),
        ("first_name", "anna", "anna karin", SIMILAR),
        ("first_name", "anna", "anders", DIFFERENT),
        ("last_name", "lindqvist", "linqvist", SIMILAR),
        ("last_name", "berg", "berg-holm", SIMILAR),
        ("last_name", "lindberg", "holm", DIFFERENT),
        ("phone", "+460111", "+460112", SIMILAR),
        ("phone", "+460121", "+460211", SIMILAR),
        ("phone", "+460111", "+460122", DIFFERENT),
        ("email", "anna.berg1@example.com", "anna.berg2@example.com", DIFFERENT),
    ],
)
def test_levels(field, a, b, level):
    assert _level(field, a, b) == _level(field, b, a) == level


def test_the_same_person_written_in_different_ways():
    web = Contact(("1",), "Åke", "Öbrg", "ake@example.com", "+460111111")
    reception = Contact(("2",), "AKE", "OBERG", "ake@example.com", "+460111111")
    assert joined(web, reception)


def test_a_family_is_not_one_customer():
    shared = {"last_name": "Berg", "phone": "+460111111", "postal_code": "123 45"}
    anna = Contact(("1",), "Anna", email="familjen@example.com", **shared)
    erik = Contact(("2",), "Erik", email="familjen@example.com", **shared)
    assert not joined(anna, erik)


def test_similar_first_names_need_the_same_phone_or_email():
    johan = Contact(("1",), "Johan", "Zetterlund", "a@example.com", postal_code="123 45")
    johanna = Contact(("2",), "Johanna", "Zetterlund", phone="+460111111", postal_code="123 45")
    assert not joined(johan, johanna)


def test_personal_numbers_decide():
    details = ("Anna", "Berg", "anna@example.com", "+460111111", "123 45")
    assert not joined(Contact(("1",), *details, token="x"), Contact(("2",), *details, token="y"))
    assert not asked(Contact(("1",), *details, token="x"), Contact(("2",), *details, token="y"))
    assert joined(Contact(("1",), *details, token="x"), Contact(("2",), "Bo", "Ek", token="x"))


def test_the_model_learns_from_personal_numbers():
    """Pairs with two personal numbers are facts, whatever the other fields look like."""
    contacts = [
        Contact(("1",), "Anna", "Berg", token="x"),
        Contact(("2",), "Bo", "Ek", token="x"),
        Contact(("3",), "Anna", "Berg", token="y"),
        Contact(("4",), "Anna", "Berg"),
    ]
    model = _Model([_fold(contact) for contact in contacts], contacts)
    assert model.probability(0, 1, {"first_name": DIFFERENT}) == 1
    assert model.probability(0, 2, {"first_name": SAME}) == 0
    assert 0 < model.probability(0, 3, {"first_name": SAME}) < 1


def test_a_common_name_alone_is_not_enough():
    assert not joined(Contact(("1",), "Anna", "Andersson"), Contact(("2",), "Anna", "Andersson"))


def test_an_initial_does_not_join_two_people():
    shared = {"last_name": "Zetterlund", "phone": "+460111111", "email": "z@example.com"}
    people = [Contact((str(i),), name, **shared) for i, name in enumerate(["Anna", "Anders", "A."])]
    groups = match([*people, *CROWD]).groups
    assert not any({0, 1} <= set(group) for group in groups)


def test_people_have_the_last_word():
    a = Contact(("1",), "Anna", "Berg", "anna@example.com", "+460111111")
    b = Contact(("2",), "Anna", "Berg", "anna@example.com", "+460111111", "123 45")
    c = Contact(("3",), "Annika", "Ström")
    assert joined(a, b) and not joined(a, b, different=[(0, 1)])
    assert not joined(a, c) and joined(a, c, same=[(0, 1)])


def test_empty_and_single():
    assert match([]).groups == []
    assert match([Contact(("1",))]).groups == [[0]]


def test_score():
    perfect = score([[0, 1], [2]], [5, 5, 6])
    assert (perfect.precision, perfect.recall) == (1, 1)
    everything = score([[0, 1, 2]], [5, 5, 6])
    assert (everything.precision, everything.recall) == (pytest.approx(1 / 3), 1)


def test_quality_does_not_get_worse():
    """Other rounds than the ones in the README. Fails if a change makes the matching worse."""
    results = run(range(200, 203), people=600)
    for result in results["This project, automatic"]:
        assert result.precision > 0.98
        assert result.recall > 0.88
    for result in results["This project, after review"]:
        assert result.recall > 0.94


def test_the_order_of_the_contacts_does_not_matter():
    contacts, _ = make_contacts(seed=3, people=150)
    names = [c.orders[0] for c in contacts]

    def result(order):
        groups = match([contacts[i] for i in order]).groups
        return {frozenset(names[order[i]] for i in group) for group in groups}

    forward = list(range(len(contacts)))
    assert result(forward) == result(forward[::-1])


def test_the_truth_is_not_in_the_demo_files(tmp_path):
    from hub.demo import demo_truth, write_demo_files

    write_demo_files(tmp_path, today=date(2026, 12, 8))
    assert len(demo_truth(date(2026, 12, 8))) == 7 * (24 + 18 + 20)
    assert all(b"index" not in path.read_bytes() for path in tmp_path.glob("web/*"))
