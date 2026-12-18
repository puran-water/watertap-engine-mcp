"""The one unit boundary for registry-declared fixes (GitHub #30).

FIX_UNIT_BOUNDARY_RULE: a value fixed on a registry-declared variable is converted twice, at two fixed points and
never anywhere else:

1. Input. An action (``fix_variable``, ``create_unit`` / ``set_unit_engineering_inputs``) takes the user's number in the
   registry's declared literal and stores it in that literal's *storage unit* (``required_fix_unit_lookup()[literal]``:
   ``(declared, storage)``, per variable through ``STORAGE_OVERRIDES``). For most literals declared == storage; cm, cm^2,
   cm^2/J, kWh/kg, kWh/m^3 and mW/cm^2 are stored in SI; mg/L is stored as kg/m^3 except on the coagulation-flocculation
   regression and doses, which WaterTAP holds in mg/L and which are stored as stated (landed PR #31, 1c0517753d).
2. Build. ``ModelBuilder`` converts every stored declared-basis value from that storage unit to the Pyomo variable's
   native unit (``to_native``), for session ``fixed_vars`` and persisted ``engineering_inputs`` alike. Declared-basis
   writers (``fix_variable``, ``build_from_topology`` ``units[].fixed_vars``, seed engineering inputs, a perturbation of
   a declared entry) pass the input step first; no action converts to native, so nothing is converted twice.

A value fixed with ``native=True`` (``UnitInstance.native_fixed_vars``: ``fix_variable(native=True)``,
``preview_unit_build(fixed_vars=...)``, template and seed-plan ``dof_fixes``, a perturbation of a native entry) is in the
variable's native unit and is applied unconverted. A dimensionless literal ("-", "%", "dimensionless", "NTU",
"kg additive/kg feed") carries no magnitude conversion. An equivalents literal (eq/L, meq/L, eq/kg ...) is refused by
name: equivalents become moles only through a charge basis the registry does not carry (EQUIVALENT_BASIS_RULE). A
declared literal with no storage unit, a non-finite or non-numeric value, or a storage unit that cannot convert to the
native unit refuses by name (``FixUnitConversionRefused``); the builder never applies the raw number in its place.
"""
from __future__ import annotations
import math
from functools import lru_cache
from typing import Any, Dict, Optional, Tuple
FIX_UNIT_BOUNDARY_RULE = __doc__
EQUIVALENT_BASIS_RULE = "An equivalents literal (eq/L, meq/L, eq/m^3, eq/kg, meq/kg) is never read as moles: eq -> mol needs the counter-ion charge and eq/L -> mol/kg a bed density, neither of which the registry carries. The registry declares the native mol basis instead (IonExchange0D resin_max_capacity: mol/kg, WaterTAP's own unit)."
DIMENSIONLESS_LITERALS = frozenset({'-', '%', 'dimensionless', 'NTU', 'kg additive/kg feed'})
EQUIVALENT_LITERALS = frozenset({'eq/L', 'meq/L', 'eq/m^3', 'eq/kg', 'meq/kg'})

class FixUnitConversionRefused(ValueError):
    """A declared-unit fix that cannot be converted; never applied as the raw number."""

    def __init__(self, code: str, message: str):
        super().__init__(f'{code}: {message}')
        self.code = code

@lru_cache(maxsize=1)
def _lookup() -> Dict[str, Tuple[Any, Any]]:
    from pyomo.environ import units as pyunits
    return {'1/h': (pyunits.hr ** (-1), pyunits.hr ** (-1)), '1/s': (pyunits.s ** (-1), pyunits.s ** (-1)), 'K': (pyunits.K, pyunits.K), 'Pa': (pyunits.Pa, pyunits.Pa), 'V': (pyunits.V, pyunits.V), 'W': (pyunits.W, pyunits.W), 'dimensionless': (pyunits.dimensionless, pyunits.dimensionless), 'cm': (pyunits.cm, pyunits.m), 'cm^2': (pyunits.cm ** 2, pyunits.m ** 2), 'kmol/m^3': (pyunits.kmol / pyunits.m ** 3, pyunits.kmol / pyunits.m ** 3), 'A': (pyunits.ampere, pyunits.ampere), 'A/m^2': (pyunits.ampere / pyunits.m ** 2, pyunits.ampere / pyunits.m ** 2), 'W/m/K': (pyunits.W / pyunits.m / pyunits.K, pyunits.W / pyunits.m / pyunits.K), 'W/m^2/K': (pyunits.W / pyunits.m ** 2 / pyunits.K, pyunits.W / pyunits.m ** 2 / pyunits.K), 'cm^2/J': (pyunits.cm ** 2 / pyunits.J, pyunits.m ** 2 / pyunits.J), 'kWh/kg': (pyunits.kWh / pyunits.kg, pyunits.J / pyunits.kg), 'kWh/m^3': (pyunits.kWh / pyunits.m ** 3, pyunits.J / pyunits.m ** 3), 'kg/m^3': (pyunits.kg / pyunits.m ** 3, pyunits.kg / pyunits.m ** 3), 'kg/s': (pyunits.kg / pyunits.s, pyunits.kg / pyunits.s), 'm': (pyunits.m, pyunits.m), 'm/s': (pyunits.m / pyunits.s, pyunits.m / pyunits.s), 'm/s/Pa': (pyunits.m / pyunits.s / pyunits.Pa, pyunits.m / pyunits.s / pyunits.Pa), 'mW/cm^2': (pyunits.mW / pyunits.cm ** 2, pyunits.W / pyunits.m ** 2), 'm^2': (pyunits.m ** 2, pyunits.m ** 2), 'm^2/s': (pyunits.m ** 2 / pyunits.s, pyunits.m ** 2 / pyunits.s), 'm^3': (pyunits.m ** 3, pyunits.m ** 3), 'mg/L': (pyunits.mg / pyunits.L, pyunits.kg / pyunits.m ** 3), 'mg/L/NTU': (pyunits.mg / pyunits.L, pyunits.kg / pyunits.m ** 3), 'mol/kg': (pyunits.mol / pyunits.kg, pyunits.mol / pyunits.kg), 'mol/m^3': (pyunits.mol / pyunits.m ** 3, pyunits.mol / pyunits.m ** 3), 'mol/s': (pyunits.mol / pyunits.s, pyunits.mol / pyunits.s), 'ohm*m^2': (pyunits.ohm * pyunits.m ** 2, pyunits.ohm * pyunits.m ** 2), 's': (pyunits.s, pyunits.s), 'min': (pyunits.minute, pyunits.minute), 'g/L': (pyunits.g / pyunits.L, pyunits.g / pyunits.L), 'kg/kg': (pyunits.kg / pyunits.kg, pyunits.kg / pyunits.kg)}
STORAGE_OVERRIDES = frozenset({('mg/L/NTU', 'slope'), ('mg/L', 'intercept'), ('mg/L', 'chemical_doses')})

def required_fix_unit_lookup() -> Dict[str, Tuple[Any, Any]]:
    """``literal -> (declared unit, storage unit)`` for every convertible registry literal."""
    return dict(_lookup())

def _base_name(var_path: Optional[str]) -> str:
    return (var_path or '').split('[', 1)[0].rsplit('.', 1)[-1]

def conversion_pair(literal: str, var_path: Optional[str]=None) -> Tuple[Any, Any]:
    """``(declared unit, storage unit)`` of ``literal`` on ``var_path`` (the input side of the boundary)."""
    declared, storage = _lookup()[literal]
    if (literal, _base_name(var_path)) in STORAGE_OVERRIDES:
        return (declared, declared)
    return (declared, storage)

def refuse_equivalents(literal: Optional[str], where: str) -> None:
    if literal in EQUIVALENT_LITERALS:
        raise FixUnitConversionRefused('EQUIVALENT_BASIS_REFUSED', f"{where} declares '{literal}', an equivalents basis; it is not read as moles. {EQUIVALENT_BASIS_RULE}")

def storage_units(literal: Optional[str], where: str='fix', var_path: Optional[str]=None) -> Any:
    """The storage unit of a declared literal on ``var_path``; None for a dimensionless or undeclared literal."""
    if literal in (None, '') or literal in DIMENSIONLESS_LITERALS:
        return None
    refuse_equivalents(literal, where)
    if literal not in _lookup():
        raise FixUnitConversionRefused('FIX_UNIT_LITERAL_UNKNOWN', f"{where} declares '{literal}', which has no storage unit in core.fix_units.required_fix_unit_lookup()")
    return conversion_pair(literal, var_path)[1]

def to_native(value: Any, literal: Optional[str], target: Any, *, where: str, var_path: Optional[str]=None) -> Any:
    """Convert a stored value of declared ``literal`` to ``target``'s native unit (FIX_UNIT_BOUNDARY_RULE)."""
    source = storage_units(literal, where, var_path)
    if source is None or value is None:
        return value
    if isinstance(value, bool):
        raise FixUnitConversionRefused('FIX_VALUE_NOT_NUMERIC', f"{where} = {value!r} is a boolean, not a number (declared '{literal}')")
    if not isinstance(value, (int, float)):
        try:
            value = float(value)
        except (TypeError, ValueError):
            raise FixUnitConversionRefused('FIX_VALUE_NOT_NUMERIC', f"{where} = {value!r} is not a number (declared '{literal}')") from None
    if not math.isfinite(float(value)):
        raise FixUnitConversionRefused('FIX_VALUE_NOT_FINITE', f"{where} = {value!r} (declared '{literal}')")
    from pyomo.core.base.units_container import InconsistentUnitsError, UnitsError
    from pyomo.environ import units as pyunits
    native = pyunits.get_units(target)
    if native is None:
        native = pyunits.dimensionless
    try:
        return pyunits.convert_value(float(value), from_units=source, to_units=native)
    except (UnitsError, InconsistentUnitsError) as exc:
        raise FixUnitConversionRefused('FIX_UNIT_INCOMPATIBLE', f"{where} declares '{literal}' (stored as {source}) but the model variable is in {native}: {type(exc).__name__}") from exc
