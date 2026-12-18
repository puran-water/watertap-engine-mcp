"""The external-carbon dose that holds a stated permeate TN on a direct asm2d_uct_mbr rating (CARBON_TN_HOLD_RULE).

The owner's TN order puts recycle before carbon and carbon last; the last resort must still be rateable (gap G63). The
dose is the anoxic side feed's concentration of one biodegradable soluble carbon (S_A for sodium acetate, or S_F), its
flow held so every ratio of
the train stays exact; each evaluation is one whole direct rating (the walk's route included), as solver.was_hold rates
each WAS flow. TN falls as carbon rises until the anoxic zone runs out of nitrate, so the search brackets the target
and closes it by regula falsi, bisecting where the secant leaves the bracket or the same end is kept twice. It stops by name where a rating
is not optimal, where the target is met with no carbon at all, or where the largest dose it may try still leaves TN
above the target (TN no longer carbon-limited: nitrification, the nitrate return or the non-nitrate N governs).
The TN held is the permeate's on the walk's component basis (the caller's ``evaluate`` reads it so), the basis the walk
and the large-STP gate judge the duty on. A hold that ends without meeting it is the caller's to refuse by name.
"""
from __future__ import annotations
import math
from typing import Any, Callable, Dict, Mapping, Optional, Tuple
CARBON_TN_HOLD_TARGET = 'uct_carbon_tn_hold'
CARBON_TN_HOLD_RULE = "solver.carbon_tn_hold.CARBON_TN_HOLD_RULE: uct_carbon_tn_hold {tn_mg_l[, component, rel_tolerance, max_evaluations, max_factor]} holds the permeate TN on the walk's component basis of a direct asm2d_uct_mbr rating at tn_mg_l by the anoxic side feed's concentration of one biodegradable soluble carbon (S_A default, or S_F), its flow fixed; one whole rating per evaluation, bracketed regula falsi; stops by name: a rating not optimal, the target met with no carbon, TN above the target at the largest dose tried, the evaluation limit; a hold not met is refused, never returned optimal"
CARBON_COMPONENTS = ('S_A', 'S_F')
_DEFAULT_TOLERANCE = 0.005
_DEFAULT_EVALUATIONS = 12
_DEFAULT_MAX_FACTOR = 64.0
_EXPAND = 4.0
_FIELDS = {'tn_mg_l', 'component', 'rel_tolerance', 'max_evaluations', 'max_factor'}

def _positive(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value) and (value > 0)

def parse_hold(spec: Any, components: Optional[Any]=None) -> Dict[str, Any]:
    """The hold as stated, checked; a malformed one refuses by name (CARBON_TN_HOLD_RULE)."""
    if not isinstance(spec, Mapping):
        raise ValueError(f'{CARBON_TN_HOLD_TARGET} must be a mapping {{tn_mg_l[, component, rel_tolerance, max_evaluations, max_factor]}}; got {spec!r} ({CARBON_TN_HOLD_RULE})')
    unknown = sorted(set(spec) - _FIELDS)
    if unknown:
        raise ValueError(f'{CARBON_TN_HOLD_TARGET}: unknown key(s) {unknown} ({CARBON_TN_HOLD_RULE})')
    target = spec.get('tn_mg_l')
    if not _positive(target):
        raise ValueError(f'{CARBON_TN_HOLD_TARGET}.tn_mg_l must be a positive number; got {target!r}')
    component = spec.get('component', 'S_A')
    if component not in CARBON_COMPONENTS or (components is not None and component not in components):
        raise ValueError(f'{CARBON_TN_HOLD_TARGET}.component must be one of {list(CARBON_COMPONENTS)} (biodegradable soluble carbon) carried by the side feed; got {component!r}')
    tolerance = spec.get('rel_tolerance', _DEFAULT_TOLERANCE)
    if not _positive(tolerance) or tolerance >= 0.1:
        raise ValueError(f'{CARBON_TN_HOLD_TARGET}.rel_tolerance must be in (0, 0.1); got {tolerance!r}')
    evaluations = spec.get('max_evaluations', _DEFAULT_EVALUATIONS)
    if isinstance(evaluations, bool) or not isinstance(evaluations, int) or (not 2 <= evaluations <= 30):
        raise ValueError(f'{CARBON_TN_HOLD_TARGET}.max_evaluations must be an integer in [2, 30]; got {evaluations!r}')
    factor = spec.get('max_factor', _DEFAULT_MAX_FACTOR)
    if not _positive(factor) or factor <= 1:
        raise ValueError(f'{CARBON_TN_HOLD_TARGET}.max_factor must be a number above 1; got {factor!r}')
    return {'tn_mg_l': float(target), 'component': component, 'rel_tolerance': float(tolerance), 'max_evaluations': evaluations, 'max_factor': float(factor)}

def hold_tn_on_dose(evaluate: Callable[[float], Tuple[Any, Optional[float]]], *, start_kg_m3: float, side_flow_m3_d: float, hold: Mapping[str, Any]) -> Tuple[Any, Dict[str, Any]]:
    """Hold ``hold`` (``parse_hold``) on the dose concentration. ``evaluate(c)`` returns ``(result, tn_mg_l)``: one
    whole rating at side-feed concentration ``c`` [kg/m3] and its permeate TN, ``None`` where the rating is not
    optimal. Returns the result of the dose the record names (the converged one, else the last rated) and the record."""
    spec = parse_hold(hold)
    target, tolerance = (spec['tn_mg_l'], spec['rel_tolerance'])
    if not _positive(start_kg_m3) or not _positive(side_flow_m3_d):
        raise ValueError(f"{CARBON_TN_HOLD_TARGET}: the side feed's stated {spec['component']} concentration {start_kg_m3!r} kg/m3 and flow {side_flow_m3_d!r} m3/d start the search and must be positive ({CARBON_TN_HOLD_RULE})")
    ceiling = start_kg_m3 * spec['max_factor']
    rows: list[Dict[str, Any]] = []
    record: Dict[str, Any] = {'rule': CARBON_TN_HOLD_RULE, **spec, 'side_flow_m3_d': float(side_flow_m3_d), 'evaluations': rows, 'converged': False}
    results: Dict[float, Any] = {}
    low: Optional[Tuple[float, float]] = None
    high: Optional[Tuple[float, float]] = None
    kept_before: Optional[str] = None
    dose = float(start_kg_m3)
    for _ in range(spec['max_evaluations']):
        result, tn = evaluate(dose)
        results[dose] = result
        rows.append({'conc_kg_m3': dose, 'dose_kg_d': dose * side_flow_m3_d, 'TN_mg_L': tn})
        if tn is None or not math.isfinite(tn):
            record['stopped'] = "the rating at this dose is not optimal (or its TN cannot be read on the walk's component basis)"
            break
        if abs(tn / target - 1.0) <= tolerance:
            record['converged'] = True
            break
        if tn > target:
            low, kept = ((dose, tn), 'high')
        else:
            high, kept = ((dose, tn), 'low')
        if low is not None and high is not None:
            (d0, t0), (d1, t1) = (low, high)
            secant = d0 + (target - t0) * (d1 - d0) / (t1 - t0) if t1 != t0 else None
            lo, hi = (min(d0, d1), max(d0, d1))
            dose = secant if secant is not None and lo < secant < hi and (kept != kept_before) else 0.5 * (lo + hi)
            kept_before = kept
        elif low is not None:
            if dose >= ceiling:
                record['stopped'] = f'TN {tn:.4g} mg/L is above the target at the largest dose tried ({dose:.6g} kg/m3, {spec['max_factor']:g} x the stated): not carbon-limited at these doses'
                break
            dose = min(dose * _EXPAND, ceiling)
        else:
            if dose == 0.0:
                record['stopped'] = 'the target is met with no carbon dosed'
                record['converged'] = True
                break
            dose = 0.0
    else:
        record['stopped'] = f'the target is not held within {spec['max_evaluations']} ratings'
    last = rows[-1]
    record['conc_kg_m3'], record['dose_kg_d'], record['TN_mg_L'] = (last['conc_kg_m3'], last['dose_kg_d'], last['TN_mg_L'])
    return (results[last['conc_kg_m3']], record)
