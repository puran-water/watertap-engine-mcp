"""Where the PAO invasion test (solver/pao_invasion.py) finds the pinned zero-PAO solution invaded (rate >= 0), the zero"""
from __future__ import annotations
import math
from typing import Any, Dict, List, Sequence
from watertap_engine_mcp.core.modified_asm2d_reaction_config import nox_n_source_branches
from watertap_engine_mcp.solver.pao_invasion import COMPILED_ROWS_RELATIVE_TOLERANCE, POOLS, SECONDS_PER_DAY, START_DIRECTIONS, _compile_expressions, _Dynamics, _ReactorRates, _train, _transport_matrix
EBPR_ROUTE_RULING_ID = 'PUBLIC-RULE-187e44c36a83'
DYNAMICS_RELATIVE_TOLERANCE = 1e-06
NATIVE_RELATIVE_RESOLUTION = 1e-09
EIGENVALUE_RELATIVE_RESOLUTION = 1e-09
BALANCED_GROWTH_RELATIVE_TOLERANCE = 1e-08
SETTLED_RELATIVE_TOLERANCE = 1e-06
MAX_SRTS = 100
SLOWEST_MODE_TIME_CONSTANTS = math.log(4.0 / SETTLED_RELATIVE_TOLERANCE)
INTEGRATION_RTOL, INTEGRATION_ATOL_KG_M3 = (1e-06, 1e-10)
COMPILED_TRAIN_ROWS_RULE = "solver.ebpr_steady_state.COMPILED_TRAIN_ROWS_RULE: the trajectory reads each reactor's rate rows, and their derivatives in its free concentrations, from Python compiled once per trajectory from the installed rows (solver.pao_invasion.COMPILED_ROWS_RULE's compiler). The compiled reading is compared with pyomo's, row by row (implied rates and derivatives within COMPILED_ROWS_RELATIVE_TOLERANCE of the row's largest), at the trajectory's start and at the end of every leg, the settled state the last of them; a reactor whose rows do not compile or do not agree at the start is read interpreted. Where a later state disagrees, or the compiled trajectory refuses, the whole trajectory runs again from the start on pyomo's own rows, and that run answers or refuses. The record says how each reactor was read and why a trajectory ran again (rate_evaluation). The stability test of the solved state reads pyomo's own rows"

class EbprStabilityError(ValueError):
    """The stability of the seeded solution has no answer; the message names the check that failed."""

class EbprTrajectoryError(ValueError):
    """The trajectory from the seed has no settled state; the message names why."""

class _CompiledRowsDisagree(Exception):
    """COMPILED_TRAIN_ROWS_RULE: the compiled rows left pyomo's on the trajectory; it runs again interpreted."""

def _value(expr: Any) -> float:
    import pyomo.environ as pyo
    return float(pyo.value(expr))

def _per_day(var: Any) -> float:
    import pyomo.environ as pyo
    return float(pyo.value(pyo.units.convert(var, to_units=1 / pyo.units.day)))

def _flux_kg_d(port: Any, component: str) -> float:
    return _value(port.flow_vol[0.0]) * SECONDS_PER_DAY * _value(port.conc_mass_comp[0.0, component])

def ray_seed(model: Any, reactors: Sequence[Any], invasion: Dict[str, Any], *, srt_d: float, permeate_port: Any, waste_port: Any) -> Dict[str, Any]:
    """The pools to start from: the invading ray's per-reactor shape (``invasion``, the pin's ``pao_invasion`` record)"""
    fs = model.fs
    rows = invasion['reactors']
    if [row['unit'] for row in rows] != [unit.local_name for unit in reactors]:
        raise ValueError("the invasion record's reactors are not this train's")
    volumes = [_value(unit.volume[0.0]) for unit in reactors]
    shares = [[float(row['ray_share'][pool]) for pool in POOLS] for row in rows]
    pao_volume = math.fsum((v * share[0] for v, share in zip(volumes, shares)))
    pp_volume = math.fsum((v * share[2] for v, share in zip(volumes, shares)))
    if not (pao_volume > 0.0 and pp_volume > 0.0):
        raise ValueError(f'the invading ray carries no X_PAO or X_PP: {shares}')
    y_pao, b_pao = (_value(fs.rxn.Y_PAO), _per_day(fs.rxn.b_PAO))
    first_out = reactors[0].control_volume.properties_out[0.0]
    acetate_kg_d = _value(first_out.flow_vol) * SECONDS_PER_DAY * _value(first_out.conc_mass_comp['S_A'])
    phosphate_kg_d = _flux_kg_d(permeate_port, 'S_PO4') + _flux_kg_d(waste_port, 'S_PO4')
    rho = pp_volume / pao_volume
    limits = {'acetate': y_pao * acetate_kg_d * srt_d / (1.0 + b_pao * srt_d), 'phosphorus': phosphate_kg_d * srt_d / rho}
    binding = min(limits, key=limits.get)
    inventory = limits[binding]
    if not (math.isfinite(inventory) and inventory > 0.0):
        raise ValueError(f'the stated X_PAO inventory is not positive: {limits}')
    scale = inventory / pao_volume
    return {'basis': "the invading ray's per-reactor X_PAO/X_PHA/X_PP shape scaled to the X_PAO inventory min(Y_PAO A SRT / (1 + b_PAO SRT), P SRT / rho): A the acetate leaving the first reactor and P the phosphate discharged (permeate + waste) at the pinned solution, rho the ray's inventory-weighted X_PP/X_PAO; a start, not an answer", 'x_pao_inventory_kg_cod': inventory, 'binding_limit': binding, 'limits_kg_cod': limits, 'Y_PAO': y_pao, 'b_PAO_per_d': b_pao, 'srt_d': srt_d, 'first_reactor_acetate_kg_cod_d': acetate_kg_d, 'discharged_phosphate_kg_p_d': phosphate_kg_d, 'ray_x_pp_to_x_pao': rho, 'reactor_volumes_m3': volumes, 'seed_kg_m3': {unit.local_name: {pool: scale * share[j] for j, pool in enumerate(POOLS)} for unit, share in zip(reactors, shares)}}
FED_POOL_WASHOUT_RULE = "[CODE] ebpr_steady_state.FED_POOL_WASHOUT_RULE: a feed carrying PAO pools whose zero-pool start the invasion test answers NOT invaded (rate < 0) is rated at the washout steady state carrying the fed pools: the pin undone, the feed's pools restored, each reactor's pools started on the invasion record's ray shape at the fed pools' size (`fed_pool_seed`, a start only), the train's own dynamics settled (`settle`), ONE unpinned solve, the nitrifier branch check, the strict polish and the stability record (`ebpr_stability`, the fed inflow read by BALANCED_GROWTH_FED_POOLS_RULE), the state named fed_pool_washout on the record; an unanswered invasion test is still refused (FED_POOLS_WITHOUT_INVASION)"

def fed_pool_seed(units: Sequence[str], volumes_m3: Sequence[float], fed_pools_kg_m3: Dict[str, float], invasion: Dict[str, Any]) -> Dict[str, Any]:
    """FED_POOL_WASHOUT_RULE: the start of a washout state carrying fed pools, inside the storage rates' domain: the
    invasion record's own per-reactor ray shape (``ray_share`` of X_PAO, X_PHA, X_PP, answered at the pinned solution
    whether or not it invades), scaled so the train's volume-weighted X_PAO equals the fed pools' sum (kg COD-or-P/m3,
    a positive size). A feed carrying any one pool (X_PHA alone too) so starts every reactor with X_PAO and X_PP > 0 at
    the ray's X_PP/X_PAO, never 0/0 nor at a storage pole. A start, not an answer; refused by name where the record
    carries no usable ray."""
    pools = {pool: float(fed_pools_kg_m3.get(pool, 0.0)) for pool in POOLS}
    size = math.fsum(pools.values())
    if not all((math.isfinite(value) and value >= 0.0 for value in pools.values())) or not size > 0.0:
        raise ValueError(f'FED_POOL_SEED_UNDEFINED: the fed pools are not a positive start: {fed_pools_kg_m3}')
    rows = {row.get('unit'): row.get('ray_share') for row in invasion.get('reactors') or ()}
    if len(volumes_m3) != len(units) or (rows and list(units) != list(rows)):
        raise ValueError("FED_POOL_SEED_UNDEFINED: the invasion record's reactors are not this train's")
    if not rows or not all(rows.values()):
        k_max = invasion.get('k_max')
        if not (isinstance(k_max, (int, float)) and math.isfinite(k_max) and (k_max > 0.0)):
            raise ValueError('FED_POOL_SEED_UNDEFINED: the invasion record carries neither a ray shape nor K_MAX')
        pha, pp = START_DIRECTIONS[0]
        rows = {unit: {'X_PAO': 1.0, 'X_PHA': pha, 'X_PP': pp * float(k_max)} for unit in units}
    shares = []
    for unit in units:
        share = [rows[unit].get(pool) for pool in POOLS]
        if not all((isinstance(v, (int, float)) and math.isfinite(v) and (v >= 0.0) for v in share)):
            raise ValueError(f"FED_POOL_SEED_UNDEFINED: {unit}: the invading ray's shape is not stated: {share}")
        shares.append([float(v) for v in share])
    volume = math.fsum(volumes_m3)
    pao_volume = math.fsum((v * share[0] for v, share in zip(volumes_m3, shares)))
    if not (volume > 0.0 and pao_volume > 0.0 and all((share[0] > 0.0 and share[2] > 0.0 for share in shares))):
        raise ValueError(f'FED_POOL_SEED_UNDEFINED: the ray carries no X_PAO or X_PP in a reactor: {shares}')
    scale = size * volume / pao_volume
    return {'basis': "the washout state carrying the fed pools: the invasion record's per-reactor ray shape scaled so the volume-weighted X_PAO equals the fed pools' sum (the zero-pool start is not invaded); a start, not an answer", 'state': 'fed_pool_washout', 'fed_pools_kg_m3': pools, 'fed_pools_sum_kg_m3': size, 'invasion_rate_per_d': invasion.get('invasion_rate_per_d'), 'seed_kg_m3': {unit: {pool: scale * share[j] for j, pool in enumerate(POOLS)} for unit, share in zip(units, shares)}}

class TrainDynamics:
    """The reactor train's explicit dynamics dc/dt (kg/m3/d) over every free outlet concentration of every reactor:
    CSTR transport, the feed and the membrane-retentate x RAS return into the first reactor (the solved flows and splits,
    which no concentration moves), and N^T r with each installed rate read implicitly from its row at the state set.
    A held concentration (the aerobic DO set point) is a constant input, never a state. A reactor aerated at a stated
    KLa (the reacting membrane tank, actions.MEMBRANE_TANK_TARGET) adds its O2 transfer KLa (S_O_eq - S_O2) to its
    free S_O2 state, in the generation term."""

    def __init__(self, model: Any, reactors: Sequence[Any]) -> None:
        import numpy as np
        from pyomo.common.collections import ComponentSet
        from pyomo.core.expr.calculus.derivatives import Modes, differentiate
        from pyomo.core.expr.visitor import identify_variables
        self._differentiate, self._mode = (differentiate, Modes.reverse_numeric)
        fs = model.fs
        self.components = [str(c) for c in fs.props.solute_set]
        self.reactors = list(reactors)
        self.reactions = [str(r) for r in fs.rxn.rate_reaction_idx]
        stoichiometry = fs.rxn.rate_reaction_stoichiometry
        nu = np.array([[_value(stoichiometry.get((r, 'Liq', c), 0)) for c in self.components] for r in self.reactions])
        self.states: List[tuple] = []
        for unit in self.reactors:
            out = unit.control_volume.properties_out[0.0]
            self.states.extend(((unit.local_name, c) for c in self.components if not out.conc_mass_comp[c].fixed))
        self.index = {state: i for i, state in enumerate(self.states)}
        size = len(self.states)
        volumes = [_value(unit.volume[0.0]) for unit in self.reactors]
        flows = [_value(unit.control_volume.properties_out[0.0].flow_vol) * SECONDS_PER_DAY for unit in self.reactors]
        recycle = _value(fs.SludgeSplitter.split_fraction[0.0, 'recycle'])
        feed = fs.MX1.feed_water_state[0.0]
        feed_flow = _value(feed.flow_vol) * SECONDS_PER_DAY
        self.transport = np.zeros((size, size))
        self.inflow = np.zeros(size)
        links_of = getattr(model, 'reactor_links', None)
        if callable(links_of):
            self._linked_transport(links_of, volumes, flows, feed, feed_flow)
        for k, unit in enumerate(self.reactors if not callable(links_of) else ()):
            for c in self.components:
                i = self.index.get((unit.local_name, c))
                if i is None:
                    continue
                self.transport[i, i] -= flows[k] / volumes[k]
                if k:
                    upstream, coefficient = (self.reactors[k - 1], flows[k - 1] / volumes[k])
                else:
                    upstream = self.reactors[-1]
                    returned = (1.0 - _value(fs.MBR.split_fraction[0.0, 'permeate', c])) * recycle
                    coefficient = returned * flows[-1] / volumes[0]
                    self.inflow[i] += feed_flow * _value(feed.conc_mass_comp[c]) / volumes[0]
                j = self.index.get((upstream.local_name, c))
                if j is None:
                    self.inflow[i] += coefficient * _value(upstream.control_volume.properties_out[0.0].conc_mass_comp[c])
                else:
                    self.transport[i, j] += coefficient
        for item in getattr(model, 'native_side_feeds', ()):
            side = item['feed'].properties[0.0]
            side_flow = _value(side.flow_vol) * SECONDS_PER_DAY
            k = 0 if item['into'] is None else next((k for k, unit in enumerate(self.reactors) if unit is item['into']), None)
            if k is None:
                raise EbprStabilityError(f'side feed {item['role']} enters {item['into'].local_name}, outside the train')
            for c in self.components:
                i = self.index.get((self.reactors[k].local_name, c))
                if i is None:
                    continue
                share = 1.0 if item['into'] is not None else (1.0 - _value(fs.MBR.split_fraction[0.0, 'permeate', c])) * recycle
                self.inflow[i] += share * side_flow * _value(side.conc_mass_comp[c]) / volumes[k]
        self._blocks = []
        for unit in self.reactors:
            block = unit.control_volume.reactions[0.0]
            out = unit.control_volume.properties_out[0.0]
            free = [(c, out.conc_mass_comp[c]) for c in self.components if (unit.local_name, c) in self.index]
            allowed = ComponentSet((var for _, var in free))
            rows, rates, coefficients = ([], [], [])
            for r in self.reactions:
                row, rate = (block.rate_expression[r], block.reaction_rate[r])
                stray = [var.name for var in identify_variables(row.body, include_fixed=False) if var is not rate and var not in allowed]
                if stray:
                    raise EbprStabilityError(f"rate_expression[{r}] of {unit.local_name} reads free variables other than its rate and the reactor's concentrations: {stray[:5]}")
                coefficient = float(differentiate(row.body, wrt=rate, mode=self._mode))
                if coefficient == 0.0:
                    raise EbprStabilityError(f'rate_expression[{r}] does not define reaction_rate[{r}]')
                (rows.append(row), rates.append(rate), coefficients.append(coefficient))
            branches = nox_n_source_branches(fs.rxn, block, self.reactions)
            for _i, r, expression, _delta in branches:
                stray = [var.name for var in identify_variables(expression.expr, include_fixed=False) if var not in allowed]
                if stray:
                    raise EbprStabilityError(f"the nitrate N-source branch of {r} in {unit.local_name} reads free variables other than the reactor's concentrations: {stray[:5]}")
            columns = [self.components.index(c) for c, _ in free]
            branch_nu = np.array([[nu[i, k] + delta.get(self.components[k], 0.0) for k in columns] for i, _r, _e, delta in branches]).reshape(len(branches), len(columns))
            self._blocks.append({'vars': [var for _, var in free], 'index': [self.index[unit.local_name, c] for c, _ in free], 'rows': rows, 'rates': rates, 'coefficients': coefficients, 'branches': branches, 'nu': np.vstack([nu[:, columns], branch_nu])})
        self.aeration = []
        for unit in self.reactors:
            if getattr(getattr(unit, 'config', None), 'has_aeration', False):
                i = self.index.get((unit.local_name, 'S_O2'))
                if i is not None:
                    self.aeration.append((i, _value(unit.KLa) * 24.0, _value(unit.S_O_eq)))
        self.initial = self.state()

    def _linked_transport(self, links_of: Any, volumes: Sequence[float], flows: Sequence[float], feed: Any, feed_flow: float) -> None:
        """The transport and inflows of a train stating its ``reactor_links`` (see ``__init__``)."""
        for k, unit in enumerate(self.reactors):
            for c in self.components:
                i = self.index.get((unit.local_name, c))
                if i is None:
                    continue
                self.transport[i, i] -= flows[k] / volumes[k]
                if not k:
                    self.inflow[i] += feed_flow * _value(feed.conc_mass_comp[c]) / volumes[0]
        for c in self.components:
            for source, destination, fraction in links_of(c):
                i = self.index.get((self.reactors[destination].local_name, c))
                if i is None:
                    continue
                coefficient = fraction * flows[source] / volumes[destination]
                upstream = self.reactors[source]
                j = self.index.get((upstream.local_name, c))
                if j is None:
                    self.inflow[i] += coefficient * _value(upstream.control_volume.properties_out[0.0].conc_mass_comp[c])
                else:
                    self.transport[i, j] += coefficient

    def state(self):
        """The current values of the states."""
        import numpy as np
        values = np.zeros(len(self.states))
        for block in self._blocks:
            values[block['index']] = [_value(var) for var in block['vars']]
        return values

    def set_state(self, values) -> None:
        for block in self._blocks:
            for var, value in zip(block['vars'], values[block['index']]):
                var.set_value(float(value), skip_validation=True)

    @staticmethod
    def _split(block, rows, branches):
        """The rows' implied values, each branched row less its branch's, then the branches' (NOX_N_SOURCE_RULE)."""
        rows = list(rows)
        for (i, _r, _e, _d), branch in zip(block['branches'], branches):
            rows[i] = rows[i] - branch
        return rows + list(branches)

    def _rates_per_d(self, block) -> List[float]:
        implied = [(_value(rate) - (_value(row.body) - _value(row.upper)) / coefficient) * SECONDS_PER_DAY for row, rate, coefficient in zip(block['rows'], block['rates'], block['coefficients'])]
        return self._split(block, implied, [_value(expression) * SECONDS_PER_DAY for _i, _r, expression, _d in block['branches']])

    def compile_rows(self, start) -> List[Dict[str, Any]]:
        """COMPILED_TRAIN_ROWS_RULE: compile every reactor's rows and compare them with pyomo's at the state ``start``;
        one record per reactor, how it is read from here on. The model's concentrations are left at ``start``."""
        import numpy as np
        from pyomo.core.expr.calculus.derivatives import Modes
        records = []
        for unit, block in zip(self.reactors, self._blocks):
            record: Dict[str, Any] = {'unit': unit.local_name, 'mode': 'interpreted', 'tolerance_relative': COMPILED_ROWS_RELATIVE_TOLERANCE}
            records.append(record)
            try:
                bodies = [row.body for row in block['rows']] + [e.expr for _i, _r, e, _d in block['branches']]
                values = _compile_expressions(bodies, block['vars'], f'train rows of {unit.local_name}')
                derivatives = [derivative for body in bodies for derivative in self._differentiate(body, wrt_list=block['vars'], mode=Modes.reverse_symbolic)]
                gradients = _compile_expressions(derivatives, block['vars'], f'train row derivatives of {unit.local_name}')
                offset = np.array([_value(rate) + _value(row.upper) / coefficient for row, rate, coefficient in zip(block['rows'], block['rates'], block['coefficients'])]) * SECONDS_PER_DAY
                scale = -SECONDS_PER_DAY / np.array(block['coefficients'])
                compiled = (values, gradients, len(block['rows']), offset, scale)
                self.set_state(start)
                deviation = self._deviation(block, compiled, start)
                record['largest_relative_deviation'] = deviation if math.isfinite(deviation) else None
                record['states_compared'] = 1
                if deviation <= COMPILED_ROWS_RELATIVE_TOLERANCE:
                    block['compiled'] = compiled
                    record['mode'] = 'compiled'
                else:
                    record['reason'] = 'the compiled rows differ from the interpreted rows past the tolerance'
            except Exception as exc:
                record['reason'] = f'{type(exc).__name__}: {exc}'
        return records

    def _deviation(self, block, compiled, values) -> float:
        """The largest relative deviation of ``block``'s compiled rows from pyomo's at ``values``, where the model
        stands: each row's rate and derivatives against the row's largest interpreted one; infinite where either reading
        is not finite."""
        import numpy as np
        at = np.asarray(values, dtype=float)[block['index']]
        exact = np.column_stack([self._rates_per_d(block), self._rate_derivatives(block)])
        fast = np.column_stack([self._compiled_rates(block, compiled, at), self._compiled_rate_derivatives(block, compiled, at)])
        if not (np.isfinite(exact).all() and np.isfinite(fast).all()):
            return math.inf
        largest, error = (np.max(np.abs(exact), axis=1), np.max(np.abs(fast - exact), axis=1))
        return float(np.max(np.where(error == 0.0, 0.0, error / np.where(largest > 0.0, largest, np.finfo(float).tiny))))

    def check_compiled(self, values, records: Sequence[Dict[str, Any]]) -> None:
        """COMPILED_TRAIN_ROWS_RULE: every compiled reactor compared with pyomo's rows again at ``values`` (``records``
        carry the largest deviation seen); raises `_CompiledRowsDisagree` past the tolerance."""
        self.set_state(values)
        for block, record in zip(self._blocks, records):
            if 'compiled' not in block:
                continue
            deviation = self._deviation(block, block['compiled'], values)
            record['largest_relative_deviation'] = max(record['largest_relative_deviation'], deviation) if math.isfinite(deviation) else None
            record['states_compared'] += 1
            if not deviation <= COMPILED_ROWS_RELATIVE_TOLERANCE:
                raise _CompiledRowsDisagree(f"{record['unit']}: the compiled rows differ from the interpreted rows by {deviation:.3g} of a row's largest, past the tolerance")

    def read_interpreted(self) -> None:
        """Read every reactor's rows as pyomo's from here on."""
        for block in self._blocks:
            block.pop('compiled', None)

    def _compiled_rates(self, block, compiled, values):
        import numpy as np
        read, _, count, offset, scale = compiled
        bodies = np.array(read(*values.tolist()), dtype=float)
        return np.array(self._split(block, offset + scale * bodies[:count], bodies[count:] * SECONDS_PER_DAY))

    def _compiled_rate_derivatives(self, block, compiled, values):
        import numpy as np
        _, read, count, _, scale = compiled
        gradients = np.array(read(*values.tolist()), dtype=float).reshape(-1, len(values))
        return np.array(self._split(block, scale[:, None] * gradients[:count], gradients[count:] * SECONDS_PER_DAY))

    def generation(self, values):
        """N^T r at ``values`` (kg/m3/d); the model's concentrations are left at ``values`` where a reactor is read
        interpreted."""
        import numpy as np
        if not all(('compiled' in block for block in self._blocks)):
            self.set_state(values)
        out = np.zeros(len(self.states))
        for block in self._blocks:
            compiled = block.get('compiled')
            rates = np.array(self._rates_per_d(block)) if compiled is None else self._compiled_rates(block, compiled, np.asarray(values, dtype=float)[block['index']])
            out[block['index']] = block['nu'].T @ rates
        for i, kla_per_d, saturation in self.aeration:
            out[i] += kla_per_d * (saturation - values[i])
        return out

    def _rate_derivatives(self, block):
        """d(rate)/d(the reactor's free concentrations) (1/d), one row per process, at the model's state."""
        import numpy as np
        implied = [np.array([-float(d) / coefficient * SECONDS_PER_DAY for d in self._differentiate(row.body, wrt_list=block['vars'], mode=self._mode)]) for row, coefficient in zip(block['rows'], block['coefficients'])]
        branches = [np.array([float(d) * SECONDS_PER_DAY for d in self._differentiate(expression.expr, wrt_list=block['vars'], mode=self._mode)]) for _i, _r, expression, _d in block['branches']]
        return np.array(self._split(block, implied, branches))

    def rhs(self, values):
        return self.inflow + self.transport @ values + self.generation(values)

    def jacobian(self, values):
        """d(dc/dt)/dc at ``values`` (1/d), each rate's derivative implied by its row."""
        import numpy as np
        if not all(('compiled' in block for block in self._blocks)):
            self.set_state(values)
        out = self.transport.copy()
        for block in self._blocks:
            compiled = block.get('compiled')
            d_rates = self._rate_derivatives(block) if compiled is None else self._compiled_rate_derivatives(block, compiled, np.asarray(values, dtype=float)[block['index']])
            out[np.ix_(block['index'], block['index'])] += block['nu'].T @ d_rates
        for i, kla_per_d, _ in self.aeration:
            out[i, i] -= kla_per_d
        return out

    def relative_residual(self, values):
        """``(|dc/dt| / allowed scale per row, dc/dt)``: each row against its largest term, floored at the native
        resolution x the largest row scale."""
        import numpy as np
        transported = self.transport @ values
        diagonal = np.diag(self.transport) * values
        generated = self.generation(values)
        value = self.inflow + transported + generated
        scale = np.maximum.reduce([np.abs(self.inflow), np.abs(diagonal), np.abs(transported - diagonal), np.abs(generated)])
        allowed = np.maximum(scale, NATIVE_RELATIVE_RESOLUTION / DYNAMICS_RELATIVE_TOLERANCE * float(np.max(scale)))
        return (np.abs(value) / allowed, value)

def settle(dynamics: TrainDynamics, start, *, srt_d: float) -> Dict[str, Any]:
    """Integrate the train dynamics from ``start`` in legs of ``srt_d`` until every row is settled (its |dc/dt| within
    SETTLED_RELATIVE_TOLERANCE of `TrainDynamics.relative_residual`'s scale), within the horizon (MAX_SRTS, then the
    slowest mode's SLOWEST_MODE_TIME_CONSTANTS); the settled state and the record (``horizon`` once the SRT budget is
    spent). Raises `EbprTrajectoryError` if the integration fails, the slowest mode where the SRT budget ends is not
    stable, or nothing settles within the horizon. The rows are read compiled where the dynamics compile them
    (COMPILED_TRAIN_ROWS_RULE); no refusal rests on the compiled reading."""
    import numpy as np
    values = np.clip(np.asarray(start, dtype=float), 0.0, None)
    if not hasattr(dynamics, 'compile_rows'):
        return _settle(dynamics, values, srt_d=srt_d)
    records = dynamics.compile_rows(values)
    evaluation: Dict[str, Any] = {'reactors': records}
    if any((record['mode'] == 'compiled' for record in records)):
        try:
            return {**_settle(dynamics, values, srt_d=srt_d, at_leg=lambda at: dynamics.check_compiled(at, records)), 'rate_evaluation': evaluation}
        except Exception as exc:
            evaluation['ran_again_interpreted'] = f'{type(exc).__name__}: {exc}'
            dynamics.read_interpreted()
            for record in records:
                record['mode'] = 'interpreted'
    return {**_settle(dynamics, values, srt_d=srt_d), 'rate_evaluation': evaluation}

def _settle(dynamics: Any, values, *, srt_d: float, at_leg: Any=None) -> Dict[str, Any]:
    """`settle`'s integration on the rows ``dynamics`` reads now; ``at_leg(values)``, where given, is called at the end
    of every leg, before the state there is judged."""
    import numpy as np
    from scipy.integrate import solve_ivp
    legs, days, leg_days, horizon_days, horizon = (0, 0.0, srt_d, MAX_SRTS * srt_d, None)
    pools = [i for i, (_, c) in enumerate(dynamics.states) if c in POOLS]
    history = []
    while True:
        if days >= horizon_days:
            if horizon is not None:
                break
            mode = dominant_mode(dynamics.jacobian(values), [f'{unit}.{c}' for unit, c in dynamics.states])
            horizon = {key: mode[key] for key in ('dominant_eigenvalue_per_d', 'dominant_eigenvalue_imag_per_d', 'resolution_per_d', 'verdict', 'dominant_mode_states')}
            if mode['verdict'] != 'stable':
                raise EbprTrajectoryError(f'the trajectory from the seed did not settle in {MAX_SRTS} SRTs ({days:g} d) and its slowest mode there is {mode['verdict']} ({mode['dominant_eigenvalue_per_d']!r} per d): no horizon; largest relative rate {history[-1]['largest_relative_rate']!r}, last pools {history[-1]['pools_kg_m3']}')
            time_constant_d = -1.0 / mode['dominant_eigenvalue_per_d']
            leg_days, horizon_days = (max(srt_d, time_constant_d), days + SLOWEST_MODE_TIME_CONSTANTS * time_constant_d)
            horizon.update({'srt_budget_days': days, 'time_constant_d': time_constant_d, 'time_constants': SLOWEST_MODE_TIME_CONSTANTS, 'horizon_days': horizon_days, 'leg_days': leg_days})
        legs += 1
        solution = solve_ivp(lambda _t, y: dynamics.rhs(np.clip(y, 0.0, None)), (0.0, leg_days), values, method='BDF', jac=lambda _t, y: dynamics.jacobian(np.clip(y, 0.0, None)), rtol=INTEGRATION_RTOL, atol=INTEGRATION_ATOL_KG_M3)
        if not solution.success:
            raise EbprTrajectoryError(f"the trajectory's integration failed on leg {legs}: {solution.message}")
        values = np.clip(solution.y[:, -1], 0.0, None)
        days += leg_days
        if at_leg is not None:
            at_leg(values)
        relative, _ = dynamics.relative_residual(values)
        worst = float(np.max(relative))
        history.append({'day': days, 'largest_relative_rate': worst, 'pools_kg_m3': {f'{dynamics.states[i][0]}.{dynamics.states[i][1]}': float(values[i]) for i in pools}})
        if worst <= SETTLED_RELATIVE_TOLERANCE:
            return {'values': values, 'legs': legs, 'days': days, 'largest_relative_rate': worst, 'history': history[-3:], 'leg_days': srt_d, **({'horizon': horizon} if horizon else {})}
    raise EbprTrajectoryError(f'the trajectory from the seed did not settle within its horizon ({days:g} d: {MAX_SRTS} SRTs, then {SLOWEST_MODE_TIME_CONSTANTS:.3g} time constants of its slowest mode, {horizon['dominant_eigenvalue_per_d']!r} per d): largest relative rate {history[-1]['largest_relative_rate']!r}, last pools {history[-1]['pools_kg_m3']}')
MLR_SEED_RULE = "[CODE] solver.ebpr_steady_state.MLR_SEED_RULE: on a two-return train the MLR blocks are seeded at the last aerobic stage's settled outlet, and a side mix fed by that outlet weights it by the MLR split's forward flow"
MLR_SOURCE_NAME_RULE = '[CODE] solver.ebpr_steady_state.MLR_SOURCE_NAME_RULE: a two-return train records its MLR source (the last aerobic stage) by its local name under model.fs, never as a second attribute of the component; mlr_source resolves it'

def record_mlr_source(model: Any, unit: Any) -> None:
    """`MLR_SOURCE_NAME_RULE`: record ``unit`` (a component of ``model.fs``) as the MLR source by its local name."""
    if unit.parent_block() is not model.fs:
        raise ValueError(f'the MLR source must be a unit of model.fs; got {unit.name!r} ({MLR_SOURCE_NAME_RULE})')
    model.mlr_source_unit_name = unit.local_name

def mlr_source(model: Any) -> Any:
    """`MLR_SOURCE_NAME_RULE`: the recorded MLR source unit, or None on a train with one return. A model that carries
    the unit itself as ``mlr_source_unit`` (a plain namespace, never a Pyomo block) is read as it is."""
    name = getattr(model, 'mlr_source_unit_name', None)
    if name is not None:
        return getattr(model.fs, name)
    return getattr(model, 'mlr_source_unit', None)

def mlr_seed_sources(model: Any) -> Dict[int, Any]:
    """`MLR_SEED_RULE`: ``{id(block): the last aerobic stage's outlet}`` for every MLR block of a two-return train
    (the split's mixed, forward and recycle states, the return pressure changer's in and out, the mixer's MLR inlet);
    empty on a train with one return."""
    source = mlr_source(model)
    if source is None:
        return {}
    fs, outlet = (model.fs, source.control_volume.properties_out[0.0])
    blocks = [fs.MLRSplit.mixed_state[0.0], fs.MLRSplit.forward_state[0.0], fs.MLRSplit.internal_recycle_state[0.0], fs.MLRPressure.control_volume.properties_in[0.0], fs.MLRPressure.control_volume.properties_out[0.0], fs.MX1.internal_recycle_state[0.0]]
    return {id(block): outlet for block in blocks}

def upstream_flow(model: Any, upstream: Any) -> float:
    """`MLR_SEED_RULE`: the flow a side mix weights its upstream outlet by: the MLR split's forward flow where the
    upstream is the MLR source's outlet, else the outlet's own flow."""
    source = mlr_source(model)
    if source is not None and upstream is source.control_volume.properties_out[0.0]:
        return _value(model.fs.MLRSplit.forward_state[0.0].flow_vol)
    return _value(upstream.flow_vol)
RAS_MIX_SEED_RULE = '[CODE] solver.ebpr_steady_state.RAS_MIX_SEED_RULE: a membrane-tank return into the aerobic zone is seeded at its mixer as the pre-anoxic outlet and the return mixed by flow; MX1 mixes the feed and the MLR only'

def ras_mixer(model: Any) -> Any:
    """`RAS_MIX_SEED_RULE`: the mixer the membrane-tank return enters the aerobic zone by, or None."""
    return getattr(model.fs, 'RASMixer', None)

def mixed_seed(parts: Sequence[tuple], components: Sequence[str]) -> Dict[str, float]:
    """The flow-weighted concentration of ``parts`` (``(flow, state)`` pairs), per component, summed in part order."""
    total = sum((flow for flow, _ in parts))
    return {c: sum((flow * _value(state.conc_mass_comp[c]) for flow, state in parts)) / total for c in components}

def load_train_state(model: Any, reactors: Sequence[Any], dynamics: TrainDynamics, values, *, boundary_blocks: Sequence[Any]) -> int:
    """Put a train state into every free stream block of the model before a solve: each reactor's outlet at ``values``
    (``dynamics``' states), the next reactor's inlet at its upstream outlet, the mixer outlet and the first reactor's
    inlet as the feed and the recycle mixed, and every other block (membrane, splitter, RAS, products, the mixer's
    recycle inlet) at the last reactor's outlet times its own ratio to it at the pinned solution, per component: the
    splits are fixed, so that ratio is a constant of the hydraulics (for a pool, zero at the pin, the ratio of the
    block's own largest particulate). The pinned last-reactor state is read off the membrane's inlet block, which the
    trajectory never moves (it moves the reactor outlets). The feed and its mixer inlet are a frozen boundary. The
    reactors' rates, extents, generations and free injections (the DO set point's oxygen) follow. Returns the count of
    blocks set."""
    from pyomo.util.calc_var_value import calculate_variable_from_constraint
    from watertap_engine_mcp.solver.nitrifier_invasion import _stream_blocks
    fs = model.fs
    components = dynamics.components
    last = reactors[-1].control_volume.properties_out[0.0]
    membrane_inlet = fs.MBR.inlet.conc_mass_comp[0.0, components[0]].parent_block()
    before_last = {c: _value(membrane_inlet.conc_mass_comp[c]) for c in components}
    blocks = [block for block in _stream_blocks(model) if id(block) not in {id(b) for b in boundary_blocks}]
    before = {id(block): {c: _value(block.conc_mass_comp[c]) for c in components} for block in blocks}
    dynamics.set_state(values)
    after_last = {c: _value(last.conc_mass_comp[c]) for c in components}
    reactor_outlets = {id(unit.control_volume.properties_out[0.0]) for unit in reactors}
    inlets = {id(unit.control_volume.properties_in[0.0]): reactors[k - 1].control_volume.properties_out[0.0] for k, unit in enumerate(reactors) if k}
    mixed = {id(fs.MX1.mixed_state[0.0]), id(reactors[0].control_volume.properties_in[0.0])}
    side_mixes = []
    for item in getattr(model, 'native_side_feeds', ()):
        mixer, side = (item['mixer'], item['feed'].properties[0.0])
        into = item['into']
        upstream = last if into is None else inlets.pop(id(into.control_volume.properties_in[0.0]))
        inlets[id(mixer.upstream_state[0.0])] = upstream
        targets = [mixer.mixed_state[0.0]] + ([] if into is None else [into.control_volume.properties_in[0.0]])
        side_mixes.append((targets, upstream, side))
        mixed.update((id(block) for block in targets))
        if into is None:
            q_up, q_side = (_value(upstream.flow_vol), _value(side.flow_vol))
            after_last = {c: (q_up * after_last[c] + q_side * _value(side.conc_mass_comp[c])) / (q_up + q_side) for c in components}
    inlets.update(mlr_seed_sources(model))
    ras_mix = None
    mixer = ras_mixer(model)
    if mixer is not None:
        into = reactors[model.ras_return_reactor_index]
        upstream = inlets.pop(id(into.control_volume.properties_in[0.0]))
        inlets[id(mixer.upstream_state[0.0])] = upstream
        ras_mix = ([mixer.mixed_state[0.0], into.control_volume.properties_in[0.0]], upstream, mixer.recycle_state[0.0])
        mixed.update((id(block) for block in ras_mix[0]))

    def put(block, component, value):
        var = block.conc_mass_comp[component]
        if not var.fixed:
            var.set_value(max(float(value), 0.0), skip_validation=True)
    touched = 0
    downstream = [block for block in blocks if id(block) not in reactor_outlets and id(block) not in inlets and (id(block) not in mixed)]
    for block in downstream:
        old = before[id(block)]
        reference = max((c for c in components if c.startswith('X_') and c not in POOLS and (before_last[c] > 0.0)), key=lambda c: old[c])
        for c in components:
            ratio = old[c] / before_last[c] if before_last[c] > 0.0 else old[reference] / before_last[reference]
            put(block, c, after_last[c] * ratio)
        touched += 1
    for block in blocks:
        upstream = inlets.get(id(block))
        if upstream is not None:
            for c in components:
                put(block, c, _value(upstream.conc_mass_comp[c]))
            touched += 1
    for targets, upstream, side in side_mixes:
        seed = mixed_seed([(upstream_flow(model, upstream), upstream), (_value(side.flow_vol), side)], components)
        for block in targets:
            for c in components:
                put(block, c, seed[c])
            touched += 1
    if ras_mix is not None:
        targets, upstream, returned = ras_mix
        seed = mixed_seed([(_value(upstream.flow_vol), upstream), (_value(returned.flow_vol), returned)], components)
        for block in targets:
            for c in components:
                put(block, c, seed[c])
            touched += 1
    mixer_inlets = [getattr(fs.MX1, f'{name}_state')[0.0] for name in ('feed_water', 'recycle', 'internal_recycle') if hasattr(fs.MX1, f'{name}_state')]
    seed = mixed_seed([(_value(inlet.flow_vol), inlet) for inlet in mixer_inlets], components)
    for block in (fs.MX1.mixed_state[0.0], reactors[0].control_volume.properties_in[0.0]):
        for c in components:
            put(block, c, seed[c])
        touched += 1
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
    return touched + len(reactors)

def seeded_start(model: Any, reactors: Sequence[Any], seed: Dict[str, Any]):
    """The trajectory's dynamics and start: the pinned solution's state with each reactor's pools at ``seed`` (set on
    the reactor outlets first: the pool rate rows read 0/0 at the pin)."""
    for unit in reactors:
        state = unit.control_volume.properties_out[0.0]
        for pool, value in seed['seed_kg_m3'][unit.local_name].items():
            state.conc_mass_comp[pool].set_value(value, skip_validation=True)
    dynamics = TrainDynamics(model, reactors)
    return (dynamics, dynamics.initial.copy())
BALANCED_GROWTH_FED_POOLS_RULE = "[CODE] ebpr_steady_state.BALANCED_GROWTH_FED_POOLS_RULE: the balanced-growth read checks the solved pools against pao_invasion's pool balances plus the constant pool inflow the train receives (the feed and the native side feeds, TrainDynamics.inflow on each reactor's X_PAO/X_PHA/X_PP), so a feed carrying pools (the route's own waste returned by the plant's recycles) is balanced at its steady state; the inflow enters only where every pool state of every reactor is free (a held pool's upstream term is already inside the invasion transport), else the homogeneous read stands and says so; the Euler check and the pool-block eigenvalue stay on the homogeneous part"

def pool_inflow(dynamics: Any, reactors: Sequence[Any]):
    """BALANCED_GROWTH_FED_POOLS_RULE: the constant pool inflow (kg/m3/d) ordered reactor-major over POOLS, or None
    where a pool state of a reactor is held."""
    import numpy as np
    rows = []
    for unit in reactors:
        for pool in POOLS:
            i = dynamics.index.get((unit.local_name, pool))
            if i is None:
                return None
            rows.append(float(dynamics.inflow[i]))
    return np.array(rows)

def _balanced_growth(model: Any, reactors: Sequence[Any], pool_reactions: Sequence[str], source: Any=None) -> Dict[str, Any]:
    """The invasion test's pool machinery read at the solved pools (the rest of the state as solved), with ``source``
    the constant pool inflow (BALANCED_GROWTH_FED_POOLS_RULE; None: the homogeneous read); the pools are restored to
    their solved values either way."""
    import numpy as np
    saved = [[_value(unit.control_volume.reactions[0.0].conc_mass_comp_ref[pool]) for pool in POOLS] for unit in reactors]
    try:
        rates = [_ReactorRates(unit, model.fs.rxn, pool_reactions) for unit in reactors]
        transport = _transport_matrix(_train(model, reactors))
        dynamics = _Dynamics(rates, transport)
        v = np.array([x for row in saved for x in row])
        f = dynamics.f(v)
        transported = transport @ v
        inflow = np.zeros_like(f) if source is None else np.asarray(source, dtype=float)
        balance = f + inflow
        homogeneous_scale = float(max(np.max(np.abs(transported)), np.max(np.abs(f - transported))))
        scale = max(homogeneous_scale, float(np.max(np.abs(inflow))))
        jac = dynamics.jacobian(v)
        euler = float(np.max(np.abs(jac @ v - f)))
        eigenvalues = np.linalg.eigvals(jac)
    finally:
        for unit, row in zip(reactors, saved):
            for pool, value in zip(POOLS, row):
                unit.control_volume.reactions[0.0].conc_mass_comp_ref[pool].set_value(value, skip_validation=True)
    total = float(v.sum())
    return {'method': "pao_invasion's pool balances F(v) (transport + N^T r of " + ', '.join(pool_reactions) + ') at the solved pools, every other state as solved' + (', plus the constant pool inflow (BALANCED_GROWTH_FED_POOLS_RULE)' if source is not None else '; no pool inflow added (a held pool state, BALANCED_GROWTH_FED_POOLS_RULE)'), 'pool_inflow_max_kg_m3_d': float(np.max(np.abs(inflow))), 'relative_residual': float(np.max(np.abs(balance))) / scale if scale > 0 else None, 'rate_per_d': float(balance.sum()) / total if total > 0 else None, 'euler_relative_residual': euler / homogeneous_scale if homogeneous_scale > 0 else None, 'pool_block_dominant_eigenvalue_per_d': float(max(eigenvalues.real)), 'tolerance': BALANCED_GROWTH_RELATIVE_TOLERANCE, 'balanced': bool(scale > 0 and float(np.max(np.abs(balance))) <= BALANCED_GROWTH_RELATIVE_TOLERANCE * scale)}

def dominant_mode(jacobian, names: Sequence[str]) -> Dict[str, Any]:
    """The dominant eigenvalue of ``jacobian`` (1/d), its resolution (EIGENVALUE_RELATIVE_RESOLUTION x the infinity
    norm), the verdict (``stable`` below minus the resolution, ``unstable`` above it, else ``undecided``), the leading
    eigenvalues and the states ``names`` the dominant mode moves most."""
    import numpy as np
    eigenvalues, vectors = np.linalg.eig(jacobian)
    order = np.argsort(-eigenvalues.real)
    dominant = eigenvalues[order[0]]
    resolution = EIGENVALUE_RELATIVE_RESOLUTION * float(np.max(np.sum(np.abs(jacobian), axis=1)))
    vector = np.abs(vectors[:, order[0]])
    return {'dominant_eigenvalue_per_d': float(dominant.real), 'dominant_eigenvalue_imag_per_d': float(dominant.imag), 'leading_eigenvalues_per_d': [[float(eigenvalues[i].real), float(eigenvalues[i].imag)] for i in order[:6]], 'dominant_mode_states': [[names[i], float(vector[i])] for i in np.argsort(-vector)[:5]], 'resolution_per_d': resolution, 'verdict': 'stable' if dominant.real < -resolution else 'unstable' if dominant.real > resolution else 'undecided'}

def ebpr_stability(model: Any, reactors: Sequence[Any], *, pool_reactions: Sequence[str]) -> Dict[str, Any]:
    """The stability record of the solved (unpinned) state: the explicit train dynamics checked against the solved
    balances, the dominant eigenvalue of their plain Jacobian with its resolution and verdict, and the balanced-growth
    read. Raises `EbprStabilityError` naming the check with no answer (the dynamics do not hold at the solved state)."""
    import numpy as np
    dynamics = TrainDynamics(model, reactors)
    relative, value = dynamics.relative_residual(dynamics.initial)
    worst = int(np.argmax(relative))
    if relative[worst] > DYNAMICS_RELATIVE_TOLERANCE:
        raise EbprStabilityError(f'the explicit train dynamics do not hold at the solved state: {dynamics.states[worst]} dc/dt {float(value[worst])!r} kg/m3/d (relative {float(relative[worst])!r} > {DYNAMICS_RELATIVE_TOLERANCE})')
    return {'ruling': EBPR_ROUTE_RULING_ID, 'method': 'plain Jacobian of the reactor-train dynamics dc/dt over every free outlet concentration of every reactor (CSTR transport, membrane split, RAS split, N^T r from every installed rate row read implicitly), at the solved state; dominant eigenvalue', 'states': len(dynamics.states), 'dynamics_relative_residual': float(relative[worst]), **dominant_mode(dynamics.jacobian(dynamics.initial), [f'{unit}.{component}' for unit, component in dynamics.states]), 'balanced_growth': _balanced_growth(model, reactors, pool_reactions, pool_inflow(dynamics, reactors)), 'pools_kg_m3': {unit.local_name: {pool: _value(unit.control_volume.properties_out[0.0].conc_mass_comp[pool]) for pool in POOLS} for unit in reactors}}
