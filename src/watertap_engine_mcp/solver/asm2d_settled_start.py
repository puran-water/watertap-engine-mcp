"""The stock ASM2d recycle trains solved from the steady state the plant settles to.

The per-unit initialization leaves the recycle open by kilograms per second, and IPOPT then wanders: it converged or
failed on a few per cent of feed flow, and where it converged it could stop on a root that no start of the plant
reaches (issues #45, #46, #49; phosphorus uptake by organisms that wash out). Here the train's own balances are
integrated in time from the initialized state until they rest, tightened by Newton's method and written into every
stream. The equation set is not trusted to match by construction: the state is kept only where every active equality of
the model closes on it, otherwise the model is put back as it was and the caller's own route runs.
"""
from __future__ import annotations
from typing import Any, Dict, List, Optional
from watertap_engine_mcp.core.roles import UnitRole as R
SECONDS_PER_DAY = 86400.0
SETTLED_PER_D, TIGHT_PER_D = (1e-06, 1e-12)
FLOOR_KG_M3 = 0.0001
EMPTY_KG_M3 = 1e-12
MAX_SRTS = 100
CLOSURE = 0.001
ACTIVE_BIOMASS = ('X_AUT', 'X_H', 'X_PAO')
ALKALINITY = 'S_ALK'
_TRAIN = {R.FEED, R.MIXER, R.PRE_ANOXIC, R.AEROBIC, R.POST_ANOXIC, R.INTERNAL_RECYCLE_SPLITTER, R.INTERNAL_RECYCLE_PRESSURE, R.MBR_SEPARATOR, R.SECONDARY_CLARIFIER, R.SLUDGE_SPLITTER, R.RAS_PRESSURE}
_REACTORS = (R.PRE_ANOXIC, R.AEROBIC, R.POST_ANOXIC)
OXYGEN_HOLD_PER_D = 10000.0
LEG_D = 20.0

class NotSettled(ValueError):
    """The train is outside this start's shape, or its balances do not rest."""

def _value(item: Any) -> float:
    from pyomo.environ import value
    return float(value(item))

def _scalar(component: Any) -> Any:
    return component[0] if component.is_indexed() else component

def _set(var: Any, number: float) -> None:
    if not var.fixed:
        var.set_value(float(number), skip_validation=True)

class _Train:
    """``srt_days`` None: the sludge splitter's fixed waste share holds. ``ras_ratio`` stated: the water split is
    calculated (issue #49); None: the separator's fixed water split holds and the return is what it leaves."""

    def __init__(self, model: Any, roles: Any, units: Dict[str, Any], *, srt_days: Optional[float], mlr_ratio: float, ras_ratio: Optional[float]) -> None:
        import numpy as np
        self.np, self.model, self.srt, self.mlr = (np, model, srt_days, float(mlr_ratio))
        self.ras = ras_ratio
        one = {role: roles.single_unit(role, units) for role in _TRAIN - set(_REACTORS)}
        self.units = one
        self.reactors = [units[stage.unit_id] for stage in roles.ordered_stages(_REACTORS, units)]
        known = {id(unit) for unit in (*one.values(), *self.reactors) if unit is not None}
        stray = [name for name, unit in units.items() if id(unit) not in known and (not hasattr(unit, 'properties'))]
        missing = [role.value for role in (R.FEED, R.MIXER, R.SLUDGE_SPLITTER, R.RAS_PRESSURE) if one[role] is None]
        aerobic = roles.units_for(R.AEROBIC, units)
        if not aerobic:
            missing.append(R.AEROBIC.value)
        if (one[R.MBR_SEPARATOR] is None) == (one[R.SECONDARY_CLARIFIER] is None):
            missing.append('one solids separator')
        if stray or missing:
            raise NotSettled(f'units outside the settled train {stray}, missing {missing}')
        if (one[R.INTERNAL_RECYCLE_SPLITTER] is None) != (one[R.INTERNAL_RECYCLE_PRESSURE] is None):
            raise NotSettled('an internal recycle needs both its splitter and its pressure changer')
        if one[R.INTERNAL_RECYCLE_SPLITTER] is None:
            self.mlr = 0.0
        self.aerobic = self._drawn_from(one[R.INTERNAL_RECYCLE_SPLITTER])
        outlet = self.state(aerobic[0], 'out')
        if not hasattr(outlet, 'alkalinity'):
            raise NotSettled('only the stock ASM2d state (a separate alkalinity) is settled here')
        self.components = [*outlet.conc_mass_comp, ALKALINITY]
        self.size = len(self.components)
        per_kmol = _value(outlet.get_material_flow_terms('Liq', ALKALINITY)) / (_value(outlet.flow_vol) * _value(outlet.alkalinity))
        block = aerobic[0].control_volume.reactions[0]
        self.reactions = list(block.rate_expression)
        table = block.params.rate_reaction_stoichiometry
        self.nu = np.array([[_value(table[r, 'Liq', c]) if (r, 'Liq', c) in table else 0.0 for c in self.components] for r in self.reactions])
        self.nu[:, -1] /= per_kmol
        self.feed_state = one[R.FEED].properties[0]
        self.feed_flow = _value(self.feed_state.flow_vol) * SECONDS_PER_DAY
        self.feed = np.array([_value(self.var(self.feed_state, c)) for c in self.components])
        self.volumes = [_value(_scalar(unit.volume)) for unit in self.reactors]
        membrane = one[R.MBR_SEPARATOR] is not None
        self.separator = one[R.MBR_SEPARATOR if membrane else R.SECONDARY_CLARIFIER]
        self.treated, self.thickened = ('permeate', 'retentate') if membrane else ('effluent', 'underflow')
        split = self.separator.split_fraction
        if split[0, self.treated, 'H2O'].fixed != (ras_ratio is None):
            raise NotSettled('the water split and the return ratio are both held, or neither is')
        self.water = _value(split[0, self.treated, 'H2O'])
        self.leaving = np.array([_value(split[0, self.treated, c]) for c in self.components])
        self.with_water = np.array([not split[0, self.treated, c].fixed for c in self.components])
        share = one[R.SLUDGE_SPLITTER].split_fraction[0, 'waste']
        if (srt_days is None) != share.fixed:
            raise NotSettled('the waste split and the sludge age are both held, or neither is')
        self.waste_share = _value(share)
        self.biomass = [self.components.index(c) for c in ACTIVE_BIOMASS]
        self.oxygen = self.components.index('S_O2')
        self.aeration = [(k, _value(_scalar(unit.KLa)) * 24.0, _value(_scalar(unit.S_O_eq))) for k, unit in enumerate(self.reactors) if hasattr(unit, 'eq_mass_transfer')]
        self.held = {k: self.oxygen_target(self.var(self.state(self.reactors[k], 'out'), 'S_O2')) for k, _, _ in self.aeration if not _scalar(self.reactors[k].KLa).fixed}
        self.rows = []
        for unit in self.reactors:
            block, out = (unit.control_volume.reactions[0], self.state(unit, 'out'))
            bodies = [block.rate_expression[r].body for r in self.reactions]
            rates = [block.reaction_rate[r] for r in self.reactions]
            slopes = []
            for body, rate in zip(bodies, rates):
                rate.set_value(0.0, skip_validation=True)
                at_zero = _value(body)
                rate.set_value(1.0, skip_validation=True)
                slopes.append(_value(body) - at_zero)
                rate.set_value(0.0, skip_validation=True)
            if not all(slopes):
                raise NotSettled(f'a rate row of {unit.local_name} does not define its rate')
            self.rows.append(([self.var(out, c) for c in self.components], bodies, np.array(slopes)))

    def _drawn_from(self, splitter: Any) -> int:
        if splitter is None:
            return len(self.reactors) - 1
        ahead = [k for k, unit in enumerate(self.reactors) if any((arc.ports[1].parent_block() is splitter for arc in unit.outlet.arcs(active=None)))]
        if len(ahead) != 1:
            raise NotSettled("the internal recycle is not drawn from one reactor's outlet")
        return ahead[0]

    @staticmethod
    def state(unit: Any, side: str) -> Any:
        return getattr(unit.control_volume, f'properties_{side}')[0]

    @staticmethod
    def var(state: Any, component: str) -> Any:
        return state.alkalinity if component == ALKALINITY else state.conc_mass_comp[component]

    def oxygen_target(self, oxygen: Any) -> float:
        """The oxygen that closes the reactor's own active target row."""
        from pyomo.core.expr.visitor import identify_variables
        from pyomo.environ import Constraint
        from pyomo.util.calc_var_value import calculate_variable_from_constraint
        rows = [row for row in self.model.component_data_objects(Constraint, active=True, descend_into=True) if 'process_constraint_do_target' in row.name and row.equality and any((v is oxygen for v in identify_variables(row.body)))]
        if len(rows) != 1:
            raise NotSettled(f'a free KLa needs one oxygen target; {len(rows)} hold {oxygen.name}')
        before = oxygen.value
        calculate_variable_from_constraint(oxygen, rows[0])
        target = _value(oxygen)
        oxygen.set_value(before, skip_validation=True)
        return target

    def start(self) -> Any:
        return self.np.array([[_value(v) for v in row[0]] for row in self.rows]).ravel()

    def rates_per_d(self, k: int, conc: Any) -> Any:
        variables, bodies, slopes = self.rows[k]
        for variable, number in zip(variables, conc):
            variable.set_value(max(float(number), EMPTY_KG_M3), skip_validation=True)
        return -self.np.array([_value(body) for body in bodies]) / slopes * SECONDS_PER_DAY

    def flows(self, conc: Any) -> Dict[str, float]:
        """m3/d, and the water split: feed = treated water + waste, with waste = per_thickened x (1 - split)."""
        feed, water = (self.feed_flow, self.water)
        if self.srt is None:
            kept = 1.0 - self.waste_share
            if self.ras is not None:
                water = 1.0 - self.ras / ((1.0 + self.ras) * kept)
            forward = feed / (1.0 - (1.0 - water) * kept)
            waste = self.waste_share * (1.0 - water) * forward
        else:
            inventory = sum((v * conc[k][self.biomass].sum() for k, v in enumerate(self.volumes)))
            settled = ((1.0 - self.leaving[self.biomass]) * conc[-1][self.biomass]).sum()
            if settled <= 0.0:
                raise NotSettled('no biomass reaches the separator')
            per_thickened = inventory / self.srt / settled
            if self.ras is not None:
                forward = feed * (1.0 + self.ras)
                water = (feed - per_thickened) / (forward - per_thickened)
            waste = per_thickened * (1.0 - water)
            forward = (feed - waste) / water if water > 0.0 else 0.0
        returned = forward - feed
        if returned <= 0.0 or not 0.0 < water < 1.0:
            raise NotSettled('the water split leaves no sludge return, or no treated water, at this waste')
        return {'waste': waste, 'forward': forward, 'ras': returned, 'mlr': self.mlr * feed, 'water': water, 'mixed': forward + self.mlr * feed, 'treated': forward * water, 'thickened': returned + waste}

    def streams(self, conc: Any, flow: Dict[str, float]) -> Dict[str, Any]:
        leaving = self.np.where(self.with_water, flow['water'], self.leaving)
        thickened = conc[-1] * (1.0 - leaving) / (1.0 - flow['water'])
        mixed = (self.feed_flow * self.feed + flow['ras'] * thickened + flow['mlr'] * conc[self.aerobic]) / flow['mixed']
        return {'mixed': mixed, 'thickened': thickened, 'treated': conc[-1] * leaving / flow['water']}

    def through(self, k: int, flow: Dict[str, float]) -> float:
        return flow['mixed'] if k <= self.aerobic else flow['forward']

    def derivative(self, _t: float, values: Any) -> Any:
        out = self.unaerated(values)
        conc = self.np.clip(values, 0.0, None).reshape(out.shape)
        for k, kla, saturation in self.aeration:
            if k in self.held:
                out[k, self.oxygen] = OXYGEN_HOLD_PER_D * (self.held[k] - conc[k, self.oxygen])
            else:
                out[k, self.oxygen] += kla * (saturation - conc[k, self.oxygen])
        return out.ravel()

    def unaerated(self, values: Any) -> Any:
        np = self.np
        conc = np.clip(values, 0.0, None).reshape(len(self.reactors), self.size)
        flow = self.flows(conc)
        upstream, out = (self.streams(conc, flow)['mixed'], np.empty_like(conc))
        for k, volume in enumerate(self.volumes):
            out[k] = self.through(k, flow) / volume * (upstream - conc[k]) + self.rates_per_d(k, conc[k]) @ self.nu
            upstream = conc[k]
        return out

    def unrest(self, values: Any, derivative: Any=None) -> float:
        rate = self.derivative(0.0, values) if derivative is None else derivative
        return float(self.np.max(self.np.abs(rate) / (self.np.abs(values) + FLOOR_KG_M3)))

    def jacobian(self, values: Any) -> Any:
        base = self.derivative(0.0, values)
        out = self.np.empty((values.size, values.size))
        for j in range(values.size):
            step, moved = (max(abs(values[j]) * 1e-06, 1e-11), values.copy())
            moved[j] += step
            out[:, j] = (self.derivative(0.0, moved) - base) / step
        return (base, out)

    def settle(self) -> Dict[str, Any]:
        from scipy.integrate import solve_ivp
        np, values, days, span = (self.np, self.start(), 0.0, float(self.srt or LEG_D))
        while self.unrest(values) > SETTLED_PER_D:
            if days >= MAX_SRTS * span:
                raise NotSettled(f'the train does not rest within {MAX_SRTS * span:.0f} days')
            leg = solve_ivp(self.derivative, (0.0, span), values, method='BDF', rtol=1e-06, atol=1e-09)
            if not leg.success:
                raise NotSettled(f'the integration stopped: {leg.message}')
            values, days = (np.clip(leg.y[:, -1], 0.0, None), days + span)
        for _ in range(12):
            base, jacobian = self.jacobian(values)
            unrest = self.unrest(values, base)
            if unrest <= TIGHT_PER_D:
                break
            step, share, better = (np.linalg.solve(jacobian, -base), 1.0, None)
            while share > 0.0001 and better is None:
                trial = np.clip(values + share * step, 0.0, None)
                better, share = (trial if self.unrest(trial) < unrest else None, share / 2.0)
            if better is None:
                break
            values = better
        slowest = float(np.linalg.eigvals(self.jacobian(values)[1]).real.max())
        if slowest >= 0.0:
            raise NotSettled(f'the resting state is not stable ({slowest:.3g} per day)')
        return {'values': values, 'days': days, 'unrest_per_d': self.unrest(values), 'slowest_mode_per_d': slowest}

    def load(self, values: Any) -> None:
        """Write the settled state into every stream, split, rate and transfer term of the flowsheet."""
        from pyomo.core.expr.visitor import identify_variables
        from pyomo.environ import Block, Constraint
        from pyomo.util.calc_var_value import calculate_variable_from_constraint
        unit, conc = (self.units, values.reshape(len(self.reactors), self.size))
        flow = self.flows(conc)
        stream = self.streams(conc, flow)
        aerobic, last = (conc[self.aerobic], conc[-1])

        def put(state: Any, volume_flow: float, numbers: Any) -> None:
            _set(state.flow_vol, volume_flow / SECONDS_PER_DAY)
            for component, number in zip(self.components, numbers):
                _set(self.var(state, component), number)
        mixer, sludge, separator = (unit[R.MIXER], unit[R.SLUDGE_SPLITTER], self.separator)
        put(mixer.mixed_state[0], flow['mixed'], stream['mixed'])
        put(mixer.ras_state[0], flow['ras'], stream['thickened'])
        upstream = stream['mixed']
        for k, reactor in enumerate(self.reactors):
            put(self.state(reactor, 'in'), self.through(k, flow), upstream)
            put(self.state(reactor, 'out'), self.through(k, flow), conc[k])
            upstream = conc[k]
        if self.mlr:
            splitter = unit[R.INTERNAL_RECYCLE_SPLITTER]
            put(mixer.internal_recycle_state[0], flow['mlr'], aerobic)
            put(splitter.mixed_state[0], flow['mixed'], aerobic)
            put(splitter.forward_state[0], flow['forward'], aerobic)
            put(splitter.internal_recycle_state[0], flow['mlr'], aerobic)
            for side in ('in', 'out'):
                put(self.state(unit[R.INTERNAL_RECYCLE_PRESSURE], side), flow['mlr'], aerobic)
            _set(splitter.split_fraction[0, 'internal_recycle'], flow['mlr'] / flow['mixed'])
            _set(splitter.split_fraction[0, 'forward'], flow['forward'] / flow['mixed'])
        treated = getattr(separator, f'{self.treated}_state')[0]
        put(separator.mixed_state[0], flow['forward'], last)
        put(treated, flow['treated'], stream['treated'])
        put(getattr(separator, f'{self.thickened}_state')[0], flow['thickened'], stream['thickened'])
        for key, fraction in separator.split_fraction.items():
            if key[1] == self.treated:
                _set(fraction, flow['water'])
        for key, fraction in separator.split_fraction.items():
            if key[1] == self.thickened:
                _set(fraction, 1.0 - _value(separator.split_fraction[0, self.treated, key[2]]))
        put(sludge.mixed_state[0], flow['thickened'], stream['thickened'])
        put(sludge.recycle_state[0], flow['ras'], stream['thickened'])
        put(sludge.waste_state[0], flow['waste'], stream['thickened'])
        _set(sludge.split_fraction[0, 'recycle'], flow['ras'] / flow['thickened'])
        _set(sludge.split_fraction[0, 'waste'], flow['waste'] / flow['thickened'])
        for side in ('in', 'out'):
            put(self.state(unit[R.RAS_PRESSURE], side), flow['ras'], stream['thickened'])
        for block in self.model.component_data_objects(Block, descend_into=True):
            if hasattr(block, 'pressure') and hasattr(block, 'flow_vol'):
                for pressure in block.pressure.values():
                    _set(pressure, _value(self.feed_state.pressure))
        for role in (R.RAS_PRESSURE, R.INTERNAL_RECYCLE_PRESSURE):
            for name, number in (('deltaP', 0.0), ('ratioP', 1.0), ('work_mechanical', 0.0), ('work_fluid', 0.0)):
                owned = getattr(unit[role], name, None) if unit[role] is not None else None
                for variable in owned.values() if owned is not None else ():
                    _set(variable, number)
        uptake = -self.unaerated(values)[:, self.oxygen]
        for k, _, saturation in self.aeration:
            if k in self.held:
                if not saturation > self.held[k]:
                    raise NotSettled(f'the oxygen target {self.held[k]:.3g} kg/m3 is not below saturation')
                _set(_scalar(self.reactors[k].KLa), uptake[k] / (saturation - self.held[k]) / 24.0)
        for name, port, source in (('treated', getattr(separator, self.treated), treated), ('waste', sludge.waste, sludge.waste_state[0])):
            for product in self._products(port):
                put(product, flow[name], [_value(self.var(source, c)) for c in self.components])
        for k, reactor in enumerate(self.reactors):
            volume, block = (reactor.control_volume, reactor.control_volume.reactions[0])
            for reaction, rate in zip(self.reactions, self.rates_per_d(k, conc[k])):
                _set(block.reaction_rate[reaction], rate / SECONDS_PER_DAY)
                _set(volume.rate_reaction_extent[0, reaction], rate / SECONDS_PER_DAY * self.volumes[k])
            for index, row in volume.rate_reaction_stoichiometry_constraint.items():
                calculate_variable_from_constraint(volume.rate_reaction_generation[index], row)
            for name, owned in (('eq_hydraulic_retention_time', 'hydraulic_retention_time'), ('eq_mass_transfer', 'mass_transfer_term'), ('eq_electricity_consumption', 'electricity_consumption')):
                for row in getattr(reactor, name).values() if hasattr(reactor, name) else ():
                    for variable in identify_variables(row.body, include_fixed=False):
                        if owned in variable.name or (owned == 'mass_transfer_term' and 'injection' in variable.name):
                            calculate_variable_from_constraint(variable, row)
        for row in self.model.component_data_objects(Constraint, active=True, descend_into=True):
            if 'process_constraint_asm2d_' in row.name and 'recycle_ratio' in row.name:
                for variable in identify_variables(row.body, include_fixed=False):
                    if 'process_var_asm2d_' in variable.name:
                        calculate_variable_from_constraint(variable, row)

    @staticmethod
    def _products(port: Any) -> List[Any]:
        return [arc.ports[1].parent_block().properties[0] for arc in port.arcs(active=None) if hasattr(arc.ports[1].parent_block(), 'properties')]

def _limits_exceeded(model: Any) -> List[Dict[str, Any]]:
    from pyomo.environ import Var
    out = []
    for var in model.component_data_objects(Var, descend_into=True):
        if var.fixed or var.value is None:
            continue
        for side, bound, over in (('below', var.lb, -1.0), ('above', var.ub, 1.0)):
            if bound is not None and over * (var.value - bound) > 1e-06 * max(1.0, abs(bound)):
                out.append({'variable': var.name, 'value': float(var.value), 'limit': float(bound), 'side': side})
    return out

def settle_and_load(model: Any, roles: Any, units: Dict[str, Any], *, srt_days: Optional[float], mlr_ratio: float, ras_ratio: Optional[float]=None) -> Dict[str, Any]:
    """Settle the train and leave the model on that state; ``applied`` False, with the reason and the model as it was,
    where the train has another shape, does not rest, or any equation of the model does not close on the state."""
    from pyomo.environ import Constraint, Var, value
    before = [(v, v.value) for v in model.component_data_objects(Var, descend_into=True)]
    try:
        train = _Train(model, roles, units, srt_days=srt_days, mlr_ratio=mlr_ratio, ras_ratio=ras_ratio)
        settled = train.settle()
        train.load(settled.pop('values'))
        worst, name = (0.0, None)
        for row in model.component_data_objects(Constraint, active=True, descend_into=True):
            if row.equality:
                residual = abs(value(row.body) - value(row.upper))
                if not residual <= worst:
                    worst, name = (residual, row.name)
        if not worst <= CLOSURE:
            raise NotSettled(f'{name} does not close on the settled state ({worst:.3g})')
    except Exception as exc:
        for var, number in before:
            var.set_value(number, skip_validation=True)
        return {'applied': False, 'reason': f'{type(exc).__name__}: {exc}'}
    return {'applied': True, **settled, 'largest_residual': worst, 'limits_exceeded': _limits_exceeded(model)}
