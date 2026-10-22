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


def bet_result(stake: float, price: float, fee_ps: float, won: bool) -> float:
    """Net PnL of a bet: payout of 1 per share if won, minus stake and per-share fees."""
    shares = stake / price
    payout = shares if won else 0.0
    return payout - stake - shares * fee_ps


def break_even(price: float, fee_ps: float) -> float:
    """Win probability at which a bet at price with per-share fee_ps has zero expected PnL."""
    return price + fee_ps
