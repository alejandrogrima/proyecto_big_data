"""Tests de la carga staging → dw (Persona D).

Los de integración usan PostgreSQL con PostGIS: se saltan si no hay TEST_DATABASE_URL (en CI sí la hay).
Cada módulo de tests crea su propia base de datos temporal y la borra al terminar.
"""
import os
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from src.load import run as load

ROOT = Path(__file__).resolve().parents[1]
DB_URL = os.environ.get("TEST_DATABASE_URL")
requires_db = pytest.mark.skipif(not DB_URL, reason="TEST_DATABASE_URL no definida")

S1, S2 = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
ROAD = "aaaaaaaa-0000-0000-0000-000000000001"
E = [f"eeeeeeee-0000-0000-0000-00000000000{i}" for i in range(1, 6)]


# ------------------------------------------------------------------ unitarios (no necesitan base de datos)
def test_split_steps_separa_sentencias_y_quita_comentarios_finales():
    texto = "-- cabecera\n-- @step uno\nSELECT 1;\n\n-- comentario del siguiente\n-- @step dos\nSELECT 2;\n"
    assert load.split_steps(texto) == [("uno", "SELECT 1;"), ("dos", "SELECT 2;")]


def test_render_sustituye_parametros_sin_tocar_casts():
    out = load.render("SELECT :run_id, g::geography, :wm_from, :tipos::text[], :full",
                      {"run_id": "x'1", "wm_from": None, "tipos": ["a", "b"], "full": True})
    assert out == "SELECT 'x''1', g::geography, NULL, '{a,b}'::text[], true"


def test_render_no_confunde_prefijos():
    assert load.render(":wm_from :wm_to", {"wm_from": 1, "wm_to": 2}) == "1 2"


def test_config_por_defecto(tmp_path):
    assert load.load_config(tmp_path / "no_existe.json")["nearest_poi_top_n"] == 3


def test_los_sql_de_carga_tienen_pasos():
    for fichero in load.FILES:
        assert load.split_steps((load.SQL_DIR / fichero).read_text(encoding="utf-8")), fichero


# ------------------------------------------------------------------ integración
@pytest.fixture(scope="module")
def conn():
    admin = psycopg.connect(DB_URL, autocommit=True)
    nombre = f"test_dw_{uuid.uuid4().hex[:8]}"
    admin.execute(f'CREATE DATABASE "{nombre}"')
    c = psycopg.connect(make_conninfo(DB_URL, dbname=nombre))
    for carpeta in ("init", "ddl"):
        for f in sorted((ROOT / "sql" / carpeta).glob("*.sql")):
            c.execute(f.read_text(encoding="utf-8"))
    c.commit()
    yield c
    c.close()
    admin.execute(f'DROP DATABASE "{nombre}" WITH (FORCE)')
    admin.close()


def _nuevo_run(conn, mode="full") -> str:
    run_id = f"test_{uuid.uuid4().hex[:8]}"
    conn.execute("INSERT INTO meta.pipeline_runs (run_id, mode) VALUES (%s, %s)", (run_id, mode))
    conn.commit()
    return run_id


def _sembrar_staging(conn):
    """Un mini-staging con la forma que produce la Persona B."""
    r = "seed"
    conn.execute("INSERT INTO meta.pipeline_runs (run_id, mode) VALUES (%s, 'seed') ON CONFLICT DO NOTHING", (r,))
    # cada test parte de un dw vacío (menos las filas fijas) y de su propio staging
    conn.execute("""TRUNCATE dw.fact_event_nearest_poi, dw.fact_event_history, dw.fact_events, dw.fact_readings,
                             dw.dim_cascade, dw.dim_poi, dw.dim_station, dw.dim_zone RESTART IDENTITY""")
    conn.execute("DELETE FROM dw.dim_road WHERE road_key > 0")
    conn.execute("TRUNCATE meta.dw_watermarks")
    for tabla in ("stg_event_history", "stg_events", "stg_readings", "stg_pois", "stg_roads", "stg_stations",
                  "stg_poi_types"):
        conn.execute(f"TRUNCATE staging.{tabla}")
    conn.execute(f"""INSERT INTO staging.stg_stations (station_id, name, code, latitude, longitude, elevation_m, district, is_active, geom, run_id) VALUES
        ('{S1}', 'Oranjestad', 'WS-01', 12.52, -70.03, 5, 'Oranjestad', true, ST_SetSRID(ST_MakePoint(-70.03, 12.52), 4326), '{r}'),
        ('{S2}', 'San Nicolaas', 'WS-02', 12.43, -69.91, 8, NULL, true, ST_SetSRID(ST_MakePoint(-69.91, 12.43), 4326), '{r}')""")
    conn.execute(f"""INSERT INTO staging.stg_roads (road_id, name, road_type, start_lat, start_lon, end_lat, end_lon, lanes, speed_limit_kmh, length_m, geom, run_id)
        VALUES ('{ROAD}', 'Main St', 'primary', 12.52, -70.03, 12.52, -70.02, 2, 50, 1000,
                ST_SetSRID(ST_GeomFromText('LINESTRING(-70.03 12.52, -70.02 12.52)'), 4326), '{r}')""")
    conn.execute(f"""INSERT INTO staging.stg_poi_types (value, label, run_id) VALUES ('hospital', 'Hospital', '{r}'), ('shelter', 'Shelter', '{r}')""")
    conn.execute(f"""INSERT INTO staging.stg_pois (poi_id, name, type, latitude, longitude, geom, run_id) VALUES
        ('bbbbbbbb-0000-0000-0000-000000000001', 'Hospital A', 'hospital', 12.51, -70.02, ST_SetSRID(ST_MakePoint(-70.02, 12.51), 4326), '{r}'),
        ('bbbbbbbb-0000-0000-0000-000000000002', 'Refugio', 'shelter', 12.44, -69.92, ST_SetSRID(ST_MakePoint(-69.92, 12.44), 4326), '{r}'),
        ('bbbbbbbb-0000-0000-0000-000000000003', 'Hotel', 'hotel', 12.50, -70.00, ST_SetSRID(ST_MakePoint(-70.00, 12.50), 4326), '{r}')""")

    eventos = [  # (i, tipo, severidad, lat, lon, road_id, inicio_utc, fin_utc, activo, candidato_a_cascada)
        (0, "accident", "high", 12.52, -70.03, ROAD, "2026-11-10 14:00:13", "2026-11-10 15:00:00", False, True),
        (1, "medical_emergency", "critical", 12.52, -70.03, None, "2026-11-10 14:20:40", "2026-11-10 14:50:00", False, True),
        (2, "lane_closure", "low", 12.43, -69.91, "cccccccc-0000-0000-0000-000000000009", "2026-11-10 16:00:00", "2099-01-01 00:00:00", True, False),
        (3, "fire", "medium", 12.43, -69.91, None, "2026-11-11 13:00:00", "2026-11-11 16:00:00", False, False),
    ]
    for i, tipo, sev, lat, lon, road, ini, fin, activo, cand in eventos:
        conn.execute(
            """INSERT INTO staging.stg_events (event_id, type, severity, title, description, latitude, longitude, radius_m, geom,
                   road_id, started_at_utc, started_at_local, resolved_at_utc, resolved_at_local, is_active, duration_h,
                   kafka_published, is_cascade_candidate, road_unresolved, road_missing, version_no, observed_at, run_id)
               VALUES (%(id)s, %(tipo)s, %(sev)s, 'x', 'd', %(lat)s, %(lon)s, 100, ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326),
                   %(road)s, %(ini)s::timestamptz, %(ini)s::timestamptz AT TIME ZONE 'America/Aruba',
                   %(fin)s::timestamptz, %(fin)s::timestamptz AT TIME ZONE 'America/Aruba', %(activo)s,
                   CASE WHEN %(activo)s THEN NULL ELSE 1.0 END, true, %(cand)s, %(unres)s, %(miss)s, 1, now(), 'seed')""",
            {"id": E[i], "tipo": tipo, "sev": sev, "lat": lat, "lon": lon, "road": road, "ini": ini + "+00",
             "fin": fin + "+00", "activo": activo, "cand": cand,
             "unres": road is not None and road != ROAD, "miss": road is None})
    conn.execute(f"""INSERT INTO staging.stg_event_history (event_id, version_no, valid_from, valid_to, is_current, resolved_at_utc, resolved_at_local, is_active, duration_h, severity, run_id)
        SELECT event_id, 1, observed_at, NULL, true, resolved_at_utc, resolved_at_local, is_active, duration_h, severity, '{r}' FROM staging.stg_events""")
    # lecturas: 2 estaciones x 3 instantes
    for sid in (S1, S2):
        for k in range(3):
            conn.execute(
                """INSERT INTO staging.stg_readings (reading_id, station_id, ts_utc, ts_local, temperature_c, humidity_pct,
                       wind_speed_kmh, wind_direction_deg, pressure_hpa, precipitation_mm, visibility_km, uv_index,
                       run_id, source_response_id, loaded_at)
                   VALUES (gen_random_uuid(), %s, %s::timestamptz + (%s || ' minutes')::interval,
                           (%s::timestamptz + (%s || ' minutes')::interval) AT TIME ZONE 'America/Aruba',
                           28, 77, 24, 45, 1014, 0, 12, 3, 'seed', 1, '2026-12-01 10:00+00')""",
                (sid, "2026-11-10 14:00+00", k * 5, "2026-11-10 14:00+00", k * 5))
    conn.commit()


def _contar(conn):
    return {t: conn.execute(f"SELECT count(*) FROM dw.{t}").fetchone()[0]
            for t in ("dim_station", "dim_road", "dim_poi", "dim_cascade", "fact_events", "fact_event_history",
                      "fact_readings", "fact_event_nearest_poi")}


@requires_db
def test_carga_completa_puebla_el_dw(conn):
    _sembrar_staging(conn)
    res = load.run(conn, _nuevo_run(conn))
    assert res["status"] == "success", res
    n = _contar(conn)
    assert n["dim_station"] == 2 and n["dim_poi"] == 3 and n["dim_road"] == 3        # 1 real + filas 0 y -1
    assert n["fact_events"] == 4 and n["fact_event_history"] == 4 and n["fact_readings"] == 6


@requires_db
def test_dos_cargas_seguidas_dejan_el_mismo_resultado(conn):
    _sembrar_staging(conn)
    load.run(conn, _nuevo_run(conn))
    antes = _contar(conn)
    res = load.run(conn, _nuevo_run(conn))
    assert res["status"] == "success"
    assert _contar(conn) == antes


@requires_db
def test_carretera_nula_va_a_0_y_no_inventariada_a_menos_1(conn):
    _sembrar_staging(conn)
    load.run(conn, _nuevo_run(conn))
    filas = dict(conn.execute("SELECT event_id::text, road_key FROM dw.fact_events").fetchall())
    assert filas[E[0]] > 0 and filas[E[1]] == 0 and filas[E[2]] == -1 and filas[E[3]] == 0


@requires_db
def test_cascada_agrupa_los_eventos_encadenados(conn):
    _sembrar_staging(conn)
    load.run(conn, _nuevo_run(conn))
    assert conn.execute("SELECT n_events FROM dw.dim_cascade").fetchall() == [(2,)]
    pos = conn.execute("SELECT cascade_position FROM dw.fact_events WHERE cascade_key IS NOT NULL ORDER BY 1").fetchall()
    assert pos == [(1,), (2,)]


@requires_db
def test_zona_y_estacion_cercana(conn):
    _sembrar_staging(conn)
    load.run(conn, _nuevo_run(conn))
    zona = conn.execute(
        "SELECT z.district FROM dw.fact_events f JOIN dw.dim_zone z USING (zone_key) WHERE f.event_id = %s",
        (E[2],)).fetchone()[0]
    assert zona == "Unknown"          # la estación de San Nicolaas no tiene distrito en staging


@requires_db
def test_un_evento_que_cambia_crea_version_y_cierra_la_anterior(conn):
    _sembrar_staging(conn)
    load.run(conn, _nuevo_run(conn))
    # el evento activo se resuelve: staging cierra la versión 1 y añade la 2
    conn.execute("UPDATE staging.stg_event_history SET is_current = false, valid_to = now() WHERE event_id = %s", (E[2],))
    conn.execute("""INSERT INTO staging.stg_event_history (event_id, version_no, valid_from, is_current, resolved_at_utc,
                        resolved_at_local, is_active, duration_h, severity, run_id)
                    VALUES (%s, 2, now(), true, '2026-11-10 18:00+00', '2026-11-10 14:00', false, 2.0, 'low', 'seed')""", (E[2],))
    conn.execute("""UPDATE staging.stg_events SET is_active = false, duration_h = 2.0, version_no = 2,
                        resolved_at_utc = '2026-11-10 18:00+00', resolved_at_local = '2026-11-10 14:00' WHERE event_id = %s""", (E[2],))
    conn.commit()
    assert load.run(conn, _nuevo_run(conn))["status"] == "success"
    versiones = conn.execute("""SELECT h.version_no, h.is_current FROM dw.fact_event_history h
                                JOIN dw.fact_events f USING (event_key) WHERE f.event_id = %s ORDER BY 1""", (E[2],)).fetchall()
    assert versiones == [(1, False), (2, True)]
    assert conn.execute("SELECT is_active FROM dw.fact_events WHERE event_id = %s", (E[2],)).fetchone() == (False,)


@requires_db
def test_incremental_solo_carga_lo_nuevo(conn):
    _sembrar_staging(conn)
    load.run(conn, _nuevo_run(conn, "full"))
    conn.execute(
        """INSERT INTO staging.stg_readings (reading_id, station_id, ts_utc, ts_local, temperature_c, run_id, source_response_id, loaded_at)
           VALUES (gen_random_uuid(), %s, '2026-11-10 15:00+00', '2026-11-10 11:00', 29, 'seed', 1, '2026-12-02 10:00+00')""", (S1,))
    conn.commit()
    run_id = _nuevo_run(conn, "incremental")
    assert load.run(conn, run_id)["status"] == "success"
    afectadas = conn.execute("SELECT rows_affected FROM meta.dw_load_steps WHERE run_id = %s AND step = 'fact_readings'", (run_id,)).fetchone()[0]
    assert afectadas == 1
    assert _contar(conn)["fact_readings"] == 7


@requires_db
def test_lectura_de_estacion_desconocida_hace_fallar_la_carga(conn):
    _sembrar_staging(conn)
    conn.execute(
        """INSERT INTO staging.stg_readings (reading_id, station_id, ts_utc, ts_local, run_id, source_response_id, loaded_at)
           VALUES (gen_random_uuid(), gen_random_uuid(), '2026-11-10 15:00+00', '2026-11-10 11:00', 'seed', 1, now())""")
    conn.commit()
    res = load.run(conn, _nuevo_run(conn))
    assert res["status"] == "failed" and "fact_readings" in res["error"]
    assert _contar(conn)["fact_readings"] == 0        # nada a medias: la carga es atómica


@requires_db
def test_servicios_cercanos_solo_de_los_tipos_configurados(conn):
    _sembrar_staging(conn)
    load.run(conn, _nuevo_run(conn))
    tipos = {r[0] for r in conn.execute(
        "SELECT p.poi_type FROM dw.fact_event_nearest_poi n JOIN dw.dim_poi p USING (poi_key)")}
    assert tipos == {"hospital", "shelter"}
    ranking = conn.execute("SELECT min(poi_rank), max(poi_rank) FROM dw.fact_event_nearest_poi").fetchone()
    assert ranking == (1, 2)
