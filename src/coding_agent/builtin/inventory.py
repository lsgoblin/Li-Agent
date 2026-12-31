"""Process-local static inventory. No business modules imported."""

from ..plugin_runtime.official import assembly, installed

PACKAGES, DIAGNOSTICS = installed()
OPERATIONS = assembly().get("operations", {})
