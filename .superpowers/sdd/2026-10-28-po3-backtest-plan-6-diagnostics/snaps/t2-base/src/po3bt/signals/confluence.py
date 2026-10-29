"""Signal C: bet only when signal A (the PO3 mid reaction) and signal B (SMT) agree."""

from po3bt.signals.combine import TfArrays, decide_arrays


def confluence_decide(
    a: TfArrays,
    b: TfArrays,
    t0: int,
    window_secs: int,
    a_rule: str,
    a_n: int,
    b_rule: str,
    b_n: int,
    k: int,
) -> tuple[int, list[str], list[str], str, int]:
    """Combine A and B into (dir, a_fired, b_fired, reason, b_decision_ts) at t0.

    A must fire at t0, decided by decide_arrays with a_rule and a_n; when it does not, the
    result is (0, [], [], A's reason, t0). B is then decided by decide_arrays with b_rule and
    b_n at t0 and at each of the k market windows before it, t0 - j * window_secs for
    j = 0..k, newest first. The first one whose direction agrees with A wins: b_fired is the
    timeframes B fired at that decision and b_decision_ts its time. A non-signal has t0.

    When no B decision agrees, the reason is "conflict" if one of them was the opposite
    direction and "none" otherwise. k counts market windows, so it does not depend on either
    signal's timeframes. k = 0 reads B at t0 only.
    """
    if k < 0:
        raise ValueError(f"k must be at least 0, got {k}")
    a_dir, a_fired, a_reason = decide_arrays(a, t0, window_secs, a_rule, a_n)
    if a_dir == 0:
        return 0, [], [], a_reason, t0

    opposite = False
    for j in range(k + 1):
        b_ts = t0 - j * window_secs
        b_dir, b_fired, _ = decide_arrays(b, b_ts, window_secs, b_rule, b_n)
        if b_dir == a_dir:
            return a_dir, a_fired, b_fired, "signal", b_ts
        opposite = opposite or b_dir == -a_dir
    return 0, [], [], "conflict" if opposite else "none", t0
