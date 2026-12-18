"""Unit tests for the live solar / grid charging split (fw discussion #10). HA-free.
Run:  py tests/test_power_split.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "custom_components", "wallbox_gateway"))
import power_split as P  # noqa: E402

CASES = []
def case(fn):
    CASES.append(fn); return fn


def near(a, b):
    return a is not None and abs(a - b) < 1e-9


@case
def test_all_solar_when_surplus_covers_the_car():
    s, g = P.split_kw(7.0, 8.9)
    assert near(s, 7.0) and near(g, 0.0)
    s, g = P.split_kw(2.4, 2.4)
    assert near(s, 2.4) and near(g, 0.0)


@case
def test_grid_makes_up_the_shortfall():
    s, g = P.split_kw(7.0, 2.5)
    assert near(s, 2.5) and near(g, 4.5)


@case
def test_no_surplus_is_all_grid():
    s, g = P.split_kw(3.6, 0.0)
    assert near(s, 0.0) and near(g, 3.6)


@case
def test_not_charging_is_zero_both_ways():
    s, g = P.split_kw(0.0, 4.9)
    assert near(s, 0.0) and near(g, 0.0)


@case
def test_negative_inputs_clamp():
    s, g = P.split_kw(-1.0, -2.0)
    assert near(s, 0.0) and near(g, 0.0)


@case
def test_unknown_inputs_give_unknown():
    assert P.split_kw(None, 3.0) == (None, None)
    assert P.split_kw(3.0, None) == (None, None)


def main():
    for fn in CASES:
        fn(); print(f"  ok  {fn.__name__}")
    print(f"\n{len(CASES)}/{len(CASES)} passed")


if __name__ == "__main__":
    main()
