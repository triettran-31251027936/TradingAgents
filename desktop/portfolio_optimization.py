# Portions Copyright 2026 Tauric Research
# SPDX-License-Identifier: Apache-2.0
"""Long-only estimates adapted from Tauric Research's optimize.ts."""

from dataclasses import dataclass
from math import sqrt

import numpy as np

from desktop.benchmark_risk import SESSIONS_PER_YEAR

UPSTREAM = "https://github.com/TauricResearch/TradingAgents/blob/121265d18d467ac717f7af99cb0d669c15d2e73c/src/compute/optimize.ts"
TOLERANCE = 1e-13
END_TOLERANCE = 1e-10
SEARCH_STEPS = 60
LABELS = {
    "min_variance": "Phương sai nhỏ nhất",
    "risk_parity": "Cân bằng đóng góp rủi ro",
    "max_sharpe": "Sharpe cao nhất",
}
SCOPE = (
    "Weights are estimated on shared historical returns using a Ledoit–Wolf covariance. "
    "Max Sharpe and the frontier depend on noisy historical means. The estimates exclude cash "
    "and trading constraints. Use them as research scenarios, never as order sizes, forecasts or limits."
)


def ledoit_wolf(values):
    centered = values - values.mean(axis=0)
    n, count = centered.shape
    sample = centered.T @ centered / n
    target = np.eye(count) * np.trace(sample) / count
    distance = np.square(sample - target).sum() / count
    fourth_moment = np.square(np.square(centered).sum(axis=1)).sum()
    error = (fourth_moment - n * np.square(sample).sum()) / (n * n * count)
    shrinkage = float(np.clip(error / distance, 0, 1)) if distance > 0 else 0.0
    return (1 - shrinkage) * sample + shrinkage * target, shrinkage


def _mean_variance(sigma, means, multiplier, cap, start=None):
    count = len(means)
    if count * cap <= 1 + TOLERANCE:
        return np.full(count, 1 / count)
    weights = np.full(count, 1 / count) if start is None else start.copy()
    held = np.where(weights <= 0, -1, np.where(weights >= cap, 1, 0))
    if not (held == 0).any():
        held[weights.argmax()] = 0
    weights[held < 0] = 0
    weights[held > 0] = cap
    tolerance = TOLERANCE * max(np.diag(sigma).max(), multiplier * abs(means).max())
    for _ in range(1000):
        free = np.flatnonzero(held == 0)
        fixed = np.flatnonzero(held)
        budget = 1 - weights[fixed].sum()
        rhs = multiplier * means[free] - sigma[np.ix_(free, fixed)] @ weights[fixed]
        sub = sigma[np.ix_(free, free)]
        target = np.full(len(free), budget / len(free))
        if len(free) > 1:
            identity = np.eye(len(free))
            basis, _ = np.linalg.qr(identity[:, 1:] - identity[:, [0]])
            eigenvalues, directions = np.linalg.eigh(basis.T @ sub @ basis)
            floor = TOLERANCE * np.diag(sigma).max()
            rotation = basis @ directions
            target += rotation @ ((rotation.T @ (rhs - sub @ target)) / np.maximum(eigenvalues, floor))
        nu = float((sub @ target - rhs).mean())
        move = target - weights[free]
        room = np.full(len(free), np.inf)
        np.divide(cap - weights[free], move, out=room, where=move > 0)
        np.divide(weights[free], -move, out=room, where=move < 0)
        blocker = int(room.argmin())
        step = room[blocker] if len(free) > 1 else 1
        if step < 1:
            weights[free] += step * move
            index = free[blocker]
            held[index] = 1 if move[blocker] > 0 else -1
            weights[index] = cap if held[index] > 0 else 0
            continue
        weights[free] = target
        gradient = sigma @ weights - multiplier * means
        pull = np.where(held != 0, held * (gradient - nu), 0)
        release = int(pull.argmax())
        if pull[release] <= tolerance:
            if (weights < -1e-9).any() or (weights > cap + 1e-9).any():
                raise ValueError("Mean–variance solver did not produce feasible weights.")
            return np.clip(weights, 0, cap)
        held[release] = 0
    raise ValueError("Mean–variance solver did not converge.")


@dataclass(frozen=True)
class Solution:
    multiplier: float
    weights: np.ndarray
    gain: float


def _same_bounds(a, b, cap):
    return np.array_equal(a.weights <= 0, b.weights <= 0) and np.array_equal(a.weights >= cap, b.weights >= cap)


def _target_weights(target, first, last, cap, solve):
    low, high = first, last
    for _ in range(SEARCH_STEPS):
        if _same_bounds(low, high, cap):
            break
        mid = solve((low.multiplier + high.multiplier) / 2, low)
        if mid.gain < target:
            low = mid
        else:
            high = mid
    if high.gain <= low.gain:
        return high.weights
    return low.weights + (high.weights - low.weights) * ((target - low.gain) / (high.gain - low.gain))


def _maximum_sharpe(sigma, first, last, risk_free, solve):
    if last.gain <= risk_free:
        return None

    def score(solution):
        variance = float(solution.weights @ sigma @ solution.weights)
        return (solution.gain - risk_free) / sqrt(variance) if variance > 0 else -np.inf

    ratio = (sqrt(5) - 1) / 2
    low, high = 0.0, last.multiplier
    left = solve(high - ratio * (high - low), first)
    right = solve(low + ratio * (high - low), left)
    for _ in range(SEARCH_STEPS):
        rises = right.gain - left.gain > END_TOLERANCE * (abs(left.gain) + abs(right.gain))
        if rises and score(right) > score(left):
            low, left = left.multiplier, right
            right = solve(low + ratio * (high - low), left)
        else:
            high, right = right.multiplier, left
            left = solve(high - ratio * (high - low), right)
        if high - low <= TOLERANCE * last.multiplier:
            break
    return max((first, last, left, right), key=score).weights


def _variance_shares(sigma, weights):
    contribution = weights * (sigma @ weights)
    variance = contribution.sum()
    isolated = np.square(weights) @ np.diag(sigma)
    return contribution / variance if variance > 1e-12 * isolated else None


def _risk_parity(sigma):
    diagonal = np.diag(sigma)
    y = 1 / np.sqrt(diagonal)
    count = len(y)
    for _ in range(10_000):
        moved = 0.0
        for i, own in enumerate(diagonal):
            others = sigma[i] @ y - own * y[i]
            next_value = (-others + sqrt(others**2 + 4 * own / count)) / (2 * own)
            moved = max(moved, abs(next_value - y[i]) / next_value)
            y[i] = next_value
        if moved <= TOLERANCE:
            break
    weights = y / y.sum()
    shares = _variance_shares(sigma, weights)
    return weights if shares is not None and np.allclose(shares, 1 / count, rtol=0, atol=1e-8) else None


def scenarios(daily, *, opening_date, max_weight=None, risk_free_annual_pct=0.0, frontier_points=5):
    """Compare all three upstream methods on the same finite return rows."""
    base = {"scope": SCOPE, "upstream_method": UPSTREAM}
    count = len(daily.columns)
    if not 2 <= count <= 20 or len(daily) < 20:
        return {**base, "status": "unavailable", "reason": "Cần 2–20 mã và ít nhất 20 lợi suất phiên chung."}
    cap = 1.0 if max_weight is None else max_weight
    if not 0 < cap <= 1 or cap * count < 1 - TOLERANCE:
        return {**base, "status": "unavailable", "reason": "Giới hạn tỷ trọng không đủ để tổng tỷ trọng đạt 100%."}
    if not 0 <= risk_free_annual_pct <= 20 or type(frontier_points) is not int or not 0 <= frontier_points <= 10:
        return {**base, "status": "unavailable", "reason": "Lãi suất phi rủi ro hoặc số điểm đường biên ngoài giới hạn."}
    values = daily.to_numpy(dtype=float)
    if not np.isfinite(values).all() or (np.ptp(values, axis=0) == 0).any():
        return {**base, "status": "unavailable", "reason": "Có chuỗi lợi suất không hợp lệ hoặc không biến động."}
    sigma, shrinkage = ledoit_wolf(values)
    means = values.mean(axis=0)
    risk_free = risk_free_annual_pct / 100 / SESSIONS_PER_YEAR

    def solve(multiplier, near=None):
        weights = _mean_variance(sigma, means, multiplier, cap, near.weights if near is not None else None)
        return Solution(multiplier, weights, float(weights @ means))

    try:
        first = solve(0.0)
        spread = np.ptp(means)
        last = solve(1 / spread if spread > 0 else 1.0, first)
        remaining, top = 1.0, 0.0
        for mean in sorted(means, reverse=True):
            take = min(cap, remaining)
            top += take * mean
            remaining -= take
        for _ in range(SEARCH_STEPS):
            if last.gain >= top - END_TOLERANCE * spread:
                break
            last = solve(last.multiplier * 2, last)
        best = _maximum_sharpe(sigma, first, last, risk_free, solve)
        parity = _risk_parity(sigma)
        frontier = [first.weights] if frontier_points else []
        if frontier_points > 1 and last.gain - first.gain > TOLERANCE:
            frontier += [
                _target_weights(target, first, last, cap, solve)
                for target in np.linspace(first.gain, last.gain, frontier_points)[1:-1]
            ] + [last.weights]
    except (ValueError, np.linalg.LinAlgError) as exc:
        return {**base, "status": "unavailable", "reason": str(exc)}

    def point(weights):
        annual_return = float(weights @ means * SESSIONS_PER_YEAR)
        volatility = sqrt(max(0, float(weights @ sigma @ weights * SESSIONS_PER_YEAR)))
        shares = _variance_shares(sigma, weights)
        return {
            "weights": dict(zip(daily.columns, weights.tolist(), strict=True)),
            "variance_shares": dict(zip(daily.columns, shares.tolist(), strict=True)) if shares is not None else None,
            "annualized_mean": annual_return,
            "annualized_volatility": volatility,
            "sharpe": (annual_return - risk_free_annual_pct / 100) / volatility if volatility else None,
        }

    return {
        **base, "status": "available", "from": opening_date, "to": daily.index[-1],
        "returns": len(daily), "shrinkage": shrinkage, "max_weight": max_weight,
        **({"max_weight_applies_to": ["min_variance", "max_sharpe", "frontier"]} if max_weight is not None else {}),
        "risk_free_annual_pct": risk_free_annual_pct, "sessions_per_year": SESSIONS_PER_YEAR,
        "methods": {
            "min_variance": point(first.weights),
            "risk_parity": point(parity) if parity is not None else {"reason": "Chưa hội tụ về phần rủi ro bằng nhau."},
            "max_sharpe": point(best) if best is not None else {"reason": "Không có tổ hợp đạt lợi suất vượt mức phi rủi ro."},
        },
        "frontier": [point(weights) for weights in frontier],
    }
