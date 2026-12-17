"""Measure the matching on invented customers, where the right answer is known.

Run it with: python -m hub.benchmark

The people here only exist in memory. Their phone numbers start with +46 0, which no real
number does. How often people move, mistype and share a phone are assumptions, listed in
NOISE, so the result says how the method behaves under those and not how it does on your data.

The method was developed on rounds 0 to 4 and 100 to 202. The result below comes from rounds
1000 to 1009, which were not looked at until the method was finished.
"""

import random
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations

from .matching import Contact, match

FIRST = (
    "Anna Eva Maria Karin Sara Emma Lena Kristina Ingrid Linda Elin Johanna Malin Sofia Hanna "
    "Ida Julia Amanda Ebba Wilma Fatima Amina Leila Yasmin Lars Mikael Anders Johan Erik Per "
    "Karl Peter Jan Thomas Daniel Fredrik Andreas Stefan Magnus Martin Björn Nils Oskar Viktor "
    "Emil Alexander Omar Ali Yusuf Hassan Åke Göran Jörgen Sören"
).split()
LAST = (
    "Andersson Johansson Karlsson Nilsson Eriksson Larsson Olsson Persson Svensson Gustafsson "
    "Pettersson Jonsson Jansson Hansson Bengtsson Jönsson Lindberg Jakobsson Magnusson Olofsson "
    "Lindström Lindqvist Lindgren Axelsson Berg Bergström Lundberg Lind Lundgren Lundqvist "
    "Mattsson Berglund Fredriksson Sandberg Henriksson Forsberg Sjöberg Wallin Engström Eklund "
    "Danielsson Lundin Håkansson Björk Bergman Gunnarsson Holm Wikström Samuelsson Isaksson "
    "Fransson Bergqvist Nyström Holmberg Arvidsson Löfgren Söderberg Nyberg Blomqvist Claesson "
    "Nordström Mårtensson Lundström Ali Mohamed Hassan Ahmed Haddad Öberg Åkesson Ström Ek"
).split()

NOISE = {
    "typo_first_name": 0.04,
    "typo_last_name": 0.05,
    "initial_only": 0.02,
    "no_swedish_letters": 0.15,  # website only
    "new_last_name": 0.02,
    "new_phone": 0.08,
    "typo_phone": 0.02,
    "other_email": 0.12,
    "moved": 0.06,
    "shares_phone_with_family": 0.10,
    "shares_email_with_family": 0.08,
}


@dataclass(frozen=True)
class Score:
    precision: float  # of the joined pairs, how many are right
    recall: float  # of the pairs that should be joined, how many were found
    customers: int
    review: int = 0


def make_contacts(seed: int, people: int = 1000) -> tuple[list[Contact], list[int]]:
    """Contacts from three sources, and which person each one belongs to."""
    rng = random.Random(seed)
    weights = [1 / (rank + 3) for rank in range(len(LAST))]  # a few last names are very common
    population = []
    taken: set[str] = set()
    while len(population) < people:
        last, postal = (
            rng.choices(LAST, weights)[0],
            f"{rng.randint(111, 199)} {rng.randint(10, 99)}",
        )
        family_phone, family_email = _phone(rng), _email(rng, taken, "familjen", last)
        for _ in range(rng.choices([1, 2, 3, 4], [50, 30, 12, 8])[0]):
            first = rng.choice(FIRST)
            shares_phone = rng.random() < NOISE["shares_phone_with_family"]
            shares_email = rng.random() < NOISE["shares_email_with_family"]
            population.append(
                {
                    "first": first,
                    "last": last,
                    "postal": postal,
                    "phone": family_phone if shares_phone else _phone(rng),
                    "email": family_email if shares_email else _email(rng, taken, first, last),
                    "token": f"person-{len(population)}",
                }
            )

    contacts, truth = [], []
    for number, person in enumerate(population[:people]):
        sources = [s for s in ("web", "phone", "reception") if rng.random() < 0.55] or ["web"]
        for source in sources:
            for _ in range(rng.choice([1, 1, 2])):
                contacts.append(_seen_by(source, person, rng, taken, f"{source}-{len(contacts)}"))
                truth.append(number)
    return contacts, truth


def _seen_by(source: str, person: dict, rng: random.Random, taken: set[str], order: str) -> Contact:
    """What one system has written down about a person."""

    def happens(event: str) -> bool:
        return rng.random() < NOISE[event]

    first, last = person["first"], person["last"]
    if happens("new_last_name"):
        last = rng.choice(LAST)
    if happens("typo_first_name"):
        first = _typo(first, rng)
    if happens("typo_last_name"):
        last = _typo(last, rng)
    if happens("initial_only"):
        first = first[0]
    phone = _phone(rng) if happens("new_phone") else person["phone"]
    if happens("typo_phone"):
        at = rng.randrange(4, len(phone))
        phone = phone[:at] + str((int(phone[at]) + rng.randint(1, 9)) % 10) + phone[at + 1 :]
    email = person["email"]
    if happens("other_email"):
        email = _email(rng, taken, person["first"], person["last"])
    postal = person["postal"]
    if happens("moved"):
        postal = f"{rng.randint(111, 199)} {rng.randint(10, 99)}"

    # Each source collects different details, exactly as in the data contracts.
    if source == "web":
        if happens("no_swedish_letters"):
            first, last = (x.translate(str.maketrans("åäöÅÄÖ", "aaoAAO")) for x in (first, last))
        phone = None if rng.random() < 0.15 else phone
        return Contact((order,), first, last, email, phone, postal)
    if source == "phone":
        return Contact((order,), first, last, phone=phone, token=person["token"])
    email = None if rng.random() < 0.35 else email
    token = None if rng.random() < 0.25 else person["token"]
    return Contact((order,), first, last, email, phone, postal, token)


def _phone(rng: random.Random) -> str:
    return f"+460{rng.randrange(10**8):08d}"


def _email(rng: random.Random, taken: set[str], first: str, last: str) -> str:
    """An address that nobody else has."""
    name = f"{first}.{last}".lower().translate(str.maketrans("åäö", "aao"))
    address = f"{name}@{rng.choice('abc')}.example.com"
    while address in taken:
        address = f"{name}{rng.randint(1, 999)}@{rng.choice('abc')}.example.com"
    taken.add(address)
    return address


def _typo(word: str, rng: random.Random) -> str:
    at = rng.randrange(1, len(word))
    letter = rng.choice("aeinrst")
    return rng.choice(
        [
            word[:at] + word[at + 1 :],
            word[:at] + letter + word[at:],
            word[:at] + letter + word[at + 1 :],
            word[: at - 1] + word[at] + word[at - 1] + word[at + 1 :],
        ]
    )


def score(groups: list[list[int]], truth: list[int], review: int = 0) -> Score:
    joined = sum(len(g) * (len(g) - 1) // 2 for g in groups)
    should = sum(n * (n - 1) // 2 for n in Counter(truth).values())
    right = sum(truth[a] == truth[b] for group in groups for a, b in combinations(group, 2))
    return Score(
        precision=right / joined if joined else 1.0,
        recall=right / should if should else 1.0,
        customers=len(groups),
        review=review,
    )


def joined_by(contacts: list[Contact], *fields: str) -> list[list[int]]:
    """The simple alternative: the same customer if any of these fields is exactly the same."""
    parent = list(range(len(contacts)))

    def find(index: int) -> int:
        while parent[index] != index:
            index = parent[index]
        return index

    seen: dict[tuple[str, str], int] = {}
    for index, contact in enumerate(contacts):
        for name in fields:
            if value := getattr(contact, name):
                parent[find(index)] = find(seen.setdefault((name, value), index))
    groups = defaultdict(list)
    for index in range(len(contacts)):
        groups[find(index)].append(index)
    return list(groups.values())


def run(seeds: range, people: int = 1000) -> dict[str, list[Score]]:
    results: dict[str, list[Score]] = defaultdict(list)
    for seed in seeds:
        contacts, truth = make_contacts(seed, people)
        found = match(contacts)
        results["This project, automatic"].append(score(found.groups, truth, len(found.review)))
        # The same data again, when a person has answered every question correctly.
        same = [(p.a, p.b) for p in found.review if truth[p.a] == truth[p.b]]
        different = [(p.a, p.b) for p in found.review if truth[p.a] != truth[p.b]]
        answered = match(contacts, same, different)
        results["This project, after review"].append(
            score(answered.groups, truth, len(answered.review))
        )
        for label, fields in {
            "Same personal number": ("token",),
            "Same personal number or email": ("token", "email"),
            "Same personal number, email or phone": ("token", "email", "phone"),
        }.items():
            results[label].append(score(joined_by(contacts, *fields), truth))
    return results


def main(seeds: range = range(1000, 1010), people: int = 1000) -> None:
    print(f"{people} invented customers, average of {len(seeds)} rounds (lowest to highest)\n")
    print(f"{'Method':<38}{'Precision':<24}{'Recall':<24}{'Customers':<12}To review")
    for label, scores in run(seeds, people).items():
        cells = []
        for name in ("precision", "recall"):
            values = [getattr(s, name) for s in scores]
            cells.append(f"{statistics.mean(values):.1%} ({min(values):.1%}-{max(values):.1%})")
        customers = round(statistics.mean(s.customers for s in scores))
        review = round(statistics.mean(s.review for s in scores))
        print(f"{label:<38}{cells[0]:<24}{cells[1]:<24}{customers:<12}{review}")


if __name__ == "__main__":
    main()
