"""External liquid products for the ADM1 recycle presets."""
import math
from pyomo.environ import value
from watertap_engine_mcp.templates.adm1 import AnMBRTemplateUnits, AnaerobicContactTemplateUnits, EGSBTemplateUnits, retained_srt_report

def _number(variable):
    number = float(value(variable))
    if not math.isfinite(number):
        raise ValueError('Non-finite ADM1 liquid product')
    return number

def external_products(template, units, payload, settled):
    """Keep internal reactor discharge separate from the liquid sent downstream.

    These three ideal splitters preserve dissolved composition and temperature,
    so pH is inherited from the reactor. Solids age includes BOTH loss paths.
    """
    ids = {'adm1_anmbr': AnMBRTemplateUnits, 'adm1_contact': AnaerobicContactTemplateUnits, 'adm1_egsb': EGSBTemplateUnits}[template]()
    reactor = payload.pop('liquid_effluent')
    payload['reactor_liquid'] = reactor
    components = reactor['conc_mass_comp_kg_m3']
    if not components:
        raise ValueError('Missing reactor concentrations')

    def product(name):
        port = units[name].inlet
        return {'flow_m3_d': _number(port.flow_vol[0]) * 86400, 'temperature_K': _number(port.temperature[0]), 'pH': reactor['pH'], 'conc_mass_comp_kg_m3': {key: _number(port.conc_mass_comp[0, key]) for key in components}}
    liquid = product(ids.effluent)
    if template == 'adm1_egsb':
        splitter = units.get(ids.recuperation)
        recycle = _number(splitter.recirculation.flow_vol[0]) * 86400 if splitter is not None else 0.0
    else:
        waste = product(ids.waste)
        split_id = ids.bleed if template == 'adm1_anmbr' else ids.sludge
        recycle = _number(units[split_id].recycle.flow_vol[0]) * 86400
        age = retained_srt_report(volume_liquid_m3=settled['digester_volume_liquid_m3'], reactor_kg_m3=components, effluent_flow_m3_d=liquid['flow_m3_d'], effluent_kg_m3=liquid['conc_mass_comp_kg_m3'], waste_flow_m3_d=waste['flow_m3_d'], waste_kg_m3=waste['conc_mass_comp_kg_m3'])
        age['rule'] = 'The finite-SRT control uses wasting alone. Achieved solids age includes particulate losses in both the treated liquid and waste.'
        settled.update(retention=age, solids_retention_time_days=age['srt_d'], wasting_retention_time_days=age['srt_wasting_d'])
        payload['excess_sludge'] = waste
    settled['recycle_flow_m3_d'] = recycle
    payload['liquid_effluent'] = liquid
