import pytest

from po3bt.timeutil import ny_hour, ny_minutes, ny_weekday, regime_of, session_of

# 2026-08-07 00:00Z and 2026-08-14 00:00Z
CUTOVER_1 = 1786060800
CUTOVER_2 = 1786665600


def test_ny_minutes_edt():
    # 2026-10-21 09:30Z = 05:30 EDT
    assert ny_minutes(1792575000) == 5 * 60 + 30


def test_ny_minutes_est_previous_day():
    # 2026-01-01 00:00Z = 19:00 EST on Dec 31
    assert ny_minutes(1767225600) == 19 * 60


def test_session_london():
    assert session_of(1792575000) == "London"


def test_session_asia_wraps_midnight():
    assert session_of(1767225600) == "Asia"


def test_session_outside_windows_is_none():
    # 2026-10-21 20:30Z = 16:30 EDT
    assert session_of(1792614600) is None


# 2026-10-21 is EDT (UTC-4), so NY local time = UTC - 4h.
@pytest.mark.parametrize(
    ("ts", "expected"),
    [
        (1792558800, "Asia"),  # 01:00 NY (05:00Z): post-midnight side of the Asia wrap
        (1792564140, "Asia"),  # 02:29 NY (06:29Z): last minute of Asia
        (1792564200, "London"),  # 02:30 NY (06:30Z): Asia end exclusive, London start
        (1792580340, "London"),  # 06:59 NY (10:59Z): last minute of London
        (1792580400, "NY"),  # 07:00 NY (11:00Z): London end exclusive, NY start
        (1792612800, None),  # 16:00 NY (20:00Z): NY end exclusive
    ],
)
def test_session_midnight_wrap_and_exclusive_ends(ts, expected):
    assert session_of(ts) == expected


def test_dst_fall_back_hour_repeats():
    # 2026-11-01 05:30Z = 01:30 EDT and 06:30Z = 01:30 EST
    assert ny_hour(1793511000) == 1
    assert ny_hour(1793514600) == 1


def test_ny_weekday_sunday_is_six():
    assert ny_weekday(1793511000) == 6


def test_regime_5m_before_first_cutover():
    assert regime_of(CUTOVER_1 - 1, "5m") == "single-price"


def test_regime_5m_between_cutovers():
    assert regime_of(CUTOVER_1, "5m") == "twap30"


def test_regime_5m_after_second_cutover():
    assert regime_of(CUTOVER_2, "5m") == "twap60"


def test_regime_15m_before_first_cutover():
    assert regime_of(CUTOVER_1 - 1, "15m") == "single-price"


def test_regime_15m_after_first_cutover():
    assert regime_of(CUTOVER_1, "15m") == "twap60"


def test_regime_1h_is_binance():
    assert regime_of(0, "1h") == "binance-1h"


def test_regime_unknown_duration_raises():
    with pytest.raises(ValueError):
        regime_of(CUTOVER_1, "4h")
