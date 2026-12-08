"""
Counter-based random numbers (no mutable RNG state).

Every random draw is a pure function of (seed, customer_id, day, purpose).
Why this matters: when you replay the same seed under a *different* policy,
the same customer on the same day gets the same underlying random number.
Outcomes only change where a lever changed a probability. That is what makes
"same world, different CEO decisions" comparisons meaningful (common random
numbers) instead of two unrelated random runs.
"""
import math

_MASK = (1 << 64) - 1


def _mix(x: int) -> int:
    """splitmix64 finalizer."""
    x = (x + 0x9E3779B97F4A7C15) & _MASK
    x = ((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9) & _MASK
    x = ((x ^ (x >> 27)) * 0x94D049BB133111EB) & _MASK
    return x ^ (x >> 31)


class P:
    """Draw purposes. One id per decision so draws never collide."""
    ARRIVE = 1
    PLAN = 2
    AUTOPAY = 3
    MU = 4
    FRAIL = 5
    TRIAL_START = 6
    CONVERT = 7
    DIRECT = 8
    CHURN = 9
    PAYFAIL = 10
    RETRY = 11          # + attempt index (11, 12, 13 ...)
    USAGE = 20
    ENG_NOISE = 21
    ENG_SHOCK = 22
    TICKET = 23
    TICKET_CAT = 24
    TICKET_RES = 25
    SWITCH = 26
    WB_PICK = 30
    WB_RESP = 31
    WB_DELAY = 32
    WTP = 33
    ORG_WHEN = 34
    ORG_DEC = 35
    WB_HOLD = 36


class Rng:
    def __init__(self, seed: int):
        self._base = _mix(int(seed) & _MASK)

    def u(self, cid: int, day: int, purpose: int) -> float:
        h = _mix(self._base ^ (cid & _MASK))
        h = _mix(h ^ (day & _MASK))
        h = _mix(h ^ (purpose & _MASK))
        return (h >> 11) / 9007199254740992.0  # 2**53, result in [0, 1)

    def normal(self, cid: int, day: int, purpose: int) -> float:
        u1 = max(self.u(cid, day, purpose), 1e-12)
        u2 = self.u(cid, day, purpose + 1000)
        return math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)

    def poisson(self, lam: float, cid: int, day: int, purpose: int) -> int:
        """Inverse-CDF Poisson from one uniform (fine for lam <= ~40)."""
        if lam <= 0:
            return 0
        u = self.u(cid, day, purpose)
        p = math.exp(-lam)
        c = p
        k = 0
        while u > c and k < 200:
            k += 1
            p *= lam / k
            c += p
        return k
