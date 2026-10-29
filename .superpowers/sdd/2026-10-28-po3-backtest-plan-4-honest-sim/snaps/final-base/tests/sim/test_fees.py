import pytest

from po3bt.sim.fees import bet_result, break_even, entry_price, entry_quote, fee_per_share


def test_fee_per_share_current_crypto_schedule():
    assert fee_per_share(0.5, 0.07, 1, True) == pytest.approx(0.0175)


def test_fee_per_share_old_schedule():
    assert fee_per_share(0.5, 0.25, 2, True) == pytest.approx(0.015625)


def test_fee_per_share_disabled_is_zero():
    assert fee_per_share(0.5, 0.07, 1, False) == 0


def test_fee_per_share_is_symmetric_around_half():
    assert fee_per_share(0.2, 0.07, 1, True) == pytest.approx(fee_per_share(0.8, 0.07, 1, True))


def test_break_even_adds_fee_to_price():
    assert break_even(0.51, fee_per_share(0.51, 0.07, 1, True)) == pytest.approx(0.527493, abs=1e-6)


def test_entry_price_up_adds_premium():
    pts = [(100, 0.495), (200, 0.6)]

    assert entry_price(pts, decision_ts=150, side=+1) == pytest.approx(0.505)


def test_entry_price_down_uses_complement_plus_premium():
    pts = [(100, 0.495), (200, 0.6)]

    assert entry_price(pts, decision_ts=150, side=-1) == pytest.approx(0.515)


def test_entry_price_stale_point_returns_none():
    assert entry_price([(10, 0.5)], decision_ts=200, side=1) is None


def test_entry_price_age_equal_to_max_age_is_not_stale():
    assert entry_price([(80, 0.5)], decision_ts=200, side=1) == pytest.approx(0.51)


def test_entry_price_age_just_over_max_age_is_stale():
    assert entry_price([(79, 0.5)], decision_ts=200, side=1) is None


def test_entry_price_caps_at_cap():
    assert entry_price([(100, 0.985)], 150, 1) == 0.99


def test_entry_price_unsorted_points_use_latest_not_after_decision():
    pts = [(200, 0.9), (100, 0.495), (140, 0.4), (160, 0.7)]

    assert entry_price(pts, decision_ts=150, side=+1) == pytest.approx(0.41)


def test_entry_price_point_exactly_at_decision_is_used():
    pts = [(150, 0.3), (100, 0.9)]

    assert entry_price(pts, decision_ts=150, side=+1) == pytest.approx(0.31)


def test_entry_price_no_point_at_or_before_decision_returns_none():
    assert entry_price([(200, 0.5), (300, 0.6)], decision_ts=150, side=1) is None


def test_entry_price_empty_points_returns_none():
    assert entry_price([], decision_ts=150, side=1) is None


@pytest.mark.parametrize("side", [0, 2, -2])
def test_entry_price_invalid_side_raises(side):
    with pytest.raises(ValueError):
        entry_price([(100, 0.5)], decision_ts=150, side=side)


def test_entry_price_invalid_side_raises_even_without_points():
    with pytest.raises(ValueError):
        entry_price([], decision_ts=150, side=0)


def test_entry_price_non_positive_price_returns_none():
    assert entry_price([(100, 1.0)], 150, -1, premium=0.0) is None
    assert entry_price([(100, 0.0)], 150, 1, premium=0.0) is None


def test_entry_price_negative_premium_can_still_be_positive():
    assert entry_price([(100, 0.5)], 150, 1, premium=-0.1) == pytest.approx(0.4)


def test_entry_quote_returns_age():
    pts = [(100, 0.495), (200, 0.6)]

    price, age_s = entry_quote(pts, decision_ts=150, direction=+1, premium=0.01)

    assert price == pytest.approx(0.505)
    assert age_s == 50
    assert type(age_s) is int


@pytest.mark.parametrize(
    ("points", "decision_ts", "direction", "expected"),
    [
        ([(100, 0.495), (200, 0.6)], 150, -1, (0.515, 50)),  # Down pays 1 - p_up
        ([(150, 0.3), (100, 0.9)], 150, 1, (0.31, 0)),  # a point at the decision is 0 s old
        ([(80, 0.5)], 200, 1, (0.51, 120)),  # exactly max_age old is still fresh
        ([(200, 0.9), (100, 0.495), (140, 0.4), (160, 0.7)], 150, 1, (0.41, 10)),  # unsorted
        ([(100, 0.985)], 150, 1, (0.99, 50)),  # capped at cap; the age is still reported
    ],
)
def test_entry_quote_prices_the_latest_point_and_reports_its_age(
    points, decision_ts, direction, expected
):
    price, age_s = entry_quote(points, decision_ts, direction, 0.01)

    assert (price, age_s) == (pytest.approx(expected[0]), expected[1])


@pytest.mark.parametrize(
    ("points", "decision_ts", "direction", "premium"),
    [
        ([(79, 0.5)], 200, 1, 0.01),  # over max_age old
        ([(200, 0.5), (300, 0.6)], 150, 1, 0.01),  # every point is after the decision
        ([], 150, 1, 0.01),
        ([(100, 1.0)], 150, -1, 0.0),  # a price of 0 is not tradable
    ],
)
def test_entry_quote_without_a_tradable_point_returns_none(
    points, decision_ts, direction, premium
):
    assert entry_quote(points, decision_ts, direction, premium) is None


def test_entry_quote_honours_cap_and_max_age():
    assert entry_quote([(100, 0.5)], 150, 1, 0.01, cap=0.4) == (0.4, 50)
    assert entry_quote([(100, 0.5)], 150, 1, 0.01, max_age=49) is None


def test_entry_quote_fractional_age_just_over_max_age_is_stale():
    assert entry_quote([(79.5, 0.5)], decision_ts=200, direction=1, premium=0.01) is None


def test_entry_quote_fractional_age_within_max_age_reports_whole_seconds():
    price, age_s = entry_quote([(80.5, 0.5)], decision_ts=200, direction=1, premium=0.01)

    assert (price, age_s) == (pytest.approx(0.51), 119)
    assert type(age_s) is int


@pytest.mark.parametrize("direction", [0, 2, -2])
def test_entry_quote_invalid_direction_raises(direction):
    with pytest.raises(ValueError, match="direction"):
        entry_quote([(100, 0.5)], 150, direction, 0.01)


ENTRY_CASES = [
    ([(100, 0.495), (200, 0.6)], 150, 1, {}, 0.505),
    ([(100, 0.495), (200, 0.6)], 150, -1, {}, 0.515),
    ([(10, 0.5)], 200, 1, {}, None),
    ([(80, 0.5)], 200, 1, {}, 0.51),
    ([(79.5, 0.5)], 200, 1, {}, None),  # 120.5 s old: stale, as before entry_quote existed
    ([(100, 0.985)], 150, 1, {}, 0.99),
    ([(100, 0.5)], 150, 1, {"premium": 0.03, "cap": 0.52}, 0.52),
    ([(100, 0.5)], 150, 1, {"max_age": 49}, None),
    ([(100, 1.0)], 150, -1, {"premium": 0.0}, None),
    ([(100, 0.5)], 150, 1, {"premium": -0.1}, 0.4),
    ([], 150, 1, {}, None),
]


@pytest.mark.parametrize(("points", "decision_ts", "side", "options", "expected"), ENTRY_CASES)
def test_entry_price_unchanged(points, decision_ts, side, options, expected):
    quote = entry_quote(points, decision_ts, side, **{"premium": 0.01, **options})

    price = entry_price(points, decision_ts, side, **options)

    assert price == (None if expected is None else pytest.approx(expected))
    assert price == (None if quote is None else quote[0])


def test_bet_result_win_after_fees():
    assert bet_result(10, 0.5, 0.0175, True) == pytest.approx(10 / 0.5 - 10 - 20 * 0.0175)


def test_bet_result_loss_loses_stake_and_fees():
    assert bet_result(10, 0.5, 0.0175, False) == pytest.approx(-10 - 20 * 0.0175)


def test_bet_result_no_fees_win_and_loss():
    assert bet_result(10, 0.25, 0.0, True) == pytest.approx(30.0)
    assert bet_result(10, 0.25, 0.0, False) == pytest.approx(-10.0)
