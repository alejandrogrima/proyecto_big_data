"""La extracción llamada desde main.py (manage_run=False) no crea ni cierra su propia
fila en meta.pipeline_runs: usa el run_id de main.py y solo rellena run_endpoints."""
from tests.extract.memory_store import MemoryStore


def test_orchestrated_run_uses_main_run_id(runner):
    store = MemoryStore()
    summary = runner(store, "2020-01-03T00:00:00Z", run_id="RUN_DE_MAIN", manage_run=False)

    assert store.runs == {}                     # no ha tocado meta.pipeline_runs
    assert summary["run_id"] == "RUN_DE_MAIN"
    assert summary["records"] > 0
    assert store.run_endpoints                  # sí deja el detalle por endpoint
    assert all(run_id == "RUN_DE_MAIN" for run_id, _, _ in store.run_endpoints)


def test_standalone_run_manages_its_own_row(runner):
    store = MemoryStore()
    summary = runner(store, "2020-01-03T00:00:00Z")
    assert store.runs[summary["run_id"]]["status"] == summary["status"]
