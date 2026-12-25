"""``allocate_cents`` by its SDK names, against the criteria of #1214.

Rounding, ties and refused input are tested in ``tempest-common``
(``tests/money/test_allocation.py``). What is here is what the issue asks of
whoever imports it from the SDK.
"""

from __future__ import annotations

import random

import tempest_fastapi_sdk.wallet as wallet
from tempest_fastapi_sdk.utils import allocate_cents

CASES: int = 20_000
"""Random divisions checked by the property tests."""


def random_divisions() -> list[tuple[int, list[int]]]:
    """Return totals and weights of every size, always the same ones.

    Returns:
        list[tuple[int, list[int]]]: The total in cents and the weights, with
        at least one positive weight.
    """
    source = random.Random(1214)
    divisions: list[tuple[int, list[int]]] = []
    while len(divisions) < CASES:
        largest = source.choice([1, 3, 100, 10_000, 10**9])
        weights = [source.randint(0, largest) for _ in range(source.randint(1, 12))]
        if any(weights):
            total = source.randint(0, source.choice([1, 100, 10_000, 10**12]))
            divisions.append((total, weights))
    return divisions


def test_the_shares_always_add_up_to_the_total() -> None:
    wrong = [
        (total, weights)
        for total, weights in random_divisions()
        if sum(allocate_cents(total, weights)) != total
    ]

    assert wrong == []


def test_the_same_input_gives_the_same_result() -> None:
    first = [allocate_cents(total, weights) for total, weights in random_divisions()]
    second = [allocate_cents(total, weights) for total, weights in random_divisions()]

    assert first == second


def test_a_tie_goes_to_the_earlier_item_and_a_zero_weight_gets_zero() -> None:
    assert allocate_cents(100, [1, 1, 1]) == [34, 33, 33]
    assert allocate_cents(180, [5_000, 2_500, 0]) == [120, 60, 0]


def test_the_wallet_exports_it_next_to_split_net() -> None:
    assert {"allocate_cents", "split_net"} <= set(wallet.__all__)
    assert wallet.allocate_cents is allocate_cents
