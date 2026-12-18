"""TSS aggregate of a solved ModifiedASM2d train: the package's own VSS and ISS, plus the influent's inorganic solids
carried as a conservative particulate tracer (TSS_AGGREGATE_RULE).

ModifiedASM2d has no inorganic-suspended-solids state: its TSS is VSS + the biomass ash + the polyphosphate minerals
(``modified_asm2d_properties`` ``VSS``/``ISS``/``TSS``, WaterTAP 1.8.0 L531-566). The influent's inorganic solids
(TSS - VSS, ``heuristics.influent_solids_partition.VSS_PARTITION_RULE``) are retained by a membrane like any
particulate and leave with the waste sludge, so a rated MBR's MLSS read off the package alone is about its VSS (one UCT-MBR
case: 4,031 mg/L in the cage where the design basis holds 10,000; gap 3).

The tracer is non-reacting, so its steady state is linear on the solved flows: a mixer sums its inlets' loads, a
component-flow separator (the membrane split) sends each outlet the split fraction of a reference particulate
(``X_I``), a total-flow separator and every reactor or pressure changer passes the concentration through. The system
is solved once, exactly, on the converged model's own arcs and flows: no change to the solve, its DOF or its answer.
"""
from __future__ import annotations
import math
from typing import Any, Dict, Iterable, Mapping, Tuple
TSS_AGGREGATE_RULE = "A ModifiedASM2d direct rating's TSS is the package's own VSS + ISS (biomass ash, polyphosphate minerals; modified_asm2d_properties VSS/ISS/TSS) plus the influent's inorganic suspended solids (TSS - VSS, the house partition's ISS, or a stated influent_iss_mg_L) carried as a conservative particulate tracer, solved linearly on the converged model's arcs and flows (a componentFlow separator splits it as X_I); the result carries TSS_basin_mg_L, TSS_cage_mg_L, the waste sludge's TSS load and MLVSS/MLSS on design_parameters_settled (utils.solids_aggregate; engine gap 3, 2026-11-28)"
SOLIDS_PARAMETERS = ('CODtoVSS_XI', 'CODtoVSS_XS', 'CODtoVSS_XBM', 'CODtoVSS_XPHA', 'ISS_P', 'f_ISS_BM')

class TracerTopologyError(ValueError):
    """A unit on the train is of a kind the tracer does not know how to carry."""

def solids_parameters(props: Any) -> Dict[str, float]:
    """The package's solids contents, as the solved model carries them (a fixed or fitted value, never a default)."""
    import pyomo.environ as pyo
    return {name: float(pyo.value(getattr(props, name))) for name in SOLIDS_PARAMETERS}

def native_solids_mg_l(conc_mg_l: Mapping[str, float], params: Mapping[str, float]) -> Dict[str, float]:
    """VSS and ISS of one state, mg/L, by the package's own expressions (L531-566)."""
    biomass = sum((float(conc_mg_l.get(c, 0.0)) for c in ('X_H', 'X_PAO', 'X_AUT')))
    vss = float(conc_mg_l.get('X_I', 0.0)) / params['CODtoVSS_XI'] + float(conc_mg_l.get('X_S', 0.0)) / params['CODtoVSS_XS'] + biomass / params['CODtoVSS_XBM'] + float(conc_mg_l.get('X_PHA', 0.0)) / params['CODtoVSS_XPHA']
    iss = params['f_ISS_BM'] * biomass / params['CODtoVSS_XBM'] + params['ISS_P'] * float(conc_mg_l.get('X_PP', 0.0))
    return {'VSS_mg_L': vss, 'ISS_package_mg_L': iss}

def conservative_particulate_tracer(m: Any, feeds: Mapping[Any, float], *, split_like: str='X_I') -> Dict[str, float]:
    """The steady concentration of a non-reacting particulate at every port on the flowsheet's arcs, keyed by port
    name. ``feeds`` maps a Feed unit to its tracer concentration; every other Feed carries none."""
    import numpy as np
    import pyomo.environ as pyo
    from idaes.models.unit_models.feed import FeedData
    from idaes.models.unit_models.mixer import MixerData
    from idaes.models.unit_models.product import ProductData
    from idaes.models.unit_models.separator import SeparatorData, SplittingType
    from pyomo.network import Arc
    arcs = list(m.fs.component_data_objects(Arc, active=None, descend_into=True))
    ports: Dict[str, Any] = {}
    for a in arcs:
        for port in (a.source, a.destination):
            ports.setdefault(port.name, port)
    index = {name: i for i, name in enumerate(ports)}
    rows: list[Tuple[Dict[int, float], float]] = []

    def flow(port: Any) -> float:
        return float(pyo.value(port.flow_vol[0]))

    def col(port: Any) -> int:
        if port.name not in index:
            raise TracerTopologyError(f'tracer: port {port.name} is on no arc')
        return index[port.name]
    for a in arcs:
        rows.append(({col(a.destination): 1.0, col(a.source): -1.0}, 0.0))
    units = {port.parent_block().name: port.parent_block() for port in ports.values()}
    feed_by_name = {unit.name: float(value) for unit, value in feeds.items()}
    for name, unit in units.items():
        if isinstance(unit, ProductData):
            continue
        if isinstance(unit, FeedData):
            rows.append(({col(unit.outlet): 1.0}, feed_by_name.get(name, 0.0)))
        elif isinstance(unit, MixerData):
            row = {col(unit.outlet): flow(unit.outlet)}
            for inlet in unit.config.inlet_list:
                port = getattr(unit, inlet)
                row[col(port)] = row.get(col(port), 0.0) - flow(port)
            rows.append((row, 0.0))
        elif isinstance(unit, SeparatorData):
            fractions = {outlet: float(pyo.value(unit.split_fraction[0, outlet, split_like])) for outlet in unit.config.outlet_list} if unit.config.split_basis == SplittingType.componentFlow else {}
            total = sum(fractions.values())
            if fractions and (not total > 0):
                raise TracerTopologyError(f'tracer: separator {name} sends no {split_like} anywhere')
            for outlet in unit.config.outlet_list:
                port = getattr(unit, outlet)
                if unit.config.split_basis == SplittingType.componentFlow:
                    fraction = fractions[outlet] / total
                    rows.append(({col(port): flow(port), col(unit.inlet): -fraction * flow(unit.inlet)}, 0.0))
                elif unit.config.split_basis == SplittingType.totalFlow:
                    rows.append(({col(port): 1.0, col(unit.inlet): -1.0}, 0.0))
                else:
                    raise TracerTopologyError(f'tracer: separator {name} splits by {unit.config.split_basis}')
        elif hasattr(unit, 'inlet') and hasattr(unit, 'outlet'):
            rows.append(({col(unit.outlet): 1.0, col(unit.inlet): -1.0}, 0.0))
        else:
            raise TracerTopologyError(f'tracer: unit {name} ({type(unit).__name__}) has no known tracer balance')
    unmatched = set(feed_by_name) - set(units)
    if unmatched:
        raise TracerTopologyError(f'tracer: feed(s) {sorted(unmatched)} are on no arc')
    a_matrix = np.zeros((len(rows), len(index)))
    b_vector = np.zeros(len(rows))
    for r, (row, rhs) in enumerate(rows):
        for c, value in row.items():
            a_matrix[r, c] += value
        b_vector[r] = rhs
    if a_matrix.shape[0] != a_matrix.shape[1]:
        raise TracerTopologyError(f'tracer: {a_matrix.shape[0]} balances for {a_matrix.shape[1]} ports')
    solution = np.linalg.solve(a_matrix, b_vector)
    return {name: float(solution[i]) for name, i in index.items()}

def tss_aggregate(m: Any, *, influent_iss_mg_l: float | None, influent_iss_basis: str, feed_unit: Any, zones: Iterable[Tuple[str, Any]], basin_port: Any, cage_port: Any, waste_port: Any, waste_flow_m3_d: float, port_components: Any) -> Dict[str, Any]:
    """The TSS rows of ``design_parameters_settled`` (TSS_AGGREGATE_RULE)."""
    import pyomo.environ as pyo
    params = solids_parameters(m.fs.props)
    iss_in = float(influent_iss_mg_l or 0.0)
    tracer = conservative_particulate_tracer(m, {feed_unit: iss_in}) if iss_in > 0 else {}

    def at(port: Any) -> Dict[str, float]:
        solids = native_solids_mg_l(port_components(port), params)
        influent = tracer.get(port.name, 0.0)
        tss = solids['VSS_mg_L'] + solids['ISS_package_mg_L'] + influent
        return {**solids, 'ISS_influent_mg_L': influent, 'TSS_mg_L': tss, 'VSS_TSS_ratio': solids['VSS_mg_L'] / tss if tss > 0 else None}
    basin, cage, waste = (at(basin_port), at(cage_port), at(waste_port))
    feed_flow = float(pyo.value(feed_unit.outlet.flow_vol[0])) * 86400.0
    influent_in_kg_d = iss_in * feed_flow / 1000.0
    influent_out_kg_d = waste['ISS_influent_mg_L'] * waste_flow_m3_d / 1000.0
    record = {'rule': TSS_AGGREGATE_RULE, 'influent_ISS_mg_L': iss_in, 'influent_ISS_basis': influent_iss_basis, 'solids_parameters': params, 'zones': {name: at(port) for name, port in zones}, 'basin': basin, 'cage': cage, 'waste': waste, 'WAS_TSS_kg_d': waste['TSS_mg_L'] * waste_flow_m3_d / 1000.0, 'WAS_VSS_kg_d': waste['VSS_mg_L'] * waste_flow_m3_d / 1000.0, 'influent_ISS_closure': {'in_kg_d': influent_in_kg_d, 'waste_kg_d': influent_out_kg_d, 'error_pct': 100.0 * (influent_out_kg_d - influent_in_kg_d) / influent_in_kg_d if influent_in_kg_d > 0 else None}}
    if not all((math.isfinite(v) for v in (basin['TSS_mg_L'], cage['TSS_mg_L'], waste['TSS_mg_L']))):
        raise TracerTopologyError('tracer: a non-finite TSS')
    return record
