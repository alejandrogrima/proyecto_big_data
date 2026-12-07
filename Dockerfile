# Imagen del pipeline: Python + librerías + nuestro código.
# Se construye y se ejecuta con Docker Compose (ver README):
#   docker compose build pipeline
#   docker compose run --rm pipeline --mode incremental

# Imagen oficial de Python, versión reducida ("slim"): la misma versión para todos
FROM python:3.12-slim

# Sin ficheros .pyc y con la salida sin búfer, para ver los logs al momento
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Carpeta de trabajo dentro del contenedor (la raíz del repo)
WORKDIR /app

# 1) Primero las librerías. Docker guarda cada paso en caché: esta capa solo se
#    vuelve a construir si cambia requirements.txt, no cada vez que cambia el código.
COPY requirements.txt .
RUN pip install -r requirements.txt

# 2) Después el código, que es lo que cambia a menudo (reconstruir esto tarda segundos).
#    Lo que no debe entrar en la imagen (.env, data/, .venv...) está en .dockerignore.
COPY main.py pytest.ini ./
COPY src/ src/
COPY sql/ sql/
COPY config/ config/
COPY tests/ tests/

# Al arrancar se ejecuta main.py. Lo que se escribe detrás de
# "docker compose run --rm pipeline" sustituye a los argumentos por defecto.
ENTRYPOINT ["python", "main.py"]
CMD ["--mode", "incremental"]
