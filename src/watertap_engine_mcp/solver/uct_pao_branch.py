"""The PAO branch of an asm2d_uct_mbr rating (actions.UCT_MBR_RULE; UCT_PAO_BRANCH_RULE).

X_PAO = X_PHA = X_PP = 0 satisfies every steady-state row of the ModifiedASM2d train at any substrate level, as
X_AUT = 0 does (solver/nitrifier_invasion.py), and IPOPT reaches it from a start carrying the pools at an EBPR estimate
(a UCT-MBR case, 2026-11-25: X_PAO 1e-4 mg/L with 69 mg/L acetate left in the anaerobic zone). An anaerobic
selector exists for the other root. A seeded unpinned solve steps straight back to zero (the pool rows are homogeneous
of degree 1 in the pools: solver/ebpr_steady_state.py, c172), so this check does what the house EBPR route does
between its seed and its solve: it seeds the pools in every reactor, integrates the train's own dynamics
(ebpr_steady_state.TrainDynamics over the model's reactor_links, `settle`) until they settle, puts the settled state
into every stream block (``load``, the template's flow order) and solves once more. A trajectory whose PAOs die out
says the washout is the plant: the base solution is kept. Never silent: the record rides on the result.

The route's pinned solve, PAO invasion test (eigenvalue of the pool transport) and stability verdict read a
single-return train and are not applied here; the settled trajectory is this check's evidence that the EBPR state is
the attractor the dynamics reach from the seed.
"""
from __future__ import annotations
from typing import Any, Callable, Dict, Sequence, Tuple
UCT_PAO_BRANCH_RULE = "asm2d_uct_mbr PAO branch: an optimal base solve with X_PAO below the viability floor in every reactor is seeded with the pools, the train's dynamics are integrated until they settle (ebpr_steady_state.settle over the model's reactor_links) and the settled state is solved once; a trajectory whose PAOs die out keeps the washout solution"
PAO_VIABILITY_FLOOR_MG_L = 1.0
POOLS = ('X_PAO', 'X_PHA', 'X_PP')

def _value(expr: Any) -> float:
    import pyomo.environ as pyo
    return float(pyo.value(expr))

def peak_pao_mg_l(reactors: Sequence[Any]) -> float:
    """The largest X_PAO (mg COD/L) at any reactor outlet."""
    return max((_value(unit.control_volume.properties_out[0.0].conc_mass_comp['X_PAO']) for unit in reactors)) * 1000.0

def refresh_reactor_rows(reactors: Sequence[Any]) -> None:
    """Each reactor's rates, extents, generations and free injections (the DO set point's oxygen) at its current state,
    as ebpr_steady_state.load_train_state leaves them."""
    from pyomo.util.calc_var_value import calculate_variable_from_constraint
    for unit in reactors:
        reactions = unit.control_volume.reactions[0.0]
        for reaction in reactions.rate_expression:
            calculate_variable_from_constraint(reactions.reaction_rate[reaction], reactions.rate_expression[reaction])
        for index, row in unit.cstr_performance_eqn.items():
            calculate_variable_from_constraint(unit.control_volume.rate_reaction_extent[index], row)
        for index, row in unit.control_volume.rate_reaction_stoichiometry_constraint.items():
            if not unit.control_volume.rate_reaction_generation[index].fixed:
                calculate_variable_from_constraint(unit.control_volume.rate_reaction_generation[index], row)
        injection = getattr(unit, 'injection', None)
        for index, var in injection.items() if injection is not None else ():
            if not var.fixed:
                calculate_variable_from_constraint(var, unit.control_volume.material_balances[index])

def select_pao_branch(model: Any, reactors: Sequence[Any], *, seed_kg_m3: Dict[str, Dict[str, float]], srt_d: float, resolve: Callable[[], Any], is_optimal: Callable[[Any], bool], load: Callable[[], None], viability_floor_mg_l: float=PAO_VIABILITY_FLOOR_MG_L) -> Tuple[Any, Dict[str, Any] | None]:
    """Keep or replace an optimal base solve according to the PAO branch (module docstring).

    ``seed_kg_m3``: each reactor's pools to start the trajectory from (by local name); ``load()`` carries the reactor
    outlets through every other stream block in the template's flow order. Returns ``(new_results, record)``:
    ``new_results`` None when the model holds the base solution (not a washout, a washout the trajectory confirms, or a
    failed reseed, the base point restored); ``record`` None only when the base solve is not a washout."""
    import pyomo.environ as pyo
    from watertap_engine_mcp.solver.ebpr_steady_state import EbprTrajectoryError, TrainDynamics, settle
    peak = peak_pao_mg_l(reactors)
    if peak >= viability_floor_mg_l:
        return (None, None)
    record: Dict[str, Any] = {'rule': UCT_PAO_BRANCH_RULE, 'viability_floor_mg_L': viability_floor_mg_l, 'first_solve': {'peak_X_PAO_mg_L': peak, 'srt_d': srt_d}, 'seed_mg_L': {unit: {pool: value * 1000.0 for pool, value in pools.items()} for unit, pools in seed_kg_m3.items()}}
    base_point = [(var, var.value) for var in model.component_data_objects(pyo.Var, descend_into=True) if not var.fixed]

    def restore() -> None:
        for var, number in base_point:
            var.set_value(number, skip_validation=True)
    try:
        import math
        dynamics = TrainDynamics(model, reactors)
        at_rest, _ = dynamics.relative_residual(dynamics.initial)
        record['base_solution_largest_relative_rate'] = float(max(at_rest))
        start = dynamics.initial.copy()
        for unit in reactors:
            for pool, value in seed_kg_m3[unit.local_name].items():
                index = dynamics.index.get((unit.local_name, pool))
                if index is not None:
                    start[index] = value
        trajectory = settle(dynamics, start, srt_d=srt_d)
        record['trajectory'] = {key: value for key, value in trajectory.items() if key != 'values'}
        settled = {dynamics.states[i]: float(v) for i, v in enumerate(trajectory['values'])}
        settled_peak = max((settled.get((unit.local_name, 'X_PAO'), 0.0) for unit in reactors)) * 1000.0
        record['settled_peak_X_PAO_mg_L'] = settled_peak
        history = trajectory.get('history') or []
        if len(history) >= 2:

            def inventory(row: Dict[str, Any]) -> float:
                return sum((v for k, v in row['pools_kg_m3'].items() if k.endswith('.X_PAO')))
            first, last = (history[-2], history[-1])
            if inventory(first) > 0 and inventory(last) > 0:
                record['pao_net_rate_last_leg_per_d'] = math.log(inventory(last) / inventory(first)) / (last['day'] - first['day'])
        if settled_peak < viability_floor_mg_l:
            restore()
            record['verdict'] = 'washout_on_the_trajectory'
            return (None, record)
        dynamics.set_state(trajectory['values'])
        load()
        results = resolve()
        record['seeded_solve'] = str(results.solver.termination_condition)
        if not is_optimal(results):
            restore()
            record['verdict'] = 'reseed_failed'
            return (None, record)
        record['second_solve'] = {'peak_X_PAO_mg_L': peak_pao_mg_l(reactors)}
        if record['second_solve']['peak_X_PAO_mg_L'] < viability_floor_mg_l:
            restore()
            record['verdict'] = 'reseed_returned_to_washout'
            return (None, record)
        record['verdict'] = 'reseeded_ebpr_branch'
        return (results, record)
    except (EbprTrajectoryError, ValueError, RuntimeError) as exc:
        restore()
        record['verdict'] = 'reseed_failed'
        record['error'] = f'{type(exc).__name__}: {exc}'
        return (None, record)

def train_stability(model: Any, reactors: Sequence[Any]) -> Dict[str, Any]:
    """The stability of a solved UCT state on the PAO branch (peak X_PAO at or above the floor): the train's explicit
    dynamics (TrainDynamics over the model's reactor_links) checked at rest at the solved state, and the dominant
    eigenvalue of their plain Jacobian with its resolution and verdict (ebpr_steady_state.dominant_mode), the house EBPR
    route's deciding check (at pools > 0 every rate is differentiable). The route's balanced-growth read uses the
    single-return pool transport and is not applied."""
    from watertap_engine_mcp.solver.ebpr_steady_state import TrainDynamics, dominant_mode
    dynamics = TrainDynamics(model, reactors)
    relative, _ = dynamics.relative_residual(dynamics.initial)
    return {'rule': UCT_PAO_BRANCH_RULE, 'method': "plain Jacobian of the reactor-train dynamics over every free outlet concentration of every reactor (the model's reactor_links: both UCT returns), at the solved state; dominant eigenvalue", 'states': len(dynamics.states), 'dynamics_relative_residual': float(max(relative)), **dominant_mode(dynamics.jacobian(dynamics.initial), [f'{unit}.{c}' for unit, c in dynamics.states])}
