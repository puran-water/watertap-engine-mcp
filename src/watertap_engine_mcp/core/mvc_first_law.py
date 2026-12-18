"""The MVC inverse design's first law, evaluated before any build (MVC_FIRST_LAW_RULE).

An ``mvc_evaporator`` inverse design (a target brine mass fraction, the area free) fixes the evaporator feed
temperature, the brine temperature and the compressor's pressure ratio and efficiency together. The salt balance then
sets the vapour rate and the first law alone sets the condensate's enthalpy: nothing is left to adjust. WaterTAP's
total condenser admits that condensate only as liquid at or below saturation at the condensing pressure
(``Condenser.eq_condenser_pressure_sat``), and the evaporator's tubes only with a positive outlet approach to the brine
(``Evaporator.delta_temperature_out``, Chen's mean). Outside that window no solution exists; the solver can only end
``infeasible`` and leave its largest residual wherever restoration stopped (M14, 2026-12-04: the vapour-flow equality
on the compressor-to-condenser arc, 7.6e-5).

This module evaluates that balance on the flowsheet's own property packages (the corrected SEAWATER block and the
WATER block, through ``core.property_registry.build_property_package``) and the compressor's own isentropic relation.
It evaluates WaterTAP's property constraints one at a time; it builds, initialises and solves no flowsheet.
"""
from __future__ import annotations
import math
from dataclasses import dataclass
from typing import Any, Dict, Optional
MVC_FIRST_LAW_RULE = "An mvc_evaporator inverse design (target brine mass fraction, area free) is checked against its own first law before any build (core.mvc_first_law): the stated evaporator feed temperature, brine temperature, pressure ratio and compressor efficiency set the condensate's enthalpy, and WaterTAP's total condenser admits it only between the brine temperature and saturation at the condensing pressure. Outside that window the call is refused by name (mvc_first_law_window) with the surplus or missing heat and the feed_preheat_approach_K range a caller can state (the first-law window, inside the template's range and above the influent's own temperature, which the feed boundary never cools); a SEAWATER or WATER state outside its correlation's stated range is refused invalid_property_range, never extrapolated; a supplied design target that is not a finite number is refused mvc_design_input_refused; none reaches the solver (M14 cross-check, 2026-12-04)"
REFUSAL_WINDOW = 'mvc_first_law_window'
REFUSAL_PROPERTY_RANGE = 'invalid_property_range'
REFUSAL_INPUT = 'mvc_design_input_refused'
COMPRESSOR_GAMMA = 1.3
EVAPORATOR_AREA_BOUNDS_M2 = (0.1, 10000.0)
SEAWATER_ENTHALPY_RANGE_C = (10.0, 120.0)
SEAWATER_MASS_FRACTION_MAX = 0.12
WATER_ENTHALPY_RANGE_C = (0.0, 120.0)
APPROACH_RANGE_K = (0.0, 10.0)
WINDOW_STATED_STEP_K = 0.01
_ZERO_C = 273.15

class MvcFirstLawRefused(ValueError):
    """The design point is refused before any build; ``code`` names why and ``basis`` carries the numbers."""

    def __init__(self, code: str, message: str, basis: Optional[Dict[str, Any]]=None):
        super().__init__(message)
        self.code = code
        self.basis = dict(basis or {})

@dataclass(frozen=True)
class MvcDesignPoint:
    """What an mvc_evaporator inverse design fixes (SI units, mass flows at the cold-feed boundary)."""
    feed_mass_kg_s: float
    feed_salt_kg_s: float
    feed_temperature_k: float
    brine_temperature_k: float
    brine_mass_fraction: float
    pressure_ratio: float
    compressor_efficiency: float
    heat_transfer_coeff_w_m2k: float
    feed_pressure_pa: float = 100000.0
    influent_temperature_k: Optional[float] = None

def _number(name: str, value: Any, unit: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MvcFirstLawRefused(REFUSAL_INPUT, f'mvc_evaporator design: {name} [{unit}] must be a number, got {value!r}', {'field': name, 'value': repr(value)})
    number = float(value)
    if not math.isfinite(number):
        raise MvcFirstLawRefused(REFUSAL_INPUT, f'mvc_evaporator design: {name} [{unit}] must be finite, got {value!r}', {'field': name, 'value': repr(value)})
    return number

def checked_approach(value: Any) -> float:
    """``feed_preheat_approach_K`` as a finite number inside the template's range, else a named refusal."""
    approach = _number('feed_preheat_approach_K', value, 'K')
    low, high = APPROACH_RANGE_K
    if not low < approach <= high:
        raise MvcFirstLawRefused(REFUSAL_INPUT, f'mvc_evaporator design: feed_preheat_approach_K must be in ({low:g}, {high:g}] K, got {approach!r}', {'field': 'feed_preheat_approach_K', 'value': approach, 'range_K': [low, high]})
    return approach

def _checked(point: MvcDesignPoint) -> MvcDesignPoint:
    """Every input a finite number inside the template's and the correlations' stated ranges, else a named refusal."""
    values = {'feed_mass_kg_s': _number('feed mass flow', point.feed_mass_kg_s, 'kg/s'), 'feed_salt_kg_s': _number('feed TDS mass flow', point.feed_salt_kg_s, 'kg/s'), 'feed_temperature_k': _number('evaporator feed temperature', point.feed_temperature_k, 'K'), 'brine_temperature_k': _number('brine_outlet_temp_K', point.brine_temperature_k, 'K'), 'brine_mass_fraction': _number('target_brine_mass_fraction', point.brine_mass_fraction, 'kg/kg'), 'pressure_ratio': _number('pressure_ratio', point.pressure_ratio, '-'), 'compressor_efficiency': _number('compressor_efficiency', point.compressor_efficiency, '-'), 'heat_transfer_coeff_w_m2k': _number('heat_transfer_coeff_W_m2K', point.heat_transfer_coeff_w_m2k, 'W/m2/K'), 'feed_pressure_pa': _number('feed pressure', point.feed_pressure_pa, 'Pa'), 'influent_temperature_k': None if point.influent_temperature_k is None else _number('influent temperature', point.influent_temperature_k, 'K')}
    checked = MvcDesignPoint(**values)
    for name, unit in (('feed_mass_kg_s', 'kg/s'), ('feed_salt_kg_s', 'kg/s'), ('heat_transfer_coeff_w_m2k', 'W/m2/K'), ('feed_pressure_pa', 'Pa')):
        if values[name] <= 0:
            raise MvcFirstLawRefused(REFUSAL_INPUT, f'mvc_evaporator design: {name} [{unit}] must be above zero, got {values[name]!r}', {'field': name, 'value': values[name]})
    if checked.feed_salt_kg_s >= checked.feed_mass_kg_s:
        raise MvcFirstLawRefused(REFUSAL_INPUT, "mvc_evaporator design: the feed's TDS mass flow is not below its total mass flow", {'feed_mass_kg_s': checked.feed_mass_kg_s, 'feed_salt_kg_s': checked.feed_salt_kg_s})
    if not checked.pressure_ratio > 1.0:
        raise MvcFirstLawRefused(REFUSAL_INPUT, f'mvc_evaporator design: pressure_ratio must be above 1, got {checked.pressure_ratio!r}', {'pressure_ratio': checked.pressure_ratio})
    if not 0.0 < checked.compressor_efficiency <= 1.0:
        raise MvcFirstLawRefused(REFUSAL_INPUT, f'mvc_evaporator design: compressor_efficiency must be in (0, 1], got {checked.compressor_efficiency!r}', {'compressor_efficiency': checked.compressor_efficiency})
    feed_fraction = checked.feed_salt_kg_s / checked.feed_mass_kg_s
    if not 0.0 < checked.brine_mass_fraction <= SEAWATER_MASS_FRACTION_MAX:
        raise MvcFirstLawRefused(REFUSAL_PROPERTY_RANGE, f"mvc_evaporator design: target_brine_mass_fraction {checked.brine_mass_fraction:g} kg/kg is outside the SEAWATER package's enthalpy and boiling-point-elevation range (0, {SEAWATER_MASS_FRACTION_MAX:g}]", {'property_package': 'SEAWATER', 'target_brine_mass_fraction': checked.brine_mass_fraction, 'max_mass_fraction': SEAWATER_MASS_FRACTION_MAX})
    if feed_fraction > SEAWATER_MASS_FRACTION_MAX:
        raise MvcFirstLawRefused(REFUSAL_PROPERTY_RANGE, f"mvc_evaporator design: the feed's {feed_fraction:.6g} kg TDS/kg is outside the SEAWATER package's enthalpy range (0, {SEAWATER_MASS_FRACTION_MAX:g}]", {'property_package': 'SEAWATER', 'feed_mass_fraction': feed_fraction, 'max_mass_fraction': SEAWATER_MASS_FRACTION_MAX})
    if not feed_fraction < checked.brine_mass_fraction:
        raise MvcFirstLawRefused(REFUSAL_INPUT, f"mvc_evaporator design: target_brine_mass_fraction {checked.brine_mass_fraction:g} kg/kg is not above the feed's {feed_fraction:.6g} kg/kg: there is nothing to evaporate", {'target_brine_mass_fraction': checked.brine_mass_fraction, 'feed_mass_fraction': feed_fraction})
    low, high = SEAWATER_ENTHALPY_RANGE_C
    for label, kelvin in (('brine_outlet_temp_K', checked.brine_temperature_k), ('the evaporator feed temperature', checked.feed_temperature_k), ('the influent temperature', checked.influent_temperature_k)):
        if kelvin is not None and (not low <= kelvin - _ZERO_C <= high):
            raise MvcFirstLawRefused(REFUSAL_PROPERTY_RANGE, f"mvc_evaporator design: {label} {kelvin - _ZERO_C:.2f} C is outside the SEAWATER package's enthalpy range {low:g} to {high:g} C", {'property_package': 'SEAWATER', 'field': label, 'temperature_C': kelvin - _ZERO_C, 'range_C': [low, high]})
    if checked.influent_temperature_k is not None and checked.influent_temperature_k > checked.feed_temperature_k + 1e-09:
        raise MvcFirstLawRefused(REFUSAL_INPUT, 'mvc_evaporator design: the evaporator feed is stated colder than the influent, which the feed boundary never cools', {'feed_temperature_C': checked.feed_temperature_k - _ZERO_C, 'influent_temperature_C': checked.influent_temperature_k - _ZERO_C})
    return checked

class _Properties:
    """The two packages' property constraints, evaluated one at a time on one state block each."""

    def __init__(self) -> None:
        from pyomo.environ import ConcreteModel
        from watertap_engine_mcp.core.property_registry import PropertyPackageType, build_property_package
        model = ConcreteModel()
        seawater = build_property_package(model, 'seawater', PropertyPackageType.SEAWATER)
        water = build_property_package(model, 'water', PropertyPackageType.WATER)
        model.liquor = seawater.build_state_block([0], defined_state=True)
        model.steam = water.build_state_block([0], defined_state=True)
        self._model, self._liquor, self._steam = (model, model.liquor[0], model.steam[0])

    @staticmethod
    def _evaluate(variable: Any, constraint: Any) -> float:
        from pyomo.environ import value
        from pyomo.util.calc_var_value import calculate_variable_from_constraint
        calculate_variable_from_constraint(variable, constraint)
        return float(value(variable))

    def liquor_enthalpy(self, temperature_k: float, mass_fraction: float, pressure_pa: float) -> float:
        state = self._liquor
        state.temperature.set_value(temperature_k)
        state.pressure.set_value(pressure_pa)
        state.mass_frac_phase_comp['Liq', 'TDS'].set_value(mass_fraction)
        return self._evaluate(state.enth_mass_phase['Liq'], state.eq_enth_mass_phase['Liq'])

    def liquor_vapour_pressure(self, temperature_k: float, mass_fraction: float) -> float:
        state = self._liquor
        state.temperature.set_value(temperature_k)
        state.mass_frac_phase_comp['Liq', 'TDS'].set_value(mass_fraction)
        return self._evaluate(state.pressure_sat, state.eq_pressure_sat)

    def water_enthalpy(self, temperature_k: float, pressure_pa: float, phase: str) -> float:
        state = self._steam
        state.temperature.set_value(temperature_k)
        state.pressure.set_value(pressure_pa)
        if phase == 'Vap':
            self._evaluate(state.dh_vap_mass, state.eq_dh_vap_mass)
        return self._evaluate(state.enth_mass_phase[phase], state.eq_enth_mass_phase[phase])

    def water_vapour_pressure(self, temperature_k: float) -> float:
        state = self._steam
        state.temperature.set_value(temperature_k)
        return self._evaluate(state.pressure_sat, state.eq_pressure_sat)

def _root(function, low: float, high: float) -> Optional[float]:
    """The root of a monotonic function inside [low, high], or None when the bracket does not hold one."""
    from scipy.optimize import brentq
    f_low, f_high = (function(low), function(high))
    if f_low == 0.0:
        return low
    if f_high == 0.0:
        return high
    if (f_low > 0) == (f_high > 0):
        return None
    return float(brentq(function, low, high, xtol=1e-10, rtol=1e-12))

def _stated_window(minimum: float, maximum: float) -> Optional[list]:
    """The window rounded inward to WINDOW_STATED_STEP_K, or None when nothing is left of it."""
    step = WINDOW_STATED_STEP_K
    low = math.ceil(minimum / step + 1e-09) * step
    high = math.floor(maximum / step - 1e-09) * step
    if not low <= high:
        return None
    return [round(low, 6), round(high, 6)]

def _water_state(label: str, kelvin: float) -> float:
    """A WATER state's temperature inside the package's enthalpy correlation, else invalid_property_range."""
    low, high = WATER_ENTHALPY_RANGE_C
    if not low <= kelvin - _ZERO_C <= high:
        raise MvcFirstLawRefused(REFUSAL_PROPERTY_RANGE, f"mvc_evaporator design: {label} at {kelvin - _ZERO_C:.2f} C is outside the WATER package's enthalpy range {low:g} to {high:g} C", {'property_package': 'WATER', 'state': label, 'temperature_C': kelvin - _ZERO_C, 'range_C': [low, high]})
    return kelvin

def _approach_window(*, t_brine: float, warmest: tuple, coldest: tuple, influent_k: Optional[float]) -> Dict[str, Any]:
    """``feed_preheat_approach_K`` as a caller can state it: the first-law window, the template's range and the influent.

    ``warmest`` and ``coldest`` are the evaporator feed temperatures at which the condensate leaves just saturated and
    at the brine temperature, each with the SEAWATER range edge it ran into (None, "floor" or "ceiling"). The feed
    enters at ``max(influent, brine - approach)``, so an approach beyond ``brine - influent`` changes nothing.
    """
    low_s, high_s = SEAWATER_ENTHALPY_RANGE_C
    low_t, high_t = APPROACH_RANGE_K
    (t_warm, warm_edge), (t_cold, cold_edge) = (warmest, coldest)
    reach = None if influent_k is None else t_brine - influent_k
    window: Dict[str, Any] = {'min': None, 'max': None, 'min_is': 'the condensate just saturated at the condensing pressure (included)', 'max_is': 'the condensate at the brine temperature, a zero outlet approach (excluded)', 'stated': None, 'template_range': [low_t, high_t], 'largest_effective_approach_K': reach, 'usable': None}
    if warm_edge == 'floor' or cold_edge == 'ceiling':
        window['reads'] = f'no evaporator feed temperature inside the SEAWATER enthalpy range ({low_s:g} to {high_s:g} C) closes it at this pressure ratio and efficiency'
        return window
    if warm_edge == 'ceiling':
        window['min_is'] = f"the SEAWATER enthalpy range's {high_s:g} C ceiling on the feed"
    if cold_edge == 'floor':
        window['max_is'] = f"the SEAWATER enthalpy range's {low_s:g} C floor on the feed"
    minimum, maximum = (t_brine - t_warm, t_brine - t_cold)
    window['min'], window['max'] = (minimum, maximum)
    stated = window['stated'] = _stated_window(minimum, maximum)
    if stated is None:
        window['reads'] = f'the first-law window is narrower than {WINDOW_STATED_STEP_K:g} K at {minimum:.4f} K'
        return window
    span = f'feed_preheat_approach_K {stated[0]:.2f} to {stated[1]:.2f} K closes it'
    if reach is not None and reach < minimum:
        window['reads'] = f'no feed_preheat_approach_K closes it: the influent at {influent_k - _ZERO_C:.2f} C is warmer than the warmest evaporator feed the first law admits ({t_warm - _ZERO_C:.2f} C), and the template never cools its feed'
        return window
    low, high = (max(stated[0], low_t + WINDOW_STATED_STEP_K), min(stated[1], high_t))
    held = reach is not None and reach < maximum
    if held:
        high = high_t
    if low > high:
        window['reads'] = span + f", outside the template's ({low_t:g}, {high_t:g}] K"
        return window
    window['usable'] = [low, high]
    if held:
        window['reads'] = f"feed_preheat_approach_K {low:.2f} to {high:.2f} K closes it (from {reach:.2f} K up the feed enters at the influent's {influent_k - _ZERO_C:.2f} C, inside the first-law window)"
    elif [low, high] != stated:
        window['reads'] = span + f" ({low:.2f} to {high:.2f} K inside the template's ({low_t:g}, {high_t:g}] K)"
    else:
        window['reads'] = span
    return window

def evaluate_first_law(point: MvcDesignPoint, *, properties: Optional[_Properties]=None) -> Dict[str, Any]:
    """The design point's first law on the flowsheet's own packages: a record for a point inside every correlation.

    ``record["verdict"]`` is ``inside_window``, ``condensate_above_saturation`` (surplus heat: the feed is too warm for
    the compressor's work), ``condensate_at_or_below_brine`` (missing heat: the feed is too cold) or
    ``area_outside_unit_bounds``. An input outside its range (``_checked``) and a WATER state outside the package's
    enthalpy correlation (``_water_state``) are refused, MvcFirstLawRefused: no verdict rests on an extrapolated value.
    """
    point = _checked(point)
    props = properties or _Properties()
    t_brine = point.brine_temperature_k
    feed_fraction = point.feed_salt_kg_s / point.feed_mass_kg_s
    brine_kg_s = point.feed_salt_kg_s / point.brine_mass_fraction
    vapour_kg_s = point.feed_mass_kg_s - brine_kg_s
    low_w, high_w = (c + _ZERO_C for c in WATER_ENTHALPY_RANGE_C)
    p_vessel = props.liquor_vapour_pressure(t_brine, point.brine_mass_fraction)
    t_sat_vessel = _root(lambda t: props.water_vapour_pressure(t) - p_vessel, low_w + 0.01, t_brine)
    p_condensing = point.pressure_ratio * p_vessel
    t_sat_condensing = _root(lambda t: props.water_vapour_pressure(t) - p_condensing, low_w + 0.01, high_w)
    if t_sat_vessel is None or t_sat_condensing is None:
        which = 'vessel' if t_sat_vessel is None else 'condensing'
        raise MvcFirstLawRefused(REFUSAL_PROPERTY_RANGE, f"mvc_evaporator design: the {which} pressure {(p_vessel if t_sat_vessel is None else p_condensing) / 1000.0:.2f} kPa saturates outside the WATER package's enthalpy range {WATER_ENTHALPY_RANGE_C[0]:g} to {WATER_ENTHALPY_RANGE_C[1]:g} C", {'property_package': 'WATER', 'state': f'saturation at the {which} pressure', 'vessel_pressure_Pa': p_vessel, 'condensing_pressure_Pa': p_condensing, 'range_C': list(WATER_ENTHALPY_RANGE_C)})
    h_brine = props.liquor_enthalpy(t_brine, point.brine_mass_fraction, p_vessel)
    h_feed = props.liquor_enthalpy(point.feed_temperature_k, feed_fraction, point.feed_pressure_pa)
    h_vapour = props.water_enthalpy(_water_state("the vessel's vapour", t_brine), p_vessel, 'Vap')
    t_isentropic = _water_state("the compressor's isentropic outlet", t_brine * point.pressure_ratio ** (1.0 - 1.0 / COMPRESSOR_GAMMA))
    h_isentropic = props.water_enthalpy(t_isentropic, p_condensing, 'Vap')
    work_j_kg = (h_isentropic - h_vapour) / point.compressor_efficiency
    h_discharge = h_vapour + work_j_kg
    t_discharge = _root(lambda t: props.water_enthalpy(t, p_condensing, 'Vap') - h_discharge, t_brine, high_w)
    if t_discharge is None:
        h_limit = props.water_enthalpy(high_w, p_condensing, 'Vap')
        raise MvcFirstLawRefused(REFUSAL_PROPERTY_RANGE, f"mvc_evaporator design: the compressor's discharge ({h_discharge / 1000.0:.1f} kJ/kg) is above the WATER package's enthalpy range, which ends at {WATER_ENTHALPY_RANGE_C[1]:g} C ({h_limit / 1000.0:.1f} kJ/kg at the condensing pressure)", {'property_package': 'WATER', 'state': "the compressor's discharge", 'specific_enthalpy_J_kg': h_discharge, 'enthalpy_at_range_limit_J_kg': h_limit, 'range_C': list(WATER_ENTHALPY_RANGE_C)})
    duty_w = brine_kg_s * h_brine + vapour_kg_s * h_vapour - point.feed_mass_kg_s * h_feed
    h_condensate = h_discharge - duty_w / vapour_kg_s
    h_saturated = props.water_enthalpy(t_sat_condensing, p_condensing, 'Liq')
    h_at_brine = props.water_enthalpy(t_brine, p_condensing, 'Liq')
    surplus_w = vapour_kg_s * (h_condensate - h_saturated)
    missing_w = vapour_kg_s * (h_at_brine - h_condensate)
    t_condensate = _root(lambda t: props.water_enthalpy(t, p_condensing, 'Liq') - h_condensate, low_w + 0.01, high_w)

    def feed_temperature_for(h_target: float) -> tuple:
        h_needed = (brine_kg_s * h_brine + vapour_kg_s * (h_vapour - h_discharge + h_target)) / point.feed_mass_kg_s
        low, high = (c + _ZERO_C for c in SEAWATER_ENTHALPY_RANGE_C)
        if h_needed < props.liquor_enthalpy(low, feed_fraction, point.feed_pressure_pa):
            return (low, 'floor')
        if h_needed > props.liquor_enthalpy(high, feed_fraction, point.feed_pressure_pa):
            return (high, 'ceiling')
        return (_root(lambda t: props.liquor_enthalpy(t, feed_fraction, point.feed_pressure_pa) - h_needed, low, high), None)
    record: Dict[str, Any] = {'rule': MVC_FIRST_LAW_RULE, 'property_basis': f"SEAWATER (corrected) liquor and WATER vapour and condensate, the flowsheet's own packages, each state inside its correlation's stated range; the compressor's isentropic temperature at gamma {COMPRESSOR_GAMMA:g}", 'feed': {'mass_kg_s': point.feed_mass_kg_s, 'mass_fraction_TDS': feed_fraction, 'temperature_C': point.feed_temperature_k - _ZERO_C, 'influent_temperature_C': None if point.influent_temperature_k is None else point.influent_temperature_k - _ZERO_C}, 'brine': {'mass_kg_s': brine_kg_s, 'mass_fraction_TDS': point.brine_mass_fraction, 'temperature_C': t_brine - _ZERO_C}, 'vapour_kg_s': vapour_kg_s, 'vessel_pressure_Pa': p_vessel, 'boiling_point_rise_K': t_brine - t_sat_vessel, 'condensing_pressure_Pa': p_condensing, 'condensing_saturation_C': t_sat_condensing - _ZERO_C, 'compressor': {'isentropic_outlet_C': t_isentropic - _ZERO_C, 'discharge_C': t_discharge - _ZERO_C, 'specific_work_J_kg': work_j_kg, 'shaft_W': vapour_kg_s * work_j_kg}, 'evaporator_duty_W': duty_w, 'condensate_required_C': None if t_condensate is None else t_condensate - _ZERO_C, 'condensate_window_C': [t_brine - _ZERO_C, t_sat_condensing - _ZERO_C], 'surplus_heat_W': max(surplus_w, 0.0), 'missing_heat_W': max(missing_w, 0.0), 'feasible_feed_preheat_approach_K': _approach_window(t_brine=t_brine, warmest=feed_temperature_for(h_saturated), coldest=feed_temperature_for(h_at_brine), influent_k=point.influent_temperature_k)}
    if surplus_w > 0.0:
        record['verdict'] = 'condensate_above_saturation'
        return record
    if missing_w >= 0.0:
        record['verdict'] = 'condensate_at_or_below_brine'
        return record
    delta_in, delta_out = (t_discharge - t_brine, t_condensate - t_brine)
    lmtd = (delta_in * delta_out * (delta_in + delta_out) / 2.0) ** (1.0 / 3.0)
    area = duty_w / (point.heat_transfer_coeff_w_m2k * lmtd)
    record['heat_transfer'] = {'delta_temperature_in_K': delta_in, 'delta_temperature_out_K': delta_out, 'lmtd_chen_K': lmtd, 'predicted_area_m2': area, 'saturated_driving_force_K': t_sat_condensing - t_brine, 'area_on_saturated_driving_force_m2': duty_w / (point.heat_transfer_coeff_w_m2k * (t_sat_condensing - t_brine)), 'note': "WaterTAP's evaporator takes Chen's mean of the compressor's superheated discharge and the condensate against the brine; the second area is the same duty over the saturated driving force (condensing saturation less brine), a derived figure for comparison, not the model's"}
    low_area, high_area = EVAPORATOR_AREA_BOUNDS_M2
    record['verdict'] = 'inside_window' if low_area <= area <= high_area else 'area_outside_unit_bounds'
    return record

def _window_text(record: Dict[str, Any]) -> str:
    return record['feasible_feed_preheat_approach_K']['reads']

def refusal_remediation(refusal: MvcFirstLawRefused) -> str:
    """What the caller changes after a refusal: the remedy, never the cause a second time."""
    if refusal.code != REFUSAL_WINDOW:
        return 'State the named input inside its range and call again: nothing was built or solved.'
    other = 'change pressure_ratio, compressor_efficiency or brine_outlet_temp_K and read the new window; to rate a stated area use solve_flowsheet.'
    usable = (refusal.basis.get('feasible_feed_preheat_approach_K') or {}).get('usable')
    if usable is None:
        return 'No feed_preheat_approach_K the template accepts closes the first law at this point: ' + other
    span = f'{usable[0]:.2f} to {usable[1]:.2f} K'
    if refusal.basis.get('verdict') == 'area_outside_unit_bounds':
        area = refusal.basis['heat_transfer']['predicted_area_m2']
        if area > EVAPORATOR_AREA_BOUNDS_M2[1]:
            return f'State a lower design_targets.feed_preheat_approach_K inside {span} (the area grows without limit toward {usable[1]:.2f} K), or ' + other
        return "The duty is below the evaporator model's smallest area: state a larger plant_flow_kld or a lower heat_transfer_coeff_W_m2K, or " + other
    return f'State design_targets.feed_preheat_approach_K inside {span}, or ' + other

def require_first_law_window(point: MvcDesignPoint, *, properties: Optional[_Properties]=None) -> Dict[str, Any]:
    """The first-law record of a design point inside the window; MvcFirstLawRefused names any other."""
    record = evaluate_first_law(point, properties=properties)
    verdict = record['verdict']
    if verdict == 'inside_window':
        return record
    feed_c = record['feed']['temperature_C']
    brine_c, saturation_c = record['condensate_window_C']
    condensate_c = record['condensate_required_C']
    condensate = "outside the WATER package's liquid range" if condensate_c is None else f'{condensate_c:.2f} C'
    if verdict == 'condensate_above_saturation':
        message = f"mvc_evaporator design: the first law has no solution with a total condenser. With the evaporator feed at {feed_c:.2f} C the condensate must leave at {condensate}, above saturation at the condensing pressure ({saturation_c:.2f} C at {record['condensing_pressure_Pa'] / 1000.0:.2f} kPa): {record['surplus_heat_W'] / 1000.0:.3f} kW of the compressor's {record['compressor']['shaft_W'] / 1000.0:.3f} kW has nowhere to go; {_window_text(record)}"
    elif verdict == 'condensate_at_or_below_brine':
        message = f"mvc_evaporator design: the first law leaves no driving force on the tubes. With the evaporator feed at {feed_c:.2f} C the condensate must leave at {condensate}, at or below the brine's {brine_c:.2f} C: {record['missing_heat_W'] / 1000.0:.3f} kW is missing; {_window_text(record)}"
    else:
        area = record['heat_transfer']['predicted_area_m2']
        low_area, high_area = EVAPORATOR_AREA_BOUNDS_M2
        message = f"mvc_evaporator design: the first law closes, but the area it needs ({area:.4g} m2 at an outlet approach of {record['heat_transfer']['delta_temperature_out_K']:.4g} K) is outside the evaporator model's {low_area:g} to {high_area:g} m2; {_window_text(record)}"
    raise MvcFirstLawRefused(REFUSAL_WINDOW, message, record)
__all__ = ['APPROACH_RANGE_K', 'COMPRESSOR_GAMMA', 'EVAPORATOR_AREA_BOUNDS_M2', 'MVC_FIRST_LAW_RULE', 'MvcDesignPoint', 'MvcFirstLawRefused', 'REFUSAL_INPUT', 'REFUSAL_PROPERTY_RANGE', 'REFUSAL_WINDOW', 'checked_approach', 'evaluate_first_law', 'refusal_remediation', 'require_first_law_window']
