"""A design target held on the WAS flow of a direct fixed-volume rating (WAS_HOLD_RULE).

The direct ModifiedASM2d ratings (asm2d_mbr, asm2d_mbr_aerobic, asm2d_uct_mbr) take a stated WAS flow: the SRT and the
MLSS are results. The walk holds its SRT on the WAS flow inside ``biology_envelope``'s group solve; a standalone
``solve_flowsheet`` had no hold, so every qualification harness rescaled the WAS flow in its own loop (a UCT-MBR
pre-proposal review, gap 5). This is that loop, once.

Each evaluation is one whole direct rating at one WAS flow (a fresh model from the plant-state start), so the hold
changes no equation of the solve. The held quantity falls with the WAS flow (SRT ~ 1/Qw; MLSS and TSS ~ 1/Qw at a
fixed volume): the first step is the proportional rescale (Qw <- Qw x held / target), every later step the secant on
ln(held) against ln(Qw) through the last two evaluations, each step's factor clipped to [1/4, 4] and the flow kept
inside (0, the feed flow).
"""
from __future__ import annotations
import math
from typing import Any, Callable, Dict, Mapping, Optional, Tuple
WAS_HOLD_TARGET = 'waste_flow_hold'
HOLD_QUANTITIES = ('SRT_actual_d', 'TSS_basin_mg_L', 'TSS_cage_mg_L', 'MLSS_basin_mg_L', 'MLSS_cage_mg_L')
WAS_HOLD_RULE = 'A direct fixed-volume ModifiedASM2d rating holds a stated design target (design_targets.waste_flow_hold: quantity SRT_actual_d, TSS_basin_mg_L, TSS_cage_mg_L, MLSS_basin_mg_L or MLSS_cage_mg_L, its target, a relative tolerance, default 1e-3, and at most max_evaluations whole ratings, default 8) on the WAS flow, starting from the stated waste_flow_m3_d: proportional first step, then the log-log secant, each factor clipped to [1/4, 4]; a non-optimal evaluation stops the hold and is returned; the record (every evaluation, converged or not) is on design_parameters_settled.waste_flow_hold (solver.was_hold; engine gap 5, 2026-11-28)'
_DEFAULT_TOLERANCE = 0.001
_DEFAULT_EVALUATIONS = 8
_STEP_CLIP = 4.0

def parse_hold(spec: Any) -> Dict[str, Any]:
    """The hold as stated, checked; a malformed hold refuses by name (WAS_HOLD_RULE)."""
    if not isinstance(spec, Mapping):
        raise ValueError(f'{WAS_HOLD_TARGET} must be a mapping {{quantity, target[, rel_tolerance, max_evaluations]}}; got {spec!r} (WAS_HOLD_RULE)')
    unknown = sorted(set(spec) - {'quantity', 'target', 'rel_tolerance', 'max_evaluations'})
    if unknown:
        raise ValueError(f'{WAS_HOLD_TARGET}: unknown key(s) {unknown} (WAS_HOLD_RULE)')
    quantity = spec.get('quantity')
    if quantity not in HOLD_QUANTITIES:
        raise ValueError(f'{WAS_HOLD_TARGET}.quantity must be one of {list(HOLD_QUANTITIES)}; got {quantity!r}')
    target = spec.get('target')
    if isinstance(target, bool) or not isinstance(target, (int, float)) or (not math.isfinite(target)) or (target <= 0):
        raise ValueError(f'{WAS_HOLD_TARGET}.target must be a positive number; got {target!r}')
    tolerance = spec.get('rel_tolerance', _DEFAULT_TOLERANCE)
    if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)) or (not 0 < tolerance < 0.1):
        raise ValueError(f'{WAS_HOLD_TARGET}.rel_tolerance must be in (0, 0.1); got {tolerance!r}')
    evaluations = spec.get('max_evaluations', _DEFAULT_EVALUATIONS)
    if isinstance(evaluations, bool) or not isinstance(evaluations, int) or (not 1 <= evaluations <= 20):
        raise ValueError(f'{WAS_HOLD_TARGET}.max_evaluations must be an integer in [1, 20]; got {evaluations!r}')
    return {'quantity': quantity, 'target': float(target), 'rel_tolerance': float(tolerance), 'max_evaluations': evaluations}

def hold_on_waste_flow(evaluate: Callable[[float], Tuple[Any, Optional[float]]], *, waste_flow_m3_d: float, feed_flow_m3_d: float, hold: Mapping[str, Any]) -> Tuple[Any, Dict[str, Any]]:
    """Hold ``hold`` (``parse_hold``) on the WAS flow. ``evaluate(qw)`` returns ``(result, held)``: one whole rating
    and its held quantity, ``None`` where the rating is not optimal. Returns the last result and the hold record."""
    spec = parse_hold(hold)
    target, tolerance = (spec['target'], spec['rel_tolerance'])
    qw = float(waste_flow_m3_d)
    if not 0 < qw < feed_flow_m3_d:
        raise ValueError(f'{WAS_HOLD_TARGET}: the starting waste_flow_m3_d {qw!r} must lie in (0, the feed flow {feed_flow_m3_d!r})')
    evaluations: list[Dict[str, Any]] = []
    record: Dict[str, Any] = {'rule': WAS_HOLD_RULE, **spec, 'evaluations': evaluations, 'converged': False}
    result: Any = None
    previous: Optional[Tuple[float, float]] = None
    for _ in range(spec['max_evaluations']):
        result, held = evaluate(qw)
        row = {'waste_flow_m3_d': qw, spec['quantity']: held}
        evaluations.append(row)
        if held is None or not math.isfinite(held) or held <= 0:
            record['stopped'] = 'the rating at this WAS flow is not optimal (or the held quantity is not positive)'
            break
        error = held / target - 1.0
        row['rel_error'] = error
        if abs(error) <= tolerance:
            record['converged'] = True
            break
        if previous is None or previous[0] == qw or previous[1] == held:
            slope = -1.0
        else:
            slope = (math.log(held) - math.log(previous[1])) / (math.log(qw) - math.log(previous[0]))
            if not slope < 0:
                slope = -1.0
        factor = math.exp((math.log(target) - math.log(held)) / slope)
        factor = min(max(factor, 1.0 / _STEP_CLIP), _STEP_CLIP)
        previous = (qw, held)
        qw = min(qw * factor, 0.999 * feed_flow_m3_d)
    record['waste_flow_m3_d'] = evaluations[-1]['waste_flow_m3_d'] if evaluations else None
    return (result, record)
