# Pipeline de carga · Isla de Aruba

[![Tests](https://github.com/alejandrogrima/proyecto_big_data/actions/workflows/tests.yml/badge.svg)](https://github.com/alejandrogrima/proyecto_big_data/actions/workflows/tests.yml)

Proyecto de Big Data I · Fase 2 (Data Preparation).
Extrae los datos de la API del Gobierno de Aruba y de fuentes públicas externas, los limpia y los carga en un modelo en estrella en PostgreSQL para analizarlos con Power BI.

```
API + fuentes externas → raw → staging (+ quarantine) → dw (estrella) → Power BI
                         meta: ejecuciones · watermarks · calidad
```

## Requisitos

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (en Windows, con WSL2 activado)
- Git
- VPN de la universidad conectada (solo para extraer de la API)
- Conexión a internet (las fuentes externas se descargan de OpenStreetMap una vez por semana)
- Python 3.11 o superior: **solo si quieres ejecutar el pipeline fuera de Docker** (lo más cómodo mientras se programa)

## Instalación desde cero

```bash
# 1. Clonar el repositorio
git clone https://github.com/alejandrogrima/proyecto_big_data.git
cd proyecto_big_data

# 2. Crear el fichero de configuración y rellenar la contraseña
cp .env.example .env          # en Windows (PowerShell): copy .env.example .env

# 3. Arrancar la base de datos
docker compose up -d

# 4. Construir la imagen del pipeline (Python 3.12 + librerías + código)
docker compose build pipeline
```

Con esto ya se puede ejecutar todo con Docker. Para ejecutar el pipeline con tu propio Python (por ejemplo, mientras programas, sin reconstruir la imagen), además:

```bash
python -m venv .venv
.venv\Scripts\activate        # Windows  ·  en Mac/Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
```

En Windows usa `python -m pip` en lugar de `pip`: Seguridad de Windows puede bloquear el `pip.exe` del entorno virtual.

## Ejecución

**Con Docker** (la forma de referencia: misma versión de Python y de librerías para todos):

```bash
docker compose run --rm pipeline --mode seed          # primera carga desde los ficheros de la Fase 1 (en data/fase1/)
docker compose run --rm pipeline --mode full          # carga completa desde la API
docker compose run --rm pipeline --mode incremental   # solo lo nuevo desde la última carga
docker compose run --rm --entrypoint pytest pipeline  # tests dentro del contenedor
```

| Modo | Qué hace | VPN | Tiempo aproximado |
|---|---|---|---|
| `seed` | Carga el histórico desde los ficheros de la Fase 1, sin llamar a la API | No | ~3 min + ~5 min de carga del modelo |
| `full` | Carga completa desde la API, inventario incluido | Sí | ~30 min (las carreteras solas, ~25) |
| `incremental` | Solo lo nuevo; el inventario se refresca si tiene más de una semana | Sí | ~1 min |

`run --rm` crea un contenedor del pipeline, ejecuta `main.py` con el modo indicado y lo borra al terminar (los datos quedan en la base de datos). Cada vez que cambie el código hay que volver a construir la imagen con `docker compose build pipeline`; gracias a la caché de Docker tarda unos segundos. Los logs e informes aparecen en `logs/` y `reports/` de tu carpeta.

**Con tu Python** (con el entorno `.venv` activado):

```bash
python main.py --mode seed
python main.py --mode full
python main.py --mode incremental
pytest
```

Para el modo `seed`, copia en `data/fase1/` los ficheros descargados en la Fase 1 (`stations.json`, `pois.json`, `roads.json`, `poi_types.json`, `road_types.json`, `readings.csv`, `events.json`).

### Qué deja cada ejecución

Cada ejecución pasa por los cinco bloques (extracción, fuentes externas, transformación, carga y calidad) y termina con `success`, `partial` o `failed`. Además deja:

- `logs/`: la traza de la extracción y de la transformación;
- `reports/quality_<run_id>.md`: el informe de calidad, con los 38 controles, la cuarentena por motivo y la comparación con la Fase 1;
- en la base de datos: `meta.pipeline_runs` (la ejecución), `meta.quality_results` (los controles) y `meta.dw_load_steps` (el cuadre de la carga).

### Extracción por separado

La extracción también se puede lanzar sola (detalle en `docs/extraccion.md`):

```bash
python -m src.extract --seed data/fase1   # llena raw con los ficheros de la Fase 1
python -m src.extract                     # incremental desde el watermark (con VPN)
python -m src.extract --mode full         # completa desde 2020
python -m src.extract --dry-run           # planifica sin llamar a la API
python -m src.extract --audit             # comprueba huecos y solapes en raw
```

Ventanas, reintentos y endpoints se configuran en `config/extract.json` (sin credenciales).

### Transformación por separado

La transformación también se puede lanzar sola (detalle en `docs/transformacion.md`):

```bash
python -m src.transform                        # incremental: lo nuevo de raw desde su watermark
python -m src.transform --mode full            # reprocesa todo raw (idempotente)
python -m src.transform -e readings            # solo algunas entidades
python -m src.transform --diagnose             # comprueba la zona horaria y el ciclo diario
python -m src.transform --export-traceability  # regenera docs/trazabilidad.md desde el código
```

Rangos, caja de la isla, zona horaria y criterio del día duplicado se configuran en `config/transform.json`.

### Carga al modelo por separado

La carga de `staging` al modelo en estrella también se puede lanzar sola (detalle en `docs/modelo_datos.md`):

```bash
python -m src.load --mode incremental   # solo las lecturas nuevas; dimensiones y eventos por upsert
python -m src.load --mode full          # recarga todo el modelo (idempotente)
```

Con Docker: `docker compose run --rm --entrypoint python pipeline -m src.load --mode full`. Los tipos de servicio cercano y cuántos se guardan por evento están en `config/load.json`.

### Fuentes externas y calidad

Se ejecutan dentro de `main.py` (no tienen comando propio). OpenStreetMap solo se vuelve a descargar si la copia tiene más de 7 días; si no responde, se mantiene la copia anterior y la ejecución queda como `partial`. La configuración está en `config/external.json`, y los controles de calidad leen los rangos de `config/transform.json`. Detalle en `docs/fuentes_externas.md` y `docs/calidad.md`.

Conexión desde Power BI: *Obtener datos → Base de datos PostgreSQL*, servidor `localhost`, base de datos `aruba`, usuario y contraseña del `.env`. Hay que cargar el esquema `dw`: tablas `fact_*` y `dim_*`, y la vista `vw_readings_daily` con agregados diarios.

Para borrar la base de datos y probar una carga desde cero: `docker compose down -v` y `docker compose up -d`.

## Estructura

| Carpeta | Contenido | Responsable |
|---|---|---|
| `main.py`, `src/utils/`, `docker-compose.yml`, `Dockerfile`, `.dockerignore`, `sql/init/` | Orquestación, contenedores, conexión, configuración, logs | Alejandro |
| `src/extract/`, `config/extract.json`, `sql/ddl/01_meta_raw.sql` | API → raw, watermarks y log de ejecuciones | A |
| `src/transform/`, `config/transform.json`, `sql/ddl/02_staging.sql` | raw → staging + cuarentena, reglas de calidad, historial de eventos | B |
| `src/external/`, `config/external.json`, `sql/ddl/05_external.sql` | Fuentes externas (OpenStreetMap y calendario de festivos) → raw y vistas de staging | C |
| `src/quality/`, `sql/ddl/06_quality.sql` | Controles de calidad e informe de cada ejecución | C |
| `src/load/`, `sql/load/`, `config/load.json`, `sql/ddl/03_dw_dimensions.sql`, `sql/ddl/04_dw_facts.sql` | Modelo en estrella y carga staging → dw | D |
| `tests/` | 105 tests de los cinco bloques (unitarios y de integración con PostgreSQL) | Cada uno el suyo |
| `docs/` | Registro de decisiones (`decisiones.md`), documentación de cada bloque (`extraccion.md`, `transformacion.md`, `fuentes_externas.md`, `modelo_datos.md`, `calidad.md`) y tabla de trazabilidad | Todos |
| `notebooks/` | Exploración (no forma parte del pipeline) | Todos |

## Cómo trabajamos

1. Cada uno trabaja en **su rama** y **solo toca su carpeta**. Los ficheros compartidos (`main.py`, `src/utils/`, `docker-compose.yml`) se cambian a través de Alejandro.
2. Antes de empezar: `git pull` en `main` y traerlo a tu rama.
3. Commits pequeños y frecuentes, con mensajes que digan qué cambia.
4. Todo entra en `main` mediante **pull request**, revisado por otro compañero. GitHub ejecuta los tests automáticamente en cada pull request (`.github/workflows/tests.yml`): solo se fusiona si salen en verde.
5. Nunca se suben datos ni el `.env`.
6. El código del pipeline va en `.py`; los notebooks son solo para explorar.
7. Si añades una librería, añádela a `requirements.txt` en tu pull request.
