"""Alternative equilibrium inputs for ADM1StruvitePRemoval, on one m³ of feed."""
import math
from typing import Mapping
from scipy.optimize import brentq
from . import adm1_struvite_p as mineral

def conditioning_demands(state: Mapping[str, float], *, target_p_kg_m3: float, mg_dose: float, temperature_k: float, ammonia_n_loss_kg_m3: float, max_co2_kg_m3: float, max_naoh_kg_m3: float, water_kg_m3: float=997.0, dose_anion_equivalents_per_mg: float=2.0) -> dict:
    """Check two alternative doses at fixed dissolved N loss and Mg addition.

    Feed basis matches struvite_equilibrium. CO2 leaves as a neutral gas,
    NaOH contributes sodium to the cation pool. Fixed liquid volume. Each
    root is conditional on the supplied interval and checked in the forward
    model. No gas transfer, competing minerals or kinetic guarantee.
    """

    def valid(x):
        return type(x) in (int, float) and math.isfinite(x) and (x >= 0)
    for key in ('S_IC', 'S_IN', 'S_IP', 'S_Mg', 'S_K', 'anions', 'cations', *mineral.VFA_COD_PER_KMOL):
        if not valid(state.get(key)):
            raise ValueError(f'Missing or invalid feed {key}')
    if not all((valid(x) for x in (target_p_kg_m3, mg_dose, temperature_k, water_kg_m3, ammonia_n_loss_kg_m3, max_co2_kg_m3, max_naoh_kg_m3, dose_anion_equivalents_per_mg))):
        raise ValueError('Finite nonnegative conditioning inputs required')
    if min(target_p_kg_m3, temperature_k, water_kg_m3) <= 0:
        raise ValueError('Positive endpoint, absolute temperature and water inventory required')
    if ammonia_n_loss_kg_m3 > state['S_IN'] or max_co2_kg_m3 > state['S_IC'] * 44.0095 / mineral.MW_C:
        raise ValueError('Gas loss exceeds available inventory')
    feed = dict(state)
    feed['S_IN'] -= ammonia_n_loss_kg_m3

    def forward(s):
        r = mineral.struvite_equilibrium(s, mg_dose=mg_dose, temperature_k=temperature_k, water_kg_m3=water_kg_m3, dose_anion_equivalents_per_mg=dose_anion_equivalents_per_mg)
        return {'p_kg_m3': s['S_IP'] - r['xi'] * mineral.MW_P, 'pH': r['pH']}
    initial = forward(feed)
    need = (feed['S_IP'] - target_p_kg_m3) / mineral.MW_P

    def solve(route, bound):
        if initial['p_kg_m3'] <= target_p_kg_m3:
            return {'status': 'already_met', 'kg_m3': 0.0, **initial}
        if need >= feed['S_IN'] / mineral.MW_N or need >= (feed['S_Mg'] + mg_dose) / mineral.MW_MG:
            return {'status': 'inventory_limited', 'kg_m3': None}

        def adjusted(amount):
            result = feed.copy()
            if route == 'co2':
                result['S_IC'] = max(0.0, feed['S_IC'] - amount * mineral.MW_C / 44.0095)
            else:
                result['cations'] += amount / 40.0
            return result

        def residual(amount):
            totals = mineral._outlet_totals(adjusted(amount), mg_dose, need, dose_anion_equivalents_per_mg)
            return mineral.struvite_saturation(totals, temperature_k, water_kg_m3)['omega'] - 1
        if bound == 0 or residual(bound) < 0:
            return {'status': 'unbracketed', 'kg_m3': None}
        value = brentq(residual, 0.0, bound)
        solved = forward(adjusted(value))
        if not math.isclose(solved['p_kg_m3'], target_p_kg_m3, abs_tol=1e-09):
            raise ValueError('Dose failed forward equilibrium check')
        return {'status': 'solved', 'kg_m3': value, **solved}
    return {'baseline': initial, 'ammonia_n_loss_kg_m3': ammonia_n_loss_kg_m3, 'remove_co2': solve('co2', max_co2_kg_m3), 'add_pure_naoh': solve('naoh', max_naoh_kg_m3)}
