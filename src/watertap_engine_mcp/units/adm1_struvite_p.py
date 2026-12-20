"""mADM1-compatible struvite (Mg) soluble-phosphorus removal block."""
from __future__ import annotations
import math
from typing import Mapping
from pyomo.common.config import ConfigBlock, ConfigValue
from pyomo.environ import NonNegativeReals, Param, Reals, Var, log10, sqrt, units as pyunits, value
from idaes.core import UnitModelBlockData, declare_process_block_class, useDefault
from idaes.core.solvers import get_solver
from idaes.core.util.config import is_physical_parameter_block
from idaes.core.util.exceptions import ConfigurationError
import idaes.core.util.scaling as iscale
import idaes.logger as idaeslog
from puran_mcp_support.chemistry.madm1_speciation import ION_PAIRS, MadmLiquor, phosphate_third_log10_ka, solve_madm1_speciation
from puran_mcp_support.schema.madm1_biokinetics import kernel_parameter_values
from puran_mcp_support.schema.mineral_extension import MADM1_MINERAL_EXTENSION_KERNEL
from puran_mcp_support.schema.speciation import ACID_DISSOCIATION_CONSTANTS
MW_MG = 24.305
MW_N = 14.0067
MW_P = 30.973761
MW_C = 12.0107
MW_K = 39.0983
MW_H = 1.00794
MW_O = 15.9994
MW_STRUVITE = MW_MG + MW_N + 4.0 * MW_H + MW_P + 4.0 * MW_O + 6.0 * (2.0 * MW_H + MW_O)
VFA_COD_PER_KMOL = {'S_ac': 64.0, 'S_pro': 112.0, 'S_bu': 160.0, 'S_va': 208.0}
_VFA_ACID = {'S_ac': 'ac', 'S_pro': 'pro', 'S_bu': 'bu', 'S_va': 'va'}
STRUVITE_MG_PER_P = MW_MG / MW_P
STRUVITE_N_PER_P = MW_N / MW_P
STRUVITE_MASS_PER_P = MW_STRUVITE / MW_P
_STRUVITE = {p.phase_id: p for p in MADM1_MINERAL_EXTENSION_KERNEL.phases}['Struvite']
STRUVITE_LOG_KSP_25C = float(_STRUVITE.log_k_25c)
STRUVITE_DELTA_H_J_MOL = float(_STRUVITE.delta_h_j_mol)
STRUVITE_KSP_SOURCE = _STRUVITE.source
_KERNEL = kernel_parameter_values()
_ACIDS = ('w', 'nh4', 'co2', 'co3', 'h2po4', 'ac', 'pro', 'bu', 'va')
_T_REF = 298.15
_PAIR_KEYS = {'Mg', 'CO3', 'H', 'HPO4', 'H2PO4'}
MG_ION_PAIRS = tuple((p for p in ION_PAIRS if {k for k, _ in p.reactants} <= _PAIR_KEYS and any((k == 'Mg' for k, _ in p.reactants))))
_KEY_CHARGE = {'Mg': 2, 'CO3': -2, 'HPO4': -2, 'H2PO4': -1, 'H': 1}
_LIGAND_TOTAL = {'CO3': 'IC', 'HPO4': 'IP', 'H2PO4': 'IP'}
EXTENT_SCALE_KMOL_M3 = 0.001
_S_IP, _S_IN, _S_MG, _S_IC, _S_K = ('S_IP', 'S_IN', 'S_Mg', 'S_IC', 'S_K')
_BALANCED = (_S_IP, _S_IN, _S_MG)
_REQUIRED = (_S_IP, _S_IN, _S_MG, _S_IC, _S_K, *VFA_COD_PER_KMOL)

def struvite_log10_ksp(temperature_k: float) -> float:
    """log10 Ksp of MgNH4PO4·6H2O at T (van't Hoff on the shared phase constants)."""
    return STRUVITE_LOG_KSP_25C + STRUVITE_DELTA_H_J_MOL / (_KERNEL['R_gas'] * math.log(10.0)) * (1.0 / _T_REF - 1.0 / float(temperature_k))

def _log10_ka_kernel(acid: str, t):
    """log10 Ka(T) of a kernel acid, number or Pyomo expression (dimensionless T in K)."""
    return -_KERNEL[f'pKa_{acid}'] + _KERNEL[f'dH_Ka_{acid}'] / (_KERNEL['R_gas'] * math.log(10.0)) * (1.0 / _KERNEL['T_base'] - 1.0 / t)

def _pair_log_k(pair, t, log10_fn):
    if pair.analytic is not None:
        a1, a2, a3, a4, a5 = pair.analytic
        return a1 + a2 * t + a3 / t + a4 * log10_fn(t) + a5 / (t * t)
    from puran_mcp_support.chemistry.madm1_speciation import LN10, PHREEQC_R_J_MOL_K
    return pair.log_k_25 - pair.delta_h_kj_mol * 1000.0 / (LN10 * PHREEQC_R_J_MOL_K) * (1.0 / t - 1.0 / _T_REF)

def _outlet_totals(state: Mapping[str, float], dose: float, xi: float, anion_eq: float) -> dict:
    """Outlet molar totals (kmol/m^3) for a mass-basis inlet ``state`` (kg/m^3 and the kmol/m^3 lumps)."""
    out = {'IN': state[_S_IN] / MW_N - xi, 'IP': state[_S_IP] / MW_P - xi, 'Mg': (state[_S_MG] + dose) / MW_MG - xi, 'IC': state[_S_IC] / MW_C, 'K': state[_S_K] / MW_K, 'cations': state['cations'], 'anions': state['anions'] + anion_eq * dose / MW_MG}
    for j, cod in VFA_COD_PER_KMOL.items():
        out[_VFA_ACID[j]] = state[j] / cod
    return out

def struvite_saturation(totals: Mapping[str, float], temperature_k: float, water_kg_m3: float) -> dict:
    """Speciate one liquor (molar totals, ``_outlet_totals``) with the shared house Davies solve and return its pH,
    struvite saturation ratio Omega and the speciation."""
    liquor = MadmLiquor(strong_charge_M=totals['cations'] - totals['anions'] + totals['K'] + 2.0 * totals['Mg'], strong_ionic_M=totals['cations'] + totals['anions'] + totals['K'] + 4.0 * totals['Mg'], IN=max(totals['IN'], 0.0), IP=max(totals['IP'], 0.0), IC=max(totals['IC'], 0.0), ac=totals['ac'], pro=totals['pro'], bu=totals['bu'], va=totals['va'], Mg=max(totals['Mg'], 0.0))
    spec = solve_madm1_speciation(liquor, temperature_k=temperature_k, water_kg_m3=water_kg_m3, values=_KERNEL)
    s, lg, m = (spec['species_M'], spec['log_gamma'], spec['molar_to_molal'])
    a_mg = 10.0 ** lg[2] * s['Mg'] * m
    a_nh4 = 10.0 ** lg[1] * s['NH4'] * m
    a_po4 = 10.0 ** lg[2] * s['HPO4'] * m * 10.0 ** (phosphate_third_log10_ka(temperature_k) + spec['pH'])
    omega = a_mg * a_nh4 * a_po4 / 10.0 ** struvite_log10_ksp(temperature_k)
    return {'omega': omega, 'pH': spec['pH'], 'speciation': spec}

def _nonnegative_reagent(value):
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError('Struvite reagent inputs must be finite and nonnegative')
    return number

def struvite_equilibrium(state: Mapping[str, float], *, mg_dose: float, temperature_k: float, water_kg_m3: float=997.0, dose_anion_equivalents_per_mg: float=2.0) -> dict:
    """The unit's equilibrium solved in Python: extent xi (kmol/m^3) with Omega(xi) = 1 when the dosed liquor is
    supersaturated, else xi = 0. ``state``: inlet S_IN, S_IP, S_Mg, S_IC, S_K, the VFAs (kg/m^3) and the
    ``cations`` / ``anions`` lumps (kmol/m^3). Omega falls monotonically with xi (each total falls and the released
    acidity lowers pH), so bisection brackets the unique root."""
    mg_dose = _nonnegative_reagent(mg_dose)
    dose_anion_equivalents_per_mg = _nonnegative_reagent(dose_anion_equivalents_per_mg)

    def at(xi):
        return struvite_saturation(_outlet_totals(state, mg_dose, xi, dose_anion_equivalents_per_mg), temperature_k, water_kg_m3)
    zero = at(0.0)
    xi_max = min(state[_S_IN] / MW_N, state[_S_IP] / MW_P, (state[_S_MG] + mg_dose) / MW_MG)
    if zero['omega'] <= 1.0 or xi_max <= 0.0:
        return {'xi': 0.0, **zero}
    lo, hi = (0.0, xi_max * (1.0 - 1e-12))
    best = zero
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        trial = at(mid)
        if trial['omega'] > 1.0:
            lo = mid
        else:
            hi, best = (mid, trial)
        if hi - lo <= 1e-15 * xi_max:
            break
    return {'xi': hi, **best}

@declare_process_block_class('ADM1StruvitePRemoval')
class ADM1StruvitePRemovalData(UnitModelBlockData):
    """Struvite (MgNH4PO4·6H2O) solubility equilibrium for mADM1.

    Single inlet, single outlet. A fixed ``mg_dose`` (kg elemental Mg/m^3 of
    feed) enters ``S_Mg``; struvite then precipitates from the feed and dosed Mg,
    the ammonium ``S_IN`` and the soluble P ``S_IP`` until the outlet is
    saturated (or not at all from an undersaturated liquor). The outlet pH, ion
    activities and saturation come from the house Davies speciation with the Mg
    ion pairs, solved jointly with the extent. Flow, temperature, pressure,
    ``cations`` and every other component pass through; ``anions`` gains the
    dose's counter-ion (``dose_anion_equivalents_per_mg``, 2 for MgCl2).

    An equilibrium, not a crystallization rate. The struvite solid is reported on
    the unit (``phosphorus_removed``, ``nitrogen_removed``,
    ``magnesium_precipitated``, ``struvite_precipitated``, ``pH``,
    ``saturation_ratio``, ``saturation_index``), not carried in the outlet
    (modified-ADM1 has no struvite component); no harvest or solids split is
    modeled. Struvite Ksp: Ohlinger et al. 1998 with Bhuiyan et al. 2007's
    enthalpy; acid-base constants: ADM1 (Batstone et al. 2002) and mADM1-P
    (Flores-Alsina et al. 2016); Mg pairs: USGS phreeqc.dat; Davies activities.
    The 1:1:1 coupled N/P balance matches QSDsan's struvite models (University of
    Illinois/NCSA Open Source License).
    """
    CONFIG = UnitModelBlockData.CONFIG()
    CONFIG.declare('property_package', ConfigValue(default=useDefault, domain=is_physical_parameter_block, description='Modified-ADM1 liquid property package'))
    CONFIG.declare('property_package_args', ConfigBlock(implicit=True, description='Arguments passed to the property package state blocks'))
    CONFIG.declare('dose_anion_equivalents_per_mg', ConfigValue(default=2.0, domain=_nonnegative_reagent, description='Strong-anion equivalents the Mg reagent adds per mol Mg (2 for MgCl2, 0 for MgO / Mg(OH)2)'))
    CONFIG.declare('complementarity_epsilon', ConfigValue(default=1e-07, domain=float, description='Smoothing of the Fischer-Burmeister extent / saturation complementarity'))

    def build(self):
        super().build()
        prop = self.config.property_package
        missing = [j for j in _REQUIRED if j not in prop.solute_set]
        if missing:
            raise ConfigurationError(f'ADM1StruvitePRemoval requires a modified-ADM1 property package; missing {missing} in components {list(prop.solute_set)}')
        time = self.flowsheet().time
        t0 = time.first()
        in_args = dict(self.config.property_package_args)
        in_args['defined_state'] = True
        self.properties_in = prop.build_state_block(time, **in_args)
        out_args = dict(self.config.property_package_args)
        out_args['defined_state'] = False
        self.properties_out = prop.build_state_block(time, **out_args)
        if not hasattr(self.properties_in[t0], 'cations'):
            raise ConfigurationError("ADM1StruvitePRemoval needs the modified-ADM1 strong-ion 'cations' / 'anions' lumps for the outlet charge balance")
        self.add_port('inlet', self.properties_in, doc='Inlet stream')
        self.add_port('outlet', self.properties_out, doc='Liquid outlet at struvite equilibrium')
        kg_m3 = pyunits.kg / pyunits.m ** 3
        molar = pyunits.kmol / pyunits.m ** 3
        molal = pyunits.mol / pyunits.kg
        mw = pyunits.kg / pyunits.kmol
        self.mg_dose = Var(time, initialize=0.0, domain=NonNegativeReals, units=kg_m3, doc='External magnesium dose, kg ELEMENTAL Mg per m^3 of feed (reagent strength conversion is outside the unit)')
        self.dose_anion_equivalents_per_mg = Param(initialize=float(self.config.dose_anion_equivalents_per_mg), within=NonNegativeReals, validate=lambda _, x: math.isfinite(x), mutable=True, doc='Strong-anion equivalents per mol Mg dosed (2 MgCl2, 0 MgO / Mg(OH)2)')
        self.complementarity_epsilon = Param(initialize=float(self.config.complementarity_epsilon), mutable=True, doc='Fischer-Burmeister smoothing')
        self.phosphorus_removed = Var(time, initialize=0.0, domain=Reals, units=kg_m3, doc='Soluble inorganic P transferred to struvite, kg P/m^3 feed')
        self.nitrogen_removed = Var(time, initialize=0.0, domain=Reals, units=kg_m3, doc='Ammonium N transferred to struvite, kg N/m^3 feed')
        self.magnesium_precipitated = Var(time, initialize=0.0, domain=Reals, units=kg_m3, doc='Magnesium (feed and dose) transferred to struvite, kg Mg/m^3 feed')
        self.struvite_precipitated = Var(time, initialize=0.0, domain=Reals, units=kg_m3, doc='Struvite formed, kg MgNH4PO4·6H2O/m^3 feed (reported, not carried in the outlet)')
        self.pH = Var(time, initialize=7.5, bounds=(2.0, 14.0), units=pyunits.dimensionless, doc='Outlet pH, -log10(a_H+) on the molal basis')
        self.ionic_strength = Var(time, initialize=0.05, domain=NonNegativeReals, units=molal, doc='Outlet ionic strength, mol/kg water')
        self.sqrt_ionic_strength = Var(time, initialize=math.sqrt(0.05), domain=NonNegativeReals, units=pyunits.dimensionless)
        self.log_gamma = Var(time, (1, 2), initialize=lambda b, t, z: -0.08 * z * z, units=pyunits.dimensionless, doc='Davies log10 activity coefficient of a charge-z ion')
        self.mg_free = Var(time, initialize=0.0001, domain=Reals, units=molar, doc='Outlet free Mg+2 (what the ion pairs leave), kmol/m^3')
        self.pair_set = [p.name for p in MG_ION_PAIRS]
        self._pairs = {p.name: p for p in MG_ION_PAIRS}
        self.conc_pair = Var(time, self.pair_set, initialize=1e-05, domain=Reals, units=molar, doc='Outlet Mg ion-pair concentration, kmol/m^3')
        self.saturation_ratio = Var(time, initialize=1.0, domain=Reals, units=pyunits.dimensionless, doc='Outlet struvite saturation ratio Omega = a_Mg a_NH4 a_PO4 / Ksp')

        @self.Expression(time, doc='Reported log10(max(Omega, 0) + 1e-30), with -30 at zero activity')
        def saturation_index(blk, t):
            ratio = blk.saturation_ratio[t]
            return log10((ratio + abs(ratio)) / 2 + 1e-30)

        @self.Expression(time, doc='Struvite extent, kmol/m^3 feed')
        def struvite_extent(blk, t):
            return blk.phosphorus_removed[t] / (MW_P * mw)

        def temp(t):
            return self.properties_out[t].temperature / pyunits.K

        def tot(t, j, molar_mass):
            return self.properties_out[t].conc_mass_comp[j] / (molar_mass * mw)

        @self.Expression(time, doc='mol/kg water per kmol/m^3')
        def molar_to_molal(blk, t):
            return 1000 * pyunits.mol / pyunits.kmol / blk.properties_out[t].params.dens_mass

        @self.Expression(time)
        def debye_huckel_A(blk, t):
            tc = temp(t) - 273.15
            density = (999.83952 + 16.945176 * tc - 0.0079870401 * tc ** 2 - 4.6170461e-05 * tc ** 3 + 1.0556302e-07 * tc ** 4 - 2.8054253e-10 * tc ** 5) / (1 + 0.01687985 * tc) / 1000
            dielectric = 87.74 - 0.40008 * tc + 0.0009398 * tc ** 2 - 1.41e-06 * tc ** 3
            return 1824830.0 * sqrt(density) / (dielectric * temp(t)) ** 1.5

        def log_ka(t, acid):
            return _log10_ka_kernel(acid, temp(t))

        def ratio(t, exponent):
            return 10 ** exponent

        def pair_held(t, total):
            return sum((n * self.conc_pair[t, p.name] for p in MG_ION_PAIRS for key, n in p.reactants if _LIGAND_TOTAL.get(key) == total))

        @self.Expression(time)
        def conc_nh4(blk, t):
            r = ratio(t, blk.pH[t] + log_ka(t, 'nh4') + blk.log_gamma[t, 1])
            return tot(t, _S_IN, MW_N) / (1 + r)

        @self.Expression(time)
        def conc_co2(blk, t):
            r1 = ratio(t, blk.pH[t] + log_ka(t, 'co2') - blk.log_gamma[t, 1])
            r2 = ratio(t, blk.pH[t] + log_ka(t, 'co3') + blk.log_gamma[t, 1] - blk.log_gamma[t, 2])
            return (tot(t, _S_IC, MW_C) - pair_held(t, 'IC')) / (1 + r1 * (1 + r2))

        @self.Expression(time)
        def conc_hco3(blk, t):
            return blk.conc_co2[t] * ratio(t, blk.pH[t] + log_ka(t, 'co2') - blk.log_gamma[t, 1])

        @self.Expression(time)
        def conc_co3(blk, t):
            return blk.conc_hco3[t] * ratio(t, blk.pH[t] + log_ka(t, 'co3') + blk.log_gamma[t, 1] - blk.log_gamma[t, 2])

        @self.Expression(time)
        def conc_h2po4(blk, t):
            r = ratio(t, blk.pH[t] + log_ka(t, 'h2po4') + blk.log_gamma[t, 1] - blk.log_gamma[t, 2])
            return (tot(t, _S_IP, MW_P) - pair_held(t, 'IP')) / (1 + r)

        @self.Expression(time)
        def conc_hpo4(blk, t):
            return blk.conc_h2po4[t] * ratio(t, blk.pH[t] + log_ka(t, 'h2po4') + blk.log_gamma[t, 1] - blk.log_gamma[t, 2])

        @self.Expression(time)
        def conc_h(blk, t):
            return 10 ** (-blk.pH[t] - blk.log_gamma[t, 1]) * molal / blk.molar_to_molal[t]

        @self.Expression(time)
        def conc_oh(blk, t):
            return 10 ** (blk.pH[t] + log_ka(t, 'w') - blk.log_gamma[t, 1]) * molal / blk.molar_to_molal[t]

        def vfa_ions(blk, t):
            total = 0
            for j, cod in VFA_COD_PER_KMOL.items():
                total += tot(t, j, cod) / (1 + 10 ** (-blk.pH[t] + blk.log_gamma[t, 1] - log_ka(t, _VFA_ACID[j])))
            return total
        conc_of = {'CO3': lambda t: self.conc_co3[t], 'HPO4': lambda t: self.conc_hpo4[t], 'H2PO4': lambda t: self.conc_h2po4[t], 'Mg': lambda t: self.mg_free[t]}

        def gamma(t, z):
            return 1.0 if z == 0 else 10 ** self.log_gamma[t, abs(z)]

        def activity(t, key):
            if key == 'H':
                return 10 ** (-self.pH[t])
            return gamma(t, _KEY_CHARGE[key]) * conc_of[key](t) * self.molar_to_molal[t] / molal

        @self.Constraint(time, (1, 2), doc='Davies activity coefficients')
        def davies(blk, t, z):
            return blk.log_gamma[t, z] == -blk.debye_huckel_A[t] * z ** 2 * (blk.sqrt_ionic_strength[t] / (1 + blk.sqrt_ionic_strength[t]) - _KERNEL['davies_b'] * blk.ionic_strength[t] / molal)

        @self.Constraint(time)
        def ionic_strength_root(blk, t):
            return blk.sqrt_ionic_strength[t] ** 2 == blk.ionic_strength[t] / molal

        def pair_charge(t, power):
            return sum((abs(p.charge) ** power * self.conc_pair[t, p.name] for p in MG_ION_PAIRS))

        @self.Constraint(time, doc='Outlet ionic strength')
        def ionic_strength_balance(blk, t):
            out = blk.properties_out[t]
            return blk.ionic_strength[t] == 0.5 * blk.molar_to_molal[t] * (out.cations + out.anions + tot(t, _S_K, MW_K) + 4 * blk.mg_free[t] + pair_charge(t, 2) + blk.conc_nh4[t] + blk.conc_h[t] + blk.conc_oh[t] + blk.conc_hco3[t] + 4 * blk.conc_co3[t] + blk.conc_h2po4[t] + 4 * blk.conc_hpo4[t] + vfa_ions(blk, t))

        @self.Constraint(time, doc='Outlet electroneutrality (solves pH)')
        def charge_balance(blk, t):
            out = blk.properties_out[t]
            signed_pairs = sum((p.charge * blk.conc_pair[t, p.name] for p in MG_ION_PAIRS))
            return out.cations + tot(t, _S_K, MW_K) + 2 * blk.mg_free[t] + signed_pairs + blk.conc_nh4[t] + blk.conc_h[t] == out.anions + blk.conc_oh[t] + blk.conc_hco3[t] + 2 * blk.conc_co3[t] + blk.conc_h2po4[t] + 2 * blk.conc_hpo4[t] + vfa_ions(blk, t)

        @self.Constraint(time, self.pair_set, doc='Mg ion-pair activity equilibria')
        def pair_equilibrium(blk, t, name):
            p = blk._pairs[name]
            rhs = 10 ** _pair_log_k(p, temp(t), log10)
            for key, n in p.reactants:
                rhs = rhs * activity(t, key) ** n
            return gamma(t, p.charge) * blk.conc_pair[t, name] * blk.molar_to_molal[t] / molal == rhs

        @self.Constraint(time, doc='Outlet Mg balance: free Mg+2 plus its pairs')
        def magnesium_speciation(blk, t):
            return tot(t, _S_MG, MW_MG) == blk.mg_free[t] + sum((blk.conc_pair[t, n] for n in blk.pair_set))

        @self.Constraint(time, doc='Struvite saturation ratio at the outlet')
        def saturation_ratio_eq(blk, t):
            a_mg = gamma(t, 2) * blk.mg_free[t] * blk.molar_to_molal[t] / molal
            a_nh4 = gamma(t, 1) * blk.conc_nh4[t] * blk.molar_to_molal[t] / molal
            log_ka3 = ACID_DISSOCIATION_CONSTANTS['phosphoric_3'].log10_ka_law(temp(t), log10)
            a_po4 = gamma(t, 2) * blk.conc_hpo4[t] * blk.molar_to_molal[t] / molal * 10 ** (log_ka3 + blk.pH[t])
            log_ksp = STRUVITE_LOG_KSP_25C + STRUVITE_DELTA_H_J_MOL / (_KERNEL['R_gas'] * math.log(10.0)) * (1.0 / _T_REF - 1.0 / temp(t))
            return blk.saturation_ratio[t] == a_mg * a_nh4 * a_po4 * 10 ** (-log_ksp)

        @self.Constraint(time, doc='Extent / saturation complementarity (smoothed Fischer-Burmeister)')
        def equilibrium_complementarity(blk, t):
            a = blk.struvite_extent[t] / (EXTENT_SCALE_KMOL_M3 * molar)
            b = 1 - blk.saturation_ratio[t]
            return a + b - sqrt(a ** 2 + b ** 2 + blk.complementarity_epsilon ** 2) == 0

        @self.Constraint(time, doc='NH4-N to struvite, 1 mol N per mol P')
        def nitrogen_removed_eq(blk, t):
            return blk.nitrogen_removed[t] == STRUVITE_N_PER_P * blk.phosphorus_removed[t]

        @self.Constraint(time, doc='Mg to struvite, 1 mol Mg per mol P')
        def magnesium_precipitated_eq(blk, t):
            return blk.magnesium_precipitated[t] == STRUVITE_MG_PER_P * blk.phosphorus_removed[t]

        @self.Constraint(time, doc='Struvite hexahydrate mass, 1 mol per mol P')
        def struvite_precipitated_eq(blk, t):
            return blk.struvite_precipitated[t] == STRUVITE_MASS_PER_P * blk.phosphorus_removed[t]

        @self.Constraint(time, doc='Volumetric flow continuity')
        def flow_balance(blk, t):
            return blk.properties_out[t].flow_vol == blk.properties_in[t].flow_vol

        @self.Constraint(time, doc='Temperature continuity')
        def temperature_balance(blk, t):
            return blk.properties_out[t].temperature == blk.properties_in[t].temperature

        @self.Constraint(time, doc='Pressure continuity')
        def pressure_balance(blk, t):
            return blk.properties_out[t].pressure == blk.properties_in[t].pressure

        @self.Constraint(time, doc='Cation strong-ion continuity')
        def cations_balance(blk, t):
            return blk.properties_out[t].cations == blk.properties_in[t].cations

        @self.Constraint(time, doc="Anions gain the dose's counter-ion")
        def anions_balance(blk, t):
            return blk.properties_out[t].anions == blk.properties_in[t].anions + blk.dose_anion_equivalents_per_mg * blk.mg_dose[t] / (MW_MG * mw)

        @self.Constraint(time, doc='Soluble inorganic P consumed by struvite precipitation')
        def s_ip_balance(blk, t):
            return blk.properties_out[t].conc_mass_comp[_S_IP] == blk.properties_in[t].conc_mass_comp[_S_IP] - blk.phosphorus_removed[t]

        @self.Constraint(time, doc='Ammonium N consumed by struvite precipitation')
        def s_in_balance(blk, t):
            return blk.properties_out[t].conc_mass_comp[_S_IN] == blk.properties_in[t].conc_mass_comp[_S_IN] - blk.nitrogen_removed[t]

        @self.Constraint(time, doc='Magnesium: inlet + dose - precipitated')
        def s_mg_balance(blk, t):
            return blk.properties_out[t].conc_mass_comp[_S_MG] == blk.properties_in[t].conc_mass_comp[_S_MG] + blk.mg_dose[t] - blk.magnesium_precipitated[t]
        passthrough = [c for c in prop.solute_set if c not in _BALANCED]

        @self.Constraint(time, passthrough, doc='Conserved-component passthrough')
        def component_passthrough(blk, t, j):
            return blk.properties_out[t].conc_mass_comp[j] == blk.properties_in[t].conc_mass_comp[j]
        for t in time:
            iscale.constraint_scaling_transform(self.charge_balance[t], 100.0)
            iscale.constraint_scaling_transform(self.magnesium_speciation[t], 1000.0)
            for name in self.pair_set:
                iscale.constraint_scaling_transform(self.pair_equilibrium[t, name], 1000000.0)
            iscale.set_scaling_factor(self.mg_free[t], 10000.0)
            for name in self.pair_set:
                iscale.set_scaling_factor(self.conc_pair[t, name], 100000.0)

    def _inlet_numbers(self, t) -> dict:
        in_blk = self.properties_in[t]
        state = {j: float(value(in_blk.conc_mass_comp[j])) for j in _REQUIRED}
        state['cations'] = float(value(in_blk.cations))
        state['anions'] = float(value(in_blk.anions))
        return state

    def struvite_report(self, t=None) -> dict:
        """The outlet equilibrium at time ``t`` (default the first) as plain numbers."""
        t = self.flowsheet().time.first() if t is None else t
        ratio = float(value(self.saturation_ratio[t]))
        return {'model': 'struvite_solubility_equilibrium_davies_mg_pairs_v1', 'pH': float(value(self.pH[t])), 'saturation_ratio': ratio, 'saturation_index': float(value(self.saturation_index[t])), 'saturation_index_at_floor': ratio <= 0, 'ionic_strength_molal': float(value(self.ionic_strength[t])), 'struvite_kg_m3': float(value(self.struvite_precipitated[t])), 'phosphorus_removed_kg_m3': float(value(self.phosphorus_removed[t])), 'nitrogen_removed_kg_m3': float(value(self.nitrogen_removed[t])), 'magnesium_precipitated_kg_m3': float(value(self.magnesium_precipitated[t])), 'log_ksp_25c': STRUVITE_LOG_KSP_25C, 'ksp_source': STRUVITE_KSP_SOURCE}

    def initialize_build(self, state_args=None, outlvl=idaeslog.NOTSET, solver=None, optarg=None):
        """Seed the inlet, solve the equilibrium in Python (``struvite_equilibrium``), set every outlet and
        speciation variable from it, then polish with IPOPT with the inlet and the dose held."""
        init_log = idaeslog.getInitLogger(self.name, outlvl, tag='unit')
        solve_log = idaeslog.getSolveLogger(self.name, outlvl, tag='unit')
        flags = self.properties_in.initialize(outlvl=outlvl, optarg=optarg, solver=solver, state_args=state_args, hold_state=True)
        freed_dose = [t for t in self.flowsheet().time if not self.mg_dose[t].fixed]
        for t in freed_dose:
            self.mg_dose[t].fix()
        for t in self.flowsheet().time:
            in_blk = self.properties_in[t]
            out_blk = self.properties_out[t]
            dose = max(float(value(self.mg_dose[t]) or 0.0), 0.0)
            anion_eq = float(value(self.dose_anion_equivalents_per_mg))
            temperature = float(value(in_blk.temperature))
            water = float(value(in_blk.params.dens_mass))
            try:
                eq = struvite_equilibrium(self._inlet_numbers(t), mg_dose=dose, temperature_k=temperature, water_kg_m3=water, dose_anion_equivalents_per_mg=anion_eq)
            except (ValueError, ZeroDivisionError) as exc:
                init_log.warning(f'ADM1StruvitePRemoval Python equilibrium failed ({exc}); IPOPT starts cold')
                eq = None
            xi = eq['xi'] if eq else 0.0
            delta_p = xi * MW_P
            for var, per_p in ((self.phosphorus_removed, 1.0), (self.nitrogen_removed, STRUVITE_N_PER_P), (self.magnesium_precipitated, STRUVITE_MG_PER_P), (self.struvite_precipitated, STRUVITE_MASS_PER_P)):
                var[t].set_value(per_p * delta_p)
            for attr in ('flow_vol', 'temperature', 'pressure', 'cations', 'anions'):
                src = getattr(in_blk, attr, None)
                dst = getattr(out_blk, attr, None)
                if src is None or dst is None:
                    continue
                dst.set_value(value(src), skip_validation=True)
            out_blk.anions.set_value(value(in_blk.anions) + anion_eq * dose / MW_MG, skip_validation=True)
            liquid_delta = {_S_IP: -delta_p, _S_IN: -STRUVITE_N_PER_P * delta_p, _S_MG: dose - STRUVITE_MG_PER_P * delta_p}
            for j in in_blk.conc_mass_comp.keys():
                base = float(value(in_blk.conc_mass_comp[j]))
                if j in liquid_delta:
                    base = max(base + liquid_delta[j], 0.0)
                out_blk.conc_mass_comp[j].set_value(base, skip_validation=True)
            if eq:
                spec = eq['speciation']
                s = spec['species_M']
                self.pH[t].set_value(spec['pH'])
                self.ionic_strength[t].set_value(spec['ionic_strength_molal'])
                self.sqrt_ionic_strength[t].set_value(math.sqrt(spec['ionic_strength_molal']))
                for z in (1, 2):
                    self.log_gamma[t, z].set_value(spec['log_gamma'][z])
                self.mg_free[t].set_value(max(s['Mg'], 0.0))
                for name in self.pair_set:
                    self.conc_pair[t, name].set_value(max(s.get(name, 0.0), 0.0))
                self.saturation_ratio[t].set_value(min(eq['omega'], 1.0) if xi > 0 else eq['omega'])
        results = None
        try:
            opt = get_solver(solver, optarg)
        except Exception:
            opt = get_solver()
        try:
            with idaeslog.solver_log(solve_log, idaeslog.DEBUG) as slc:
                results = opt.solve(self, tee=slc.tee)
            init_log.info(f'ADM1StruvitePRemoval initialization {idaeslog.condition(results)}')
        except Exception as exc:
            init_log.info(f'ADM1StruvitePRemoval polish solve skipped: {exc}')
        finally:
            for t in freed_dose:
                self.mg_dose[t].unfix()
            self.properties_in.release_state(flags, outlvl=outlvl)
        return results
__all__ = ['ADM1StruvitePRemoval', 'MG_ION_PAIRS', 'MW_STRUVITE', 'STRUVITE_LOG_KSP_25C', 'STRUVITE_MASS_PER_P', 'STRUVITE_MG_PER_P', 'STRUVITE_N_PER_P', 'struvite_equilibrium', 'struvite_log10_ksp', 'struvite_saturation']
