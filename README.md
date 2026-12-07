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
pip install -r requirements.txt
```

## Ejecución

**Con Docker** (la forma de referencia: misma versión de Python y de librerías para todos):

```bash
docker compose run --rm pipeline --mode seed          # primera carga desde los ficheros de la Fase 1 (en data/fase1/)
docker compose run --rm pipeline --mode full          # carga completa desde la API
docker compose run --rm pipeline --mode incremental   # solo lo nuevo desde la última carga
docker compose run --rm --entrypoint pytest pipeline  # tests dentro del contenedor
```

`run --rm` crea un contenedor del pipeline, ejecuta `main.py` con el modo indicado y lo borra al terminar (los datos quedan en la base de datos). Cada vez que cambie el código hay que volver a construir la imagen con `docker compose build pipeline`; gracias a la caché de Docker tarda unos segundos. Los logs e informes aparecen en `logs/` y `reports/` de tu carpeta.

**Con tu Python** (con el entorno `.venv` activado):

```bash
python main.py --mode seed
python main.py --mode full
python main.py --mode incremental
pytest
```

Para el modo `seed`, copia en `data/fase1/` los ficheros descargados en la Fase 1 (`stations.json`, `pois.json`, `roads.json`, `poi_types.json`, `road_types.json`, `readings.csv`, `events.json`).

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

Conexión desde Power BI: *Obtener datos → Base de datos PostgreSQL*, servidor `localhost`, base de datos `aruba`, usuario y contraseña del `.env`.

Para borrar la base de datos y probar una carga desde cero: `docker compose down -v` y `docker compose up -d`.

## Estructura

| Carpeta | Contenido | Responsable |
|---|---|---|
| `main.py`, `src/utils/`, `docker-compose.yml`, `Dockerfile`, `.dockerignore`, `sql/init/` | Orquestación, contenedores, conexión, configuración, logs | Alejandro |
| `src/extract/`, `config/extract.json`, `sql/ddl/01_meta_raw.sql` | API → raw, watermarks y log de ejecuciones | A |
| `src/transform/`, `config/transform.json`, `sql/ddl/02_staging.sql` | raw → staging + cuarentena, reglas de calidad, historial de eventos | B |
| `src/external/`, `src/quality/` | Fuentes externas y controles de calidad | C |
| `src/load/`, `sql/ddl/` | Modelo en estrella y carga | D |
| `tests/` | Tests de cada módulo | Cada uno el suyo |
| `docs/` | Registro de decisiones y tabla de trazabilidad | Todos |
| `notebooks/` | Exploración (no forma parte del pipeline) | Todos |

## Cómo trabajamos

1. Cada uno trabaja en **su rama** y **solo toca su carpeta**. Los ficheros compartidos (`main.py`, `src/utils/`, `docker-compose.yml`) se cambian a través de Alejandro.
2. Antes de empezar: `git pull` en `main` y traerlo a tu rama.
3. Commits pequeños y frecuentes, con mensajes que digan qué cambia.
4. Todo entra en `main` mediante **pull request**, revisado por otro compañero. GitHub ejecuta los tests automáticamente en cada pull request (`.github/workflows/tests.yml`): solo se fusiona si salen en verde.
5. Nunca se suben datos ni el `.env`.
6. El código del pipeline va en `.py`; los notebooks son solo para explorar.
7. Si añades una librería, añádela a `requirements.txt` en tu pull request.
