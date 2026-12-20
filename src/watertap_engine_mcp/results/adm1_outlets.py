"""External liquid products for the ADM1 EGSB recirculation preset."""
import math
from pyomo.environ import value
from watertap_engine_mcp.templates.adm1 import EGSBTemplateUnits

def _number(variable):
    number = float(value(variable))
    if not math.isfinite(number):
        raise ValueError('Non-finite ADM1 liquid product')
    return number

def external_products(template, units, payload, settled):
    """Keep internal reactor discharge separate from the liquid sent downstream.

    The ideal recirculation splitter preserves dissolved composition and
    temperature, so pH is inherited from the reactor.
    """
    ids = {'adm1_egsb': EGSBTemplateUnits}[template]()
    reactor = payload.pop('liquid_effluent')
    payload['reactor_liquid'] = reactor
    components = reactor['conc_mass_comp_kg_m3']
    if not components:
        raise ValueError('Missing reactor concentrations')

    def product(name):
        port = units[name].inlet
        return {'flow_m3_d': _number(port.flow_vol[0]) * 86400, 'temperature_K': _number(port.temperature[0]), 'pH': reactor['pH'], 'conc_mass_comp_kg_m3': {key: _number(port.conc_mass_comp[0, key]) for key in components}}
    liquid = product(ids.effluent)
    splitter = units.get(ids.recuperation)
    recycle = _number(splitter.recirculation.flow_vol[0]) * 86400 if splitter is not None else 0.0
    settled['recycle_flow_m3_d'] = recycle
    payload['liquid_effluent'] = liquid
