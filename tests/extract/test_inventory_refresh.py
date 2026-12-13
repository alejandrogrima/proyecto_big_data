"""En modo incremental, el inventario no se vuelve a descargar si tiene menos de
refresh_hours (una semana por defecto). En full, o si se pide con -e, se descarga siempre."""
from tests.extract.memory_store import MemoryStore

UNTIL = "2020-01-03T00:00:00Z"
UNTIL_NEXT = "2020-01-04T00:00:00Z"


def test_incremental_skips_fresh_inventory(runner, api):
    state, _ = api
    store = MemoryStore()
    runner(store, UNTIL)                                   # 1ª vez: descarga el inventario
    before = state.requests
    s = runner(store, UNTIL_NEXT)                          # 2ª vez, menos de 24 h después
    assert s["detail"]["stations|*"]["status"] == "up_to_date"
    assert s["detail"]["roads|*"]["status"] == "up_to_date"
    assert s["detail"]["roads|*"]["requests"] == 0
    # las lecturas siguen funcionando con las estaciones de la copia anterior
    assert s["endpoints"]["readings"]["records"] > 0
    assert state.requests - before < 50                   # sin las pasadas de carreteras


def test_full_mode_always_downloads_inventory(runner):
    store = MemoryStore()
    runner(store, UNTIL)
    s = runner(store, UNTIL_NEXT, mode="full")
    assert s["detail"]["roads|*"]["status"] == "ok"
    assert s["detail"]["roads|*"]["requests"] > 0


def test_explicit_endpoint_forces_download(runner):
    store = MemoryStore()
    runner(store, UNTIL)
    s = runner(store, UNTIL_NEXT, endpoints=["stations"])
    assert s["detail"]["stations|*"]["status"] == "ok"


def test_refresh_hours_zero_means_always(runner, cfg):
    cfg["inventory"]["refresh_hours"] = 0
    store = MemoryStore()
    runner(store, UNTIL)
    s = runner(store, UNTIL_NEXT)
    assert s["detail"]["stations|*"]["status"] == "ok"


def _age(store, days):
    """Envejece todo lo guardado en el store, como si hubieran pasado `days` días."""
    from datetime import timedelta
    for r in store.responses:
        if r["extracted_at"]:
            r["extracted_at"] -= timedelta(days=days)
    for st in store.run_endpoints.values():
        if st.get("saved_at"):
            st["saved_at"] -= timedelta(days=days)


def test_identical_refresh_counts_as_refresh(runner):
    """Si el inventario no ha cambiado, la descarga no añade filas a raw (son idénticas), pero
    cuenta igual como refresco: la siguiente ejecución de la semana no debe repetirla."""
    store = MemoryStore()
    runner(store, UNTIL)                                   # 1ª descarga
    _age(store, 8)                                         # pasa más de una semana
    s = runner(store, UNTIL_NEXT)                          # toca refrescar: mismas respuestas
    assert s["detail"]["stations|*"]["status"] == "ok"
    s = runner(store, UNTIL_NEXT)                          # justo después: ya no toca
    assert s["detail"]["stations|*"]["status"] == "up_to_date"
    assert s["detail"]["roads|*"]["status"] == "up_to_date"
