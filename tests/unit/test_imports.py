"""Each module must import on its own, whatever is loaded first."""

import subprocess
import sys

import pytest

MODULES = [
    "zoho_odoo_sync.settings",
    "zoho_odoo_sync.odoo",
    "zoho_odoo_sync.odoo.client",
    "zoho_odoo_sync.mapping",
    "zoho_odoo_sync.sync.partners",
    "zoho_odoo_sync.sync.products",
    "zoho_odoo_sync.zoho.oauth",
]


@pytest.mark.parametrize("module", MODULES)
def test_imports_standalone(module):
    subprocess.run([sys.executable, "-c", f"import {module}"], check=True)
