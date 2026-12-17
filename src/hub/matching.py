"""Decide which contact records belong to the same customer.

The method is probabilistic record linkage (Fellegi and Sunter, 1969). Each field that agrees
or disagrees is evidence for or against, and its weight depends on two questions:

  m: how often does the field look like this when it is the same person?
  u: how often does it look like this for two people picked at random?

A rare last name is stronger evidence than a common one, because u is the share of people with
that name. The values of m are learned from the data with the EM algorithm. Where both records
have a personal number the answer is already known, so those pairs teach the model how much
names, phones and emails vary for one person.

Some things are not left to probability. Two different personal numbers are never the same
person. And different first names are never joined automatically: a family often shares last
name, phone and address, which would otherwise look like overwhelming evidence.
"""

import math
import random
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import combinations

from rapidfuzz.distance import JaroWinkler

SAME, SIMILAR, DIFFERENT = "same", "similar", "different"
FIELDS = ("first_name", "last_name", "email", "phone", "postal_code")
SIMILAR_FROM = 0.88  # Jaro-Winkler similarity, from 0 to 1
AUTOMATIC = 0.99  # join without asking
REVIEW = 0.50  # ask a person
EM_ROUNDS = 30

# Starting values, and the weight they keep when there is little data to learn from.
START = {
    "first_name": {SAME: 0.90, SIMILAR: 0.07, DIFFERENT: 0.03},
    "last_name": {SAME: 0.90, SIMILAR: 0.07, DIFFERENT: 0.03},
    "email": {SAME: 0.85, SIMILAR: 0.00, DIFFERENT: 0.15},
    "phone": {SAME: 0.85, SIMILAR: 0.03, DIFFERENT: 0.12},
    "postal_code": {SAME: 0.85, SIMILAR: 0.00, DIFFERENT: 0.15},
}
START_WEIGHT = 20


@dataclass(frozen=True)
class Contact:
    """One spelling of a customer's details in one source, and the orders that use it."""

    orders: tuple[str, ...]
    first_name: str | None = None
    last_name: str | None = None
    email: str | None = None
    phone: str | None = None
    postal_code: str | None = None
    token: str | None = None


@dataclass(frozen=True)
class Pair:
    a: int
    b: int
    probability: float
    reason: str = ""


@dataclass
class Result:
    groups: list[list[int]]  # indexes into the list of contacts
    review: list[Pair]
    learned: dict[str, dict[str, float]] = field(default_factory=dict)


def match(
    contacts: list[Contact],
    same: Iterable[tuple[int, int]] = (),
    different: Iterable[tuple[int, int]] = (),
) -> Result:
    """Group the contacts by customer. "same" and "different" are decisions made by people."""
    folded = [_fold(contact) for contact in contacts]
    model = _Model(folded, contacts)
    levels = {
        pair: _compare(folded[pair[0]], folded[pair[1]]) for pair in _candidates(contacts, folded)
    }
    model.learn(levels)

    groups = _Groups(contacts, folded, different)
    by_token: dict[str, int] = {}
    for index, contact in enumerate(contacts):
        if contact.token:
            groups.join(by_token.setdefault(contact.token, index), index)
    for a, b in same:
        if not groups.impossible(a, b):
            groups.join(a, b)

    scored = [Pair(a, b, model.probability(a, b, found)) for (a, b), found in levels.items()]
    scored.sort(key=lambda pair: (-pair.probability, pair.a, pair.b))
    unsure = []
    for pair in scored:
        if pair.probability < REVIEW:
            break
        if pair.probability >= AUTOMATIC and _safe(levels[pair.a, pair.b]):
            if groups.together(pair.a, pair.b) or not groups.conflict(pair.a, pair.b):
                groups.join(pair.a, pair.b)
                continue
        unsure.append(pair)

    # Ask once per pair of groups, and only when the answer could change something.
    review, asked = [], set()
    for pair in unsure:
        key = frozenset((groups.find(pair.a), groups.find(pair.b)))
        if len(key) == 1 or key in asked or groups.impossible(pair.a, pair.b):
            continue
        asked.add(key)
        review.append(Pair(pair.a, pair.b, pair.probability, _reason(levels[pair.a, pair.b])))
    return Result(groups.lists(), review, model.m)


def _safe(levels: dict[str, str]) -> bool:
    """Rules against joining relatives, however high the probability is.

    The first name must be the same. If it is only similar, like Johan and Johanna, the phone
    or email must be the same too, because relatives share last name and address.
    """
    first_name = levels.get("first_name")
    contact = SAME in (levels.get("phone"), levels.get("email"))
    return first_name == SAME or (first_name == SIMILAR and contact)


def _fold(contact: Contact) -> dict[str, str | None]:
    """Compare without capitals and accents, because web forms often drop the dots in å, ä, ö."""

    def fold(value: str | None) -> str | None:
        if not value:
            return None
        plain = unicodedata.normalize("NFKD", value.casefold())
        return "".join(c for c in plain if not unicodedata.combining(c)) or None

    return {name: fold(getattr(contact, name)) for name in FIELDS}


def _compare(a: dict, b: dict) -> dict[str, str]:
    """How each field compares. A field that is missing on either side says nothing."""
    return {name: _level(name, a[name], b[name]) for name in FIELDS if a[name] and b[name]}


def _level(name: str, a: str, b: str) -> str:
    if a == b:
        return SAME
    if name in ("postal_code", "email"):
        # An address often contains the name, so a similar one repeats what the name already
        # said: anna.berg1 and anna.berg2 are usually two people.
        return DIFFERENT
    if name == "phone":
        # One wrong digit, or two digits that changed places.
        wrong = [i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y]
        swapped = len(wrong) == 2 and wrong[1] == wrong[0] + 1 and sorted(a) == sorted(b)
        return SIMILAR if len(a) == len(b) and (len(wrong) == 1 or swapped) else DIFFERENT
    if name == "first_name" and (a[0] == b[0] and min(len(a.rstrip(".")), len(b.rstrip("."))) == 1):
        return SIMILAR  # "A." and "Anna"
    if name in ("first_name", "last_name"):
        # "Anna" and "Anna Karin", "Berg" and "Berg-Holm"
        parts_a, parts_b = (set(x.replace("-", " ").split()) for x in (a, b))
        if parts_a < parts_b or parts_b < parts_a:
            return SIMILAR
    return SIMILAR if JaroWinkler.similarity(a, b) >= SIMILAR_FROM else DIFFERENT


def _candidates(contacts: list[Contact], folded: list[dict]) -> set[tuple[int, int]]:
    """Only compare contacts that share something. All possible pairs would be far too many."""
    blocks: dict[tuple, list[int]] = defaultdict(list)
    for index, (contact, f) in enumerate(zip(contacts, folded, strict=True)):
        first, last = f["first_name"], f["last_name"]
        keys = [("token", contact.token), ("phone", f["phone"]), ("email", f["email"])]
        if first and last:
            keys += [("name", first, last[:3]), ("name", first[0], last)]
        if f["postal_code"] and first:
            keys.append(("place", f["postal_code"], first[0]))
        if f["phone"] and first:
            keys.append(("phone end", f["phone"][-4:], first[0]))
        for key in keys:
            if all(key):
                blocks[key].append(index)
    return {pair for members in blocks.values() for pair in combinations(members, 2)}


class _Model:
    def __init__(self, folded: list[dict], contacts: list[Contact]):
        self.folded = folded
        self.contacts = contacts
        self.size = len(folded)
        self.m = {name: dict(levels) for name, levels in START.items()}
        self.share = {}
        for name in FIELDS:
            values = Counter(f[name] for f in folded if f[name])
            total = sum(values.values())
            self.share[name] = {value: count / total for value, count in values.items()}
        self.u = self._chance_levels()
        self.prior = 1 / max(self.size, 2)

    def _chance_levels(self) -> dict[str, dict[str, float]]:
        """How often random pairs are similar or different, from a sample."""
        rng = random.Random(0)
        counts = {name: Counter() for name in FIELDS}
        if self.size > 1:
            for _ in range(20_000):
                a, b = rng.sample(range(self.size), 2)
                for name, level in _compare(self.folded[a], self.folded[b]).items():
                    counts[name][level] += 1
        return {
            name: {level: (found[level] + 1) / (found.total() + 3) for level in START[name]}
            for name, found in counts.items()
        }

    def _chance(self, name: str, level: str, a: int) -> float:
        """The probability of this level for two different people."""
        if level != SAME:
            return self.u[name][level]
        if name in ("phone", "email"):
            # One person's details appear many times here, which says nothing about how often
            # different people share them. One chance hit per contact is a careful guess.
            return 1 / self.size
        return self.share[name][self.folded[a][name]]

    def probability(self, a: int, b: int, levels: dict[str, str]) -> float:
        known = self._known(a, b)
        if known is not None:
            return known
        odds = math.log(self.prior / (1 - self.prior))
        for name, level in levels.items():
            odds += math.log(max(self.m[name][level], 1e-6) / self._chance(name, level, a))
        return 1 / (1 + math.exp(-max(min(odds, 500), -500)))

    def _known(self, a: int, b: int) -> float | None:
        one, other = self.contacts[a].token, self.contacts[b].token
        return float(one == other) if one and other else None

    def learn(self, pairs: dict[tuple[int, int], dict[str, str]]) -> None:
        """Alternate between guessing which pairs match and updating m from those guesses."""
        everyone = self.size * (self.size - 1) / 2
        for _ in range(EM_ROUNDS if pairs else 0):
            found = {name: Counter() for name in FIELDS}
            matches = 0.0
            for (a, b), levels in pairs.items():
                weight = self.probability(a, b, levels)
                # Families would teach the model that first names change all the time.
                if self._known(a, b) is None and levels.get("first_name") == DIFFERENT:
                    weight = 0.0
                matches += weight
                for name, level in levels.items():
                    found[name][level] += weight
            # Pairs that share nothing were never compared, but they still count as non-matches.
            self.prior = min(max(matches / everyone, 1e-9), 0.5)
            for name, start in START.items():
                total = found[name].total() + START_WEIGHT
                self.m[name] = {
                    level: (found[name][level] + START_WEIGHT * value) / total
                    for level, value in start.items()
                }


class _Groups:
    """Contacts that are joined step by step, with the rules for what can never be joined."""

    def __init__(self, contacts: list[Contact], folded: list[dict], different: Iterable):
        self.parent = list(range(len(contacts)))
        self.members = [[index] for index in range(len(contacts))]
        self.contacts = contacts
        self.folded = folded
        self.different = {frozenset(pair) for pair in different}

    def find(self, index: int) -> int:
        while self.parent[index] != index:
            self.parent[index] = self.parent[self.parent[index]]
            index = self.parent[index]
        return index

    def together(self, a: int, b: int) -> bool:
        return self.find(a) == self.find(b)

    def join(self, a: int, b: int) -> None:
        a, b = sorted((self.find(a), self.find(b)))
        if a != b:
            self.parent[b] = a
            self.members[a] += self.members[b]
            self.members[b] = []

    def _cross(self, a: int, b: int) -> Iterable[tuple[int, int]]:
        return ((x, y) for x in self.members[self.find(a)] for y in self.members[self.find(b)])

    def impossible(self, a: int, b: int) -> bool:
        """Two personal numbers, or a person has already said that they are different."""
        return any(
            frozenset((x, y)) in self.different
            or (
                self.contacts[x].token
                and self.contacts[y].token
                and self.contacts[x].token != self.contacts[y].token
            )
            for x, y in self._cross(a, b)
        )

    def conflict(self, a: int, b: int) -> bool:
        """Also stop chains: "A. Berg" fits both Anna and Anders, but must not join them."""
        return self.impossible(a, b) or any(
            _compare(self.folded[x], self.folded[y]).get("first_name") == DIFFERENT
            for x, y in self._cross(a, b)
        )

    def lists(self) -> list[list[int]]:
        return [sorted(members) for members in self.members if members]


def _reason(levels: dict[str, str]) -> str:
    parts = []
    for level in (SAME, SIMILAR, DIFFERENT):
        names = [name.replace("_", " ") for name in FIELDS if levels.get(name) == level]
        if names:
            parts.append(f"{level} {', '.join(names)}")
    return "; ".join(parts)
