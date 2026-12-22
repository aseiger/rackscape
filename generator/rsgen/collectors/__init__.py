"""Collector drivers: device config in, normalized evidence out.

Each driver implements collect(device, raw_dir) -> evidence dict and saves
its raw protocol dumps into raw_dir (paths recorded in ev['raw']).
"""
from . import snmp as _snmp
from . import web as _web
from . import api as _api


def get_driver(name):
    return {'snmp': _snmp.collect, 'web': _web.collect, 'api': _api.collect}[name]
