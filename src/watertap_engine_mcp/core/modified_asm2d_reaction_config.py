"""``reaction_config`` (`REACTION_CONFIG_TARGET`, a design target of the direct ModifiedASM2d MBR rating) names a variant
of the installed reaction package for a rating to run on; absent, or a field unstated, is the installed form:

* ``decay_switch``: WaterTAP's own CONFIG option of the reaction package. False: lysis and decay at constant rates,
  independent of the electron acceptor (R9, R15-R17, R19; ASM2d as published, Henze et al. 1999).
* ``pha_storage`` ``anaerobic_only``: R10 (PHA storage) times KP_O2/(KP_O2 + S_O2) x KP_NO3/(KP_NO3 + S_NO3), the
  installed row's own right-hand side multiplied, never retyped.

A stated variant names its ``source``. What a rating ran on is read back off the built model (`built_reaction_config`),
never copied from the request, and recorded on its result under `REACTION_CONFIG_TARGET`."""
from __future__ import annotations
import math
from typing import Any, Dict, Literal, Optional, Sequence
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator, model_validator
REACTION_CONFIG_RULING_ID = 'PUBLIC-RULE-f7a359de4625'
SESSION_ROUTE_RULING_ID = 'PUBLIC-RULE-539a5e932413'
REACTION_CONFIG_TARGET = 'reaction_config'
BUILT_REACTION_CONFIG_KEY = 'reaction_config_built'
INSTALLED = 'installed'
ANAEROBIC_ONLY = 'anaerobic_only'
PHA_STORAGE_REACTION = 'R10'
NH4_THEN_NO3 = 'nh4_then_no3'
NH4_ONLY = 'nh4_only'
NOX_N_SOURCE_RULING_ID = 'HOUSE-ASM-NOX-AS-N-SOURCE-DEFAULT-20261206'
NOX_N_SOURCE_RULE = f'{NOX_N_SOURCE_RULING_ID}: heterotroph and PAO growth take N from nitrate when ammonium is depleted, the default ModifiedASM2d form (growth_n_source nh4_then_no3; nh4_only, the package as shipped, a stated study variant)'
COD_NO3_N = 64.0 / 14.0
NOX_N_SOURCE_ROWS = {'R4': ('S_F', 'i_NSF', 'i_CSF', 'i_PSF', 'KH_NH4', 'KH_NO3'), 'R5': ('S_A', 0.0, 'i_CSA', 0.0, 'KH_NH4', 'KH_NO3'), 'R6': ('S_F', 'i_NSF', 'i_CSF', 'i_PSF', 'KH_NH4', 'KH_NO3'), 'R7': ('S_A', 0.0, 'i_CSA', 0.0, 'KH_NH4', 'KH_NO3'), 'R13': ('X_PHA', 0.0, 0.3, 0.0, 'KP_NH4', 'KP_NO3'), 'R14': ('X_PHA', 0.0, 0.3, 0.0, 'KP_NH4', 'KP_NO3')}
NOX_RATE = 'nox_n_source_rate'
NOX_GENERATION = 'nox_n_source_generation'
NOX_ASSIMILATION = 'nox_n_assimilation'
NOX_STOICHIOMETRY = 'nox_n_source_stoichiometry'
NOX_HALF_SATURATION = 'K_NO3_N_source'
NOX_EXTENT = 'nox_n_source_extent'
NOX_EXCLUDED = '_nox_n_source_excluded'
NOX_N_SOURCE_ROW_SUFFIX = '_nox_n_source'

class ReactionConfig(BaseModel):
    """The model-form variant a rating runs on; every field unstated is the house form."""
    model_config = ConfigDict(extra='forbid', frozen=True)
    decay_switch: Optional[bool] = None
    pha_storage: Literal['installed', 'anaerobic_only'] = INSTALLED
    growth_n_source: Literal['nh4_then_no3', 'nh4_only'] = NH4_THEN_NO3
    no3_n_source_half_saturation_mg_n_l: Optional[float] = None
    source: Optional[str] = None

    @field_validator('no3_n_source_half_saturation_mg_n_l', mode='before')
    @classmethod
    def _a_number_not_a_flag(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError(f'no3_n_source_half_saturation_mg_n_l must be a finite positive mg N/L, not {value!r}')
        return value

    @model_validator(mode='after')
    def _a_variant_names_its_source(self) -> 'ReactionConfig':
        if self.is_variant and (not (self.source or '').strip()):
            raise ValueError(f'{REACTION_CONFIG_TARGET} states a variant of the installed ModifiedASM2d form: name its source ({REACTION_CONFIG_RULING_ID})')
        k = self.no3_n_source_half_saturation_mg_n_l
        if k is not None:
            if self.growth_n_source != NH4_THEN_NO3:
                raise ValueError('no3_n_source_half_saturation_mg_n_l is stated on growth_n_source nh4_only, which has no nitrate branch')
            if not math.isfinite(k) or k <= 0.0:
                raise ValueError(f'no3_n_source_half_saturation_mg_n_l must be a finite positive mg N/L, not {k!r}')
        return self

    @property
    def is_variant(self) -> bool:
        return self.decay_switch is not None or self.pha_storage != INSTALLED or self.growth_n_source != NH4_THEN_NO3 or (self.no3_n_source_half_saturation_mg_n_l is not None)

def reaction_config_target(design_targets: Dict[str, Any]) -> ReactionConfig:
    """`REACTION_CONFIG_TARGET` typed: absent is the house form; an unknown field or value refuses by name."""
    return ReactionConfig.model_validate(design_targets.get(REACTION_CONFIG_TARGET) or {})

class ReactionConfigRefused(ValueError):
    """A session's `REACTION_CONFIG_TARGET` that cannot be typed or carried; refused by name, never dropped."""

def typed_reaction_config(value: Any) -> ReactionConfig:
    """A session's stated `REACTION_CONFIG_TARGET` typed (absent: the house form); an unknown field or value, or a
    variant without a source, refuses by name."""
    try:
        return ReactionConfig.model_validate(value or {})
    except ValidationError as exc:
        raise ReactionConfigRefused(f'reaction_config_refused: {exc} ({SESSION_ROUTE_RULING_ID} G3)') from exc

def session_reaction_config(value: Any) -> Optional[Dict[str, Any]]:
    """The stated variant as a session's ``runtime_metadata`` holds it; absent or the house form: None."""
    config = typed_reaction_config(value)
    if not config.is_variant:
        return None
    return config.model_dump(mode='json', exclude={*(('growth_n_source',) if config.growth_n_source == NH4_THEN_NO3 else ()), *(('no3_n_source_half_saturation_mg_n_l',) if config.no3_n_source_half_saturation_mg_n_l is None else ())})

def reaction_package_options(config: ReactionConfig) -> Dict[str, Any]:
    """The ModifiedASM2dReactionParameterBlock CONFIG options the variant states (none for the installed form)."""
    return {} if config.decay_switch is None else {'decay_switch': config.decay_switch}

def _reaction_blocks(reactors: Sequence[Any]):
    for unit in reactors:
        yield from unit.control_volume.reactions.values()

def apply_reaction_config(rxn: Any, reactors: Sequence[Any], config: ReactionConfig) -> Dict[str, Any]:
    """Apply the variant's rate-law changes to every reactor's built reaction blocks (before scaling), then return the
    record read back off the build. The R10 row must still read ``reaction_rate[R10] == rhs``; else refused by name."""
    if config.pha_storage == ANAEROBIC_ONLY:
        for block in _reaction_blocks(reactors):
            row, rate = (block.rate_expression[PHA_STORAGE_REACTION], block.reaction_rate[PHA_STORAGE_REACTION])
            lhs, rhs = row.expr.args
            if lhs is not rate:
                raise ValueError(f'{block.name}.rate_expression[{PHA_STORAGE_REACTION}] is not reaction_rate == rhs (already transformed?): the anaerobic-only switch has no row to multiply')
            c, p = (block.conc_mass_comp_ref, block.params)
            row.set_value(lhs == rhs * (p.KP_O2 / (p.KP_O2 + c['S_O2'])) * (p.KP_NO3 / (p.KP_NO3 + c['S_NO3'])))
    if config.growth_n_source == NH4_THEN_NO3:
        _apply_nox_n_source(rxn, reactors, config)
    return built_reaction_config(rxn, reactors, config)

def nox_n_source_delta(rxn: Any) -> Dict[str, Dict[str, Any]]:
    """`NOX_N_SOURCE_RULE`: per row of `NOX_N_SOURCE_ROWS`, the change Delta of its stoichiometry on the nitrate
    branch, {component: Pyomo expression of the package's parameters}; the branch row is the installed row + Delta."""
    nu = rxn.rate_reaction_stoichiometry
    delta = {}
    for r, (sub, i_n, i_c, i_p, _k_nh4, _k_no3) in NOX_N_SOURCE_ROWS.items():
        i_n, i_c, i_p = (getattr(rxn, x) if isinstance(x, str) else x for x in (i_n, i_c, i_p))
        n = -nu[r, 'Liq', 'S_NH4']
        x = COD_NO3_N * n / (1 + COD_NO3_N * i_n)
        assimilated = n - x * i_n
        delta[r] = {sub: -x, 'S_NH4': n, 'S_NO3': -assimilated, 'S_IC': x * i_c, 'S_PO4': x * i_p, NOX_ASSIMILATION: assimilated}
    return delta

def nox_n_source_demand(rxn: Any) -> Dict[str, float]:
    """Each growth row's installed net ammonium demand -nu_NH4 (kg N per kg of extent) at the package's parameters. A
    row at or below zero (growth on S_F whose N content exceeds the cells' need, net of yield) takes no nutrient N, so
    carries no nitrate branch and keeps the installed form; a non-finite demand refuses by name."""
    import pyomo.environ as pyo
    demand = {}
    for r in NOX_N_SOURCE_ROWS:
        n = pyo.value(-rxn.rate_reaction_stoichiometry[r, 'Liq', 'S_NH4'])
        if not math.isfinite(n):
            raise ValueError(f"{r}: the installed row's net ammonium demand is {n!r} ({NOX_N_SOURCE_RULE})")
        demand[r] = n
    return demand

def _monod_node(rhs: Any, conc: Any, k: Any):
    """The installed row's ammonium Monod S_NH4/(K + S_NH4): exactly one node, else refused by name."""
    from pyomo.core.expr.numeric_expr import DivisionExpression
    from pyomo.core.expr.visitor import StreamBasedExpressionVisitor
    found = []

    def enter(node):
        if isinstance(node, DivisionExpression):
            num, den = node.args
            if num is conc and getattr(den, 'args', None) is not None and (len(den.args) == 2) and (den.args[0] is k) and (den.args[1] is conc):
                found.append(node)
        return (None, None)
    StreamBasedExpressionVisitor(enterNode=enter).walk_expression(rhs)
    return found

def _apply_nox_n_source(rxn: Any, reactors: Sequence[Any], config: ReactionConfig) -> None:
    import pyomo.environ as pyo
    from pyomo.core.expr.visitor import replace_expressions
    stated_k = config.no3_n_source_half_saturation_mg_n_l
    if hasattr(rxn, NOX_STOICHIOMETRY):
        held = getattr(rxn, NOX_HALF_SATURATION, None)
        held_k = None if held is None else pyo.value(held) * 1000.0
        if (held_k is None) != (stated_k is None) or (held_k is not None and (not math.isclose(held_k, stated_k, rel_tol=1e-12))):
            raise ValueError(f'{rxn.name} carries the nitrate N-source branch at the half-saturation {(held_k if held_k is not None else 'of the package')} mg N/L, not the stated {(stated_k if stated_k is not None else 'package value')} ({NOX_N_SOURCE_RULE})')
    else:
        if stated_k is not None:
            rxn.add_component(NOX_HALF_SATURATION, pyo.Var(initialize=stated_k / 1000.0, units=pyo.units.kg / pyo.units.m ** 3, domain=pyo.PositiveReals, doc=f'nitrate half-saturation of the growth N-source branch ({NOX_N_SOURCE_RULE})'))
            getattr(rxn, NOX_HALF_SATURATION).fix()
        demand = nox_n_source_demand(rxn)
        built_rows = [r for r, n in demand.items() if n > 0.0]
        if not built_rows:
            raise ValueError(f'no growth row has a positive net ammonium demand {demand}: the nitrate N-source branch has nothing to supply ({NOX_N_SOURCE_RULE})')
        delta = {r: row for r, row in nox_n_source_delta(rxn).items() if r in built_rows}
        rxn.add_component(NOX_STOICHIOMETRY, pyo.Expression([(r, j) for r, row in delta.items() for j in row], rule=lambda b, r, j: delta[r][j]))
    stoich = getattr(rxn, NOX_STOICHIOMETRY)
    rows = [r for r in NOX_N_SOURCE_ROWS if any((rr == r for rr, _j in stoich))]
    components = sorted({j for _r, j in stoich if j != NOX_ASSIMILATION})
    for unit in reactors:
        cv = unit.control_volume
        if hasattr(cv, NOX_EXTENT):
            continue
        for t, block in cv.reactions.items():
            c, p = (block.conc_mass_comp_ref, block.params)
            branch = {}
            for r in rows:
                _sub, _n, _c, _p, k_nh4, k_no3 = NOX_N_SOURCE_ROWS[r]
                row = block.rate_expression[r]
                lhs, rhs = row.expr.args
                if lhs is not block.reaction_rate[r]:
                    raise ValueError(f'{block.name}.rate_expression[{r}] is not reaction_rate == rhs (already transformed?): the nitrate N-source branch has no row to extend')
                k = getattr(p, k_nh4)
                nodes = _monod_node(rhs, c['S_NH4'], k)
                if len(nodes) != 1:
                    raise ValueError(f'{block.name}.rate_expression[{r}] carries {len(nodes)} ammonium Monod terms S_NH4/({k_nh4} + S_NH4), not one: the nitrate N-source branch has no term to replace')
                k_n = getattr(rxn, NOX_HALF_SATURATION) if config.no3_n_source_half_saturation_mg_n_l is not None else getattr(p, k_no3)
                switch = k / (k + c['S_NH4']) * (c['S_NO3'] / (k_n + c['S_NO3']))
                branch[r] = replace_expressions(rhs, {id(nodes[0]): switch}, descend_into_named_expressions=False, remove_named_expressions=False)
            block.add_component(NOX_RATE, pyo.Expression(list(branch), rule=lambda b, r: branch[r]))
            rate = getattr(block, NOX_RATE)
            for r in branch:
                row = block.rate_expression[r]
                lhs, rhs = row.expr.args
                row.set_value(lhs == rhs + rate[r])
        rates = {t: getattr(block, NOX_RATE) for t, block in cv.reactions.items()}
        times = list(cv.reactions.keys())
        cv.add_component(NOX_EXTENT, pyo.Expression(times, rows, rule=lambda b, t, r: cv.volume[t] * rates[t][r], doc=f"extent of the growth rows' nitrate N-source branch ({NOX_N_SOURCE_RULE})"))
        setattr(cv, NOX_EXCLUDED, set())
        cv.add_component(NOX_GENERATION, pyo.Expression(times, components, rule=lambda b, t, j: _nox_generation(cv, stoich, rows, t, j)))
        cv.add_component(NOX_ASSIMILATION, pyo.Expression(times, rule=lambda b, t: _nox_generation(cv, stoich, rows, t, NOX_ASSIMILATION)))
        generation = getattr(cv, NOX_GENERATION)
        for t in cv.reactions.keys():
            for j in components:
                con = cv.rate_reaction_stoichiometry_constraint[t, 'Liq', j]
                lhs, rhs = con.expr.args
                con.set_value(lhs == rhs + generation[t, j])

def _nox_rows(cv: Any) -> list:
    """The rows the reactor's branch is built for, in build order."""
    extent = getattr(cv, NOX_EXTENT)
    return list(dict.fromkeys((r for _t, r in extent)))

def _nox_generation(cv: Any, stoich: Any, rows: Sequence[str], t: Any, j: str) -> Any:
    """Sum over the branch rows the reactor's generation reads at ``t`` (none excluded) of Delta[r, j] x extent[t, r]."""
    extent, excluded = (getattr(cv, NOX_EXTENT), getattr(cv, NOX_EXCLUDED))
    return sum((stoich[r, j] * extent[t, r] for r in rows if (r, j) in stoich and (t, r) not in excluded))

def set_nox_n_source_row_read(cv: Any, t: Any, reaction: str, read: bool) -> bool:
    """`NOX_N_SOURCE_RULE` at the PAO pin: the reactor's generation (and assimilation) at ``t`` stops (``read`` False)
    or starts again reading the branch of ``reaction``; False when the reactor carries no branch for it. The extent is
    never evaluated while it is not read, so a branch rate reading 0/0 at the pin (R13/R14) never reaches the solve."""
    extent = getattr(cv, NOX_EXTENT, None)
    if extent is None or (t, reaction) not in extent:
        return False
    excluded = getattr(cv, NOX_EXCLUDED)
    (excluded.discard if read else excluded.add)((t, reaction))
    stoich, rows = (cv.config.reaction_package.component(NOX_STOICHIOMETRY), _nox_rows(cv))
    generation = getattr(cv, NOX_GENERATION)
    for (tt, j), expression in generation.items():
        if tt == t:
            expression.set_value(_nox_generation(cv, stoich, rows, t, j))
    getattr(cv, NOX_ASSIMILATION)[t].set_value(_nox_generation(cv, stoich, rows, t, NOX_ASSIMILATION))
    return True

def nox_n_source_extent_kg_s(cv: Any, t: Any, reaction: str) -> Optional[float]:
    """The branch extent the reactor's generation reads (kg/s): None where no branch is built for the row, 0 where the
    generation does not read it (the pin), never evaluating it there."""
    import pyomo.environ as pyo
    extent = getattr(cv, NOX_EXTENT, None)
    if extent is None or (t, reaction) not in extent:
        return None
    return 0.0 if (t, reaction) in getattr(cv, NOX_EXCLUDED) else float(pyo.value(extent[t, reaction]))

def built_reaction_config(rxn: Any, reactors: Sequence[Any], config: ReactionConfig) -> Dict[str, Any]:
    """What the build carries: ``decay_switch`` off the reaction package's CONFIG, ``pha_storage`` off the variables
    every reactor's R10 row reads (S_O2 and S_NO3 both: anaerobic_only; neither: installed). A form the request did not
    produce, or one that differs between reactors, refuses by name."""
    import pyomo.environ as pyo
    from pyomo.core.expr.visitor import identify_variables
    forms = set()
    for block in _reaction_blocks(reactors):
        c = block.conc_mass_comp_ref
        read = {id(var) for var in identify_variables(block.rate_expression[PHA_STORAGE_REACTION].body)}
        switches = (id(c['S_O2']) in read, id(c['S_NO3']) in read)
        if switches == (True, True):
            forms.add(ANAEROBIC_ONLY)
        elif switches == (False, False):
            forms.add(INSTALLED)
        else:
            raise ValueError(f'{block.name}.rate_expression[{PHA_STORAGE_REACTION}] reads one electron acceptor of two: neither the installed nor the anaerobic-only PHA storage form')
    if len(forms) != 1:
        raise ValueError(f"the reactors' {PHA_STORAGE_REACTION} rows carry different PHA storage forms {sorted(forms)}")
    n_rows, n_half_saturation = _built_growth_n_source_rows(rxn, reactors)
    stated_k = getattr(rxn, NOX_HALF_SATURATION, None) if n_half_saturation == 'stated' else None
    built = {'decay_switch': bool(rxn.config.decay_switch), 'pha_storage': forms.pop(), 'growth_n_source': NH4_THEN_NO3 if n_rows else NH4_ONLY, 'no3_n_source_half_saturation_mg_n_l': None if stated_k is None else pyo.value(stated_k) * 1000.0}
    asked = {'decay_switch': built['decay_switch'] if config.decay_switch is None else config.decay_switch, 'pha_storage': config.pha_storage, 'growth_n_source': config.growth_n_source, 'no3_n_source_half_saturation_mg_n_l': config.no3_n_source_half_saturation_mg_n_l}
    k_built, k_asked = (built.pop('no3_n_source_half_saturation_mg_n_l'), asked.pop('no3_n_source_half_saturation_mg_n_l'))
    if built != asked or (k_built is None) != (k_asked is None) or (k_built is not None and (not math.isclose(k_built, k_asked, rel_tol=1e-12))):
        raise ValueError(f'the built ModifiedASM2d form {built} (nitrate N-source half-saturation {(k_built if k_built is not None else 'of the package')}) is not the stated {REACTION_CONFIG_TARGET} {asked} (half-saturation {(k_asked if k_asked is not None else 'of the package')})')
    built.pop('growth_n_source')
    record = {'ruling': REACTION_CONFIG_RULING_ID, 'stated': config.is_variant, **built, 'source': config.source}
    if config.growth_n_source != NH4_THEN_NO3 or config.no3_n_source_half_saturation_mg_n_l is not None:
        record.update(_growth_n_source_record(rxn, n_rows, n_half_saturation))
    return record

def growth_n_source_record(rxn: Any, reactors: Sequence[Any]) -> Dict[str, Any]:
    """`NOX_N_SOURCE_RULE`, read back off the build: the form every reactor carries, the rows with and without the
    branch (each with its net ammonium demand) and the nitrate half-saturation read. A mix refuses by name."""
    return _growth_n_source_record(rxn, *_built_growth_n_source_rows(rxn, reactors))

def _growth_n_source_record(rxn: Any, n_rows: tuple, n_half_saturation: Optional[str]) -> Dict[str, Any]:
    import pyomo.environ as pyo
    record: Dict[str, Any] = {'growth_n_source': NH4_THEN_NO3 if n_rows else NH4_ONLY, 'growth_n_source_ruling': NOX_N_SOURCE_RULING_ID}
    if n_rows:
        k = getattr(rxn, NOX_HALF_SATURATION) if n_half_saturation == 'stated' else None
        demand = nox_n_source_demand(rxn)
        record['growth_n_source_rule'] = NOX_N_SOURCE_RULE
        record['growth_n_source_rows'] = list(n_rows)
        record['growth_n_source_rows_without_demand'] = {r: n for r, n in demand.items() if r not in n_rows}
        record['no3_n_source_half_saturation_mg_n_l'] = {'stated': pyo.value(k) * 1000.0} if k is not None else {'package': {'KH_NO3': pyo.value(rxn.KH_NO3) * 1000.0, 'KP_NO3': pyo.value(rxn.KP_NO3) * 1000.0}}
    return record

def _nodes(expr: Any, numerator: Any, second: Any) -> list:
    """The first terms x of every division node ``numerator / (x + second)`` in ``expr``."""
    from pyomo.core.expr.numeric_expr import DivisionExpression
    from pyomo.core.expr.visitor import StreamBasedExpressionVisitor
    found = []

    def enter(node):
        if isinstance(node, DivisionExpression):
            num, den = node.args
            if num is numerator and len(getattr(den, 'args', ())) == 2 and (den.args[1] is second):
                found.append(den.args[0])
        return (None, None)
    StreamBasedExpressionVisitor(enterNode=enter).walk_expression(expr)
    return found

def _reads(expr: Any, target: Any) -> int:
    """How many times ``expr`` holds the node ``target`` (a named expression or a variable), by identity, at any
    depth (a named expression is not entered, so its own terms are never counted as the row's)."""
    from pyomo.core.expr.visitor import StreamBasedExpressionVisitor
    found = []

    def enter(node):
        if node is target:
            found.append(node)
            return ([], None)
        if getattr(node, 'is_named_expression_type', lambda: False)():
            return ([], None)
        return (None, None)
    StreamBasedExpressionVisitor(enterNode=enter).walk_expression(expr)
    return len(found)

def nox_n_source_branches(rxn: Any, block: Any, reactions: Sequence[str]) -> list:
    """`NOX_N_SOURCE_RULE` for a solver reading rates off the rows: per reaction of ``reactions`` carrying the branch on
    ``block``, (its position in ``reactions``, the reaction, the branch's rate expression on the block, {component: its
    Delta}); a row's whole rate (its row) is the ammonium process's plus the branch's. Empty on the nh4_only form."""
    import pyomo.environ as pyo
    rate, stoich = (getattr(block, NOX_RATE, None), getattr(rxn, NOX_STOICHIOMETRY, None))
    if rate is None or stoich is None:
        if (rate is None) != (stoich is None):
            raise ValueError(f'{block.name}: the nitrate N-source branch is built on the block or the package, not both')
        return []
    return [(i, str(r), rate[r], {j: float(pyo.value(stoich[rr, j])) for rr, j in stoich if rr == r and j != NOX_ASSIMILATION}) for i, r in enumerate(reactions) if r in rate]

def _built_growth_n_source_rows(rxn: Any, reactors: Sequence[Any]) -> tuple:
    """Read off the build: (the growth rows reading ``reaction_rate == rhs + nox_n_source_rate[r]``, the nitrate
    half-saturation they read, "stated" or "package"), the same in every reaction block. Each branch rate must carry the
    ammonium switch K/(K + S_NH4) and no ammonium Monod, and its nitrate switch S_NO3/(K + S_NO3) must read the stated
    K_NO3_N_source where the package holds one, else the organism's own; each reactor's branch extent must be exactly
    V x nox_n_source_rate, its generation of every component the branch moves (and its assimilation) exactly the sum of
    Delta x extent over the rows it reads, and each of those components' generation rows must add
    ``nox_n_source_generation`` once (none: nh4_only), each compared term by term with the form `_apply_nox_n_source`
    builds. A mix refuses by name."""
    from pyomo.core.expr.compare import compare_expressions
    stoich = getattr(rxn, NOX_STOICHIOMETRY, None)
    moved = frozenset((j for _r, j in stoich if j != NOX_ASSIMILATION)) if stoich is not None else frozenset()
    stated_k = getattr(rxn, NOX_HALF_SATURATION, None)
    forms = set()
    for unit in reactors:
        cv = unit.control_volume
        generation, extent = (getattr(cv, NOX_GENERATION, None), getattr(cv, NOX_EXTENT, None))
        assimilation = getattr(cv, NOX_ASSIMILATION, None)
        for t, block in cv.reactions.items():
            c, p = (block.conc_mass_comp_ref, block.params)
            rate = getattr(block, NOX_RATE, None)
            rows = tuple((r for r in NOX_N_SOURCE_ROWS if rate is not None and r in rate and any((arg is rate[r] for arg in getattr(block.rate_expression[r].expr.args[1], 'args', ())))))
            extended = frozenset((j for (tt, _ph, j), con in cv.rate_reaction_stoichiometry_constraint.items() if tt == t and generation is not None and ((t, j) in generation) and (_reads(con.expr, generation[t, j]) == 1)))
            half = set()
            if rows and (extent is None or generation is None or assimilation is None or (stoich is None)):
                half.add('no branch extent')
                rows_built = ()
            else:
                rows_built = tuple(_nox_rows(cv)) if extent is not None else ()
            if rows and rows_built:
                if rows_built != rows or not all((compare_expressions(generation[t, j].expr, _nox_generation(cv, stoich, rows, t, j)) for j in moved)) or (not compare_expressions(assimilation[t].expr, _nox_generation(cv, stoich, rows, t, NOX_ASSIMILATION))):
                    half.add("generation not the branch's")
            for r in rows if rows_built else ():
                _sub, _n, _c, _p, k_nh4, k_no3 = NOX_N_SOURCE_ROWS[r]
                if not compare_expressions(extent[t, r].expr, cv.volume[t] * rate[r]):
                    half.add('extent not V x rate')
                    continue
                k = getattr(p, k_nh4)
                if _monod_node(rate[r], c['S_NH4'], k) or not any((x is k for x in _nodes(rate[r], k, c['S_NH4']))):
                    half.add('no ammonium switch')
                    continue
                read = _nodes(rate[r], c['S_NO3'], c['S_NO3'])
                half.add('stated' if stated_k is not None and any((x is stated_k for x in read)) else 'package' if stated_k is None and any((x is getattr(p, k_no3) for x in read)) else 'no nitrate switch')
            forms.add((rows, extended, tuple(sorted(half))))
    (rows, extended, half), = forms if len(forms) == 1 else ((None, None, None),)
    if rows is None or extended != (moved if rows else frozenset()) or half not in ((('stated',) if stated_k is not None else ('package',)) if rows else (),):
        raise ValueError(f"the reactors' growth rows carry different growth N-source forms {sorted(forms, key=repr)} (the branch moves {sorted(moved)}) ({NOX_N_SOURCE_RULE})")
    return (rows, half[0] if half else None)
