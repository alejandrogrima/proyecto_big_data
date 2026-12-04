import importlib
import os
import re

from src.transform.catalog import DOCUMENT, RULES, load_all_rules, traceability_markdown

HERE = os.path.dirname(__file__)


def test_catalog_has_unique_rules_with_real_functions():
    rules = load_all_rules()
    assert len(rules) >= 30
    for r in rules.values():
        if r.action == DOCUMENT:
            continue
        mod, _, qual = r.function.rpartition(".")
        obj = importlib.import_module("src." + mod)
        assert callable(getattr(obj, qual)), f"{r.rule_id}: {r.function} no existe"


def test_every_rule_has_a_test():
    """Regla -> función -> test: cada regla ejecutable tiene al menos un test con su prefijo."""
    load_all_rules()
    src = ""
    for f in os.listdir(HERE):
        if f.startswith("test_") and f.endswith(".py"):
            src += open(os.path.join(HERE, f), encoding="utf-8").read()
    tests = set(re.findall(r"def (test_\w+)", src))
    missing = [r.rule_id for r in RULES.values() if r.action != DOCUMENT
               and not any(t.startswith(r.test) for t in tests)]
    assert not missing, f"reglas sin test: {missing}"


def test_traceability_document_lists_every_rule():
    md = traceability_markdown()
    assert all(rid in md for rid in RULES)
    root = os.path.abspath(os.path.join(HERE, "..", ".."))
    path = os.path.join(root, "docs", "trazabilidad.md")
    if os.path.exists(path):
        assert open(path, encoding="utf-8").read() == md, \
            "docs/trazabilidad.md está desfasado: python -m src.transform --export-traceability"
