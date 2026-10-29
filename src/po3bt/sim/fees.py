from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Fill:
    """Price paid per share and the second of the quote or trade that set it."""

    price: float
    quote_ts: int


def fee_per_share(p: float, rate: float, exponent: float, enabled: bool) -> float:
    """Taker fee per share: rate * (p * (1 - p)) ** exponent; 0 when fees are disabled."""
    if not enabled:
        return 0.0
    return rate * (p * (1.0 - p)) ** exponent


def entry_quote(
    points: list[tuple[int, float]],
    decision_ts: int,
    direction: int,
    premium: float,
    cap: float = 0.99,
    max_age: int = 120,
) -> tuple[float, int] | None:
    """(price, age_s) of one share of the chosen side at decision_ts; None without a tradable quote.

    points are (t, p_up) and may be unsorted. The latest point with t <= decision_ts is used;
    it is stale (None) when decision_ts - t exceeds max_age seconds, and age_s is that age in
    whole seconds, truncated. direction +1 = Up (price p), -1 = Down (price 1 - p). The
    premium models crossing the spread, and the price is capped at cap.
    """
    if direction not in (1, -1):
        raise ValueError(f"direction must be +1 (Up) or -1 (Down), got {direction!r}")
    candidates = [(t, p) for t, p in points if t <= decision_ts]
    if not candidates:
        return None
    t, p_up = max(candidates, key=lambda point: point[0])
    if decision_ts - t > max_age:
        return None
    price = min((p_up if direction == 1 else 1.0 - p_up) + premium, cap)
    if price <= 0:
        return None
    return price, int(decision_ts - t)


def entry_price(
    points: list[tuple[int, float]],
    decision_ts: int,
    side: int,
    premium: float = 0.01,
    cap: float = 0.99,
    max_age: int = 120,
) -> float | None:
    """Price paid for one share of the chosen side at decision_ts, or None if no tradable quote.

    The price of entry_quote, without the quote's age.
    """
    quote = entry_quote(points, decision_ts, side, premium, cap, max_age)
    return None if quote is None else quote[0]


def _side_price(p_up: float, direction: int, premium: float, cap: float) -> float | None:
    price = min((p_up if direction == 1 else 1.0 - p_up) + premium, cap)
    return price if price > 0 else None


def next_quote_fill(
    points: list[tuple[int, float]],
    decision_ts: int,
    direction: int,
    premium: float,
    cap: float = 0.99,
    latency_s: int = 2,
    max_wait_s: int = 90,
) -> Fill | None:
    """Fill at the first quote at or after decision_ts + latency_s; None if none comes in time.

    points are (t, p_up) and may be unsorted. The quote must lie in
    [decision_ts + latency_s, decision_ts + latency_s + max_wait_s], both ends inclusive; the
    earliest one is used, and of several in the same second the one that comes last in points.
    direction +1 = Up (price p), -1 = Down (price 1 - p). The premium models crossing the
    spread, the price is capped at cap, and a non-positive price gives None.
    """
    if direction not in (1, -1):
        raise ValueError(f"direction must be +1 (Up) or -1 (Down), got {direction!r}")
    start = decision_ts + latency_s
    window = [(t, p) for t, p in points if start <= t <= start + max_wait_s]
    if not window:
        return None
    first_ts = min(t for t, _ in window)
    p_up = [p for t, p in window if t == first_ts][-1]
    price = _side_price(p_up, direction, premium, cap)
    return None if price is None else Fill(price, first_ts)


def last_quote_fill(
    points: list[tuple[int, float]],
    decision_ts: int,
    direction: int,
    premium: float,
    cap: float = 0.99,
    max_age: int = 120,
) -> Fill | None:
    """Fill at the last quote at or before decision_ts: entry_quote with the quote's time.

    This looks at a price that was already stale at the decision, so it is optimistic; it is
    kept as the baseline the other fills are compared with.
    """
    quote = entry_quote(points, decision_ts, direction, premium, cap, max_age)
    return None if quote is None else Fill(quote[0], decision_ts - quote[1])


def trades_fill(
    trades: Sequence[tuple[int, int, str, float, float]],
    decision_ts: int,
    direction: int,
    stake: float,
    latency_s: int = 2,
    fill_window_s: int = 10,
) -> Fill | None:
    """Fill by walking real buys until stake dollars are spent; None without enough volume.

    A trade is (t, outcome, side, price, size) with outcome 1 = Up, 0 = Down and side "BUY" or
    "SELL". Only buys of the bet's outcome in [decision_ts + latency_s, that + fill_window_s],
    both ends inclusive, count. They are taken in order of t (input order within a second);
    the last one needed contributes only remaining / price shares. The price is the average,
    stake / shares, and quote_ts is the time of the last trade used.
    """
    if direction not in (1, -1):
        raise ValueError(f"direction must be +1 (Up) or -1 (Down), got {direction!r}")
    outcome = 1 if direction == 1 else 0
    start = decision_ts + latency_s
    window = [
        trade
        for trade in trades
        if trade[2] == "BUY" and trade[1] == outcome and start <= trade[0] <= start + fill_window_s
    ]
    remaining = stake
    shares = 0.0
    for t, _, _, price, size in sorted(window, key=lambda trade: trade[0]):
        if price <= 0 or size <= 0:
            continue
        if price * size >= remaining:
            shares += remaining / price
            return Fill(stake / shares, t)
        shares += size
        remaining -= price * size
    return None


def bet_result(stake: float, price: float, fee_ps: float, won: bool) -> float:
    """Net PnL of a bet: payout of 1 per share if won, minus stake and per-share fees."""
    shares = stake / price
    payout = shares if won else 0.0
    return payout - stake - shares * fee_ps


def break_even(price: float, fee_ps: float) -> float:
    """Win probability at which a bet at price with per-share fee_ps has zero expected PnL."""
    return price + fee_ps
