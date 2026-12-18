"""The start ladder of a direct fixed-volume ModifiedASM2d rating (RATING_START_LADDER_RULE).

A rating that is neither the native export nor the UCT (a sweep's or a screen's direct rating: asm2d_mbr,
asm2d_mbr_aerobic) solves first from the constant start, as it always has. Where that base solve is not optimal, the
plant-state start (``actions._modified_asm2d_plant_state_start``, the native export's and the UCT's first start) is
solved once more on a fresh model, the failed attempt's records carried, where it can be formed. Its failure is the
rating's answer.

Why: the constant start is a fixed guess for one plant (0.06 m3/s, X_H 6 kg/m3, X_AUT 0.1 kg/m3). A fixed-volume MLE
at another solids inventory and anoxic share starts far from it, and IPOPT stops at a local infeasibility (max residual
6e-6 at tol 1e-9) that the plant's own estimate does not meet. Found 2026-11-30 on an anoxic sweep of an iteration walk:
the 0.75 and 1.0 anoxic:aeration ratios at 4Q and every 6Q and 8Q point were refused, while 0.75 x 8Q converged. The
0.75 x 4Q point converged strict-optimal from the plant-state start (max residual 2.6e-13, physical).

An initial point only: the equations, the tolerances and the acceptance are unchanged, and a rating the constant start
already solves is untouched. No module import here: the rule and the decision are read by the rating and by its test.
"""
from __future__ import annotations
from typing import Optional
PLANT_STATE_START = 'plant_state'
CONSTANT_START = 'constant'
RATING_START_LADDER_RULE = 'a non-native direct rating whose constant-start base solve is not optimal is solved once more from the plant-state start on a fresh model; an initial point only, acceptance unchanged (solver.rating_start_ladder.RATING_START_LADDER_RULE)'
CONSTANT_FALLBACK_REASON = 'fallback: the plant-state start did not reach an optimal base solve'

def fallback_initial_point(*, ladder: bool, initial_start: Optional[str]) -> Optional[dict]:
    """The initial-point record of the native export's or the UCT's constant-start fallback; None for every other
    build (their record is the start they form)."""
    if not ladder and initial_start == CONSTANT_START:
        return {'start': CONSTANT_START, 'reason': CONSTANT_FALLBACK_REASON}
    return None

def first_start(*, ladder: bool, initial_start: Optional[str]) -> str:
    """The start a build tries: the plant-state start off the ladder (the native export, the UCT) unless the constant
    fallback is asked; on the ladder the constant start unless its second rung is asked."""
    if initial_start not in (None, PLANT_STATE_START, CONSTANT_START):
        raise ValueError(f'unknown initial start {initial_start!r}')
    if ladder:
        return PLANT_STATE_START if initial_start == PLANT_STATE_START else CONSTANT_START
    return CONSTANT_START if initial_start == CONSTANT_START else PLANT_STATE_START

def next_start(*, ladder: bool, start_used: str, initial_start: Optional[str], base_converged: bool) -> Optional[str]:
    """The start of the next fresh build after this one, or None where this build's answer stands.

    Off the ladder: a plant-state start without an optimal base solve falls back to the constant start (the recorded
    fallback). On the ladder: a first-rung constant start without an optimal base solve climbs to the plant-state
    start; the plant-state rung is the last. A base solve that converged is never retried from another start (a later
    phase's failure is that phase's own).
    """
    if base_converged:
        return None
    if ladder:
        return PLANT_STATE_START if start_used == CONSTANT_START and initial_start is None else None
    return CONSTANT_START if start_used == PLANT_STATE_START else None
