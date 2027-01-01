"""Process-local static inventory. No business modules imported."""

from coding_agent.plugin_runtime.official import assembly, installed

PACKAGES, DIAGNOSTICS = installed()
OPERATIONS = assembly().get("operations", {})

# Business services are deliberately separate from trusted execution providers.
INTERFACES = {"delegation@1": key for key, grant in OPERATIONS.items() if grant == "delegate" and key in PACKAGES}
