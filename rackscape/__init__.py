"""rackscape — draw switch/panel faceplates from JSON specs. Pure stdlib."""
from .render import SpecError, render, to_png, GEO, measure, band_span, validate  # noqa: F401

__version__ = '0.1.0'
__all__ = ['render', 'to_png', 'validate', 'SpecError', 'GEO', 'measure', 'band_span']
