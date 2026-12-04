"""Catálogo de reglas = tabla de trazabilidad (problema Fase 1 -> regla -> función).

Cada regla del código lleva el decorador @rule: así la tabla `meta.rule_catalog`
y `docs/trazabilidad.md` salen del propio código y no pueden quedar desfasadas.
Las reglas que solo se documentan (no hay función que las ejecute) se declaran
con `document_rule`.
"""
from dataclasses import dataclass

QUARANTINE = "QUARANTINE"   # el registro no entra en staging: va a quarantine con el motivo
FLAG = "FLAG"               # entra en staging con una marca de calidad
CORRECT = "CORRECT"         # entra en staging con el valor corregido / normalizado
DERIVE = "DERIVE"           # se calcula un campo nuevo a partir de otros
DOCUMENT = "DOCUMENT"       # no se toca el dato; queda documentado como limitación
ACTIONS = (QUARANTINE, FLAG, CORRECT, DERIVE, DOCUMENT)


@dataclass(frozen=True)
class RuleInfo:
    rule_id: str
    entity: str
    action: str
    title: str
    problem: str      # problema de la Fase 1 / decisión del documento de propuestas
    function: str     # función del código que la implementa
    test: str         # prefijo de los tests que la cubren


RULES = {}


def _register(info):
    if info.rule_id in RULES:
        raise ValueError(f"Regla duplicada: {info.rule_id}")
    if info.action not in ACTIONS:
        raise ValueError(f"Acción desconocida: {info.action}")
    RULES[info.rule_id] = info


def test_prefix(rule_id):
    return "test_" + rule_id.lower().replace("-", "_")


def rule(rule_id, entity, action, title, problem):
    def deco(fn):
        _register(RuleInfo(rule_id, entity, action, title, problem,
                           f"{fn.__module__.replace('src.', '')}.{fn.__qualname__}",
                           test_prefix(rule_id)))
        fn.rule_id = rule_id
        return fn
    return deco


def document_rule(rule_id, entity, title, problem, where):
    _register(RuleInfo(rule_id, entity, DOCUMENT, title, problem, where, "—"))


def load_all_rules():
    """Importa los módulos que registran reglas (para exportar el catálogo)."""
    from . import events, inventory, lifecycle, readings, rules  # noqa: F401
    return RULES


def traceability_markdown():
    load_all_rules()
    order = ["inventory", "stations", "pois", "roads", "readings", "events"]
    lines = ["# Tabla de trazabilidad (generada)", "",
             "Generada con `python -m src.transform --export-traceability`: sale del decorador "
             "`@rule` del código, así que no puede desfasarse. Problema → regla → función → test.", "",
             "| Regla | Entidad | Acción | Problema (Fase 1 / decisión) | Función | Tests |",
             "|---|---|---|---|---|---|"]
    for r in sorted(RULES.values(), key=lambda r: (order.index(r.entity), r.rule_id)):
        t = "—" if r.test == "—" else f"`{r.test}*`"
        fn = r.function if r.action == DOCUMENT else f"`{r.function}`"
        lines.append(f"| {r.rule_id} | {r.entity} | {r.action} | {r.problem} | {fn} | {t} |")
    return "\n".join(lines) + "\n"
