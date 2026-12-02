"""Test de humo: comprueba que todos los módulos se importan y tienen su función run().

Cada uno añade sus propios tests en un fichero aparte (test_windows.py, test_transform.py, ...).
"""
import importlib

import pytest

MODULES = ["src.extract.run", "src.external.run", "src.transform.run",
           "src.load.run", "src.quality.run"]


@pytest.mark.parametrize("name", MODULES)
def test_module_has_run(name):
    module = importlib.import_module(name)
    assert callable(module.run)
