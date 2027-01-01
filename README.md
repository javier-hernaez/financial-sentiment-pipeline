---
title: Sentiment ELT
emoji: 📊
colorFrom: blue
colorTo: slate
sdk: docker
app_port: 7860
---

# Sentiment ELT

[![CI](https://github.com/javier-hernaez/financial-sentiment-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/javier-hernaez/financial-sentiment-pipeline/actions/workflows/ci.yml)

Proyecto personal de ingeniería de datos. Un pipeline ELT descarga velas horarias de Binance y titulares de Google News y RSS, puntúa cada titular con FinBERT y deja en DuckDB una tabla por hora con el precio y el sentimiento de las noticias de esa hora.

Incluye una web desde la que cualquiera puede lanzar el pipeline, ver cómo avanza etapa por etapa y explorar las tablas que genera.

## Cómo funciona

```mermaid
flowchart LR
    B[Binance] --> E
    N[Google News, RSS] --> E
    E[Extract<br/>asyncio + httpx] --> BZ[(Bronze<br/>Parquet)]
    BZ --> T[Transform<br/>Polars + FinBERT]
    T --> S[(Silver<br/>DuckDB)]
    S --> G[(Gold<br/>vista DuckDB)]
    G --> A[FastAPI]
    A --> W[Next.js]
```

Los datos pasan por tres capas:

- Bronze guarda lo extraído tal cual, en Parquet particionado por fecha (`year=YYYY/month=MM/day=DD/`). No se modifica nunca, así que Silver se puede reconstruir sin volver a llamar a las APIs.
- Silver son dos tablas de DuckDB: velas y titulares puntuados. Polars limpia y normaliza a UTC; `ProsusAI/finbert` puntúa por lotes, ordenados por longitud para reducir el *padding*. Cada noticia se puntúa una sola vez aunque llegue por varios medios, y volver a ejecutar no duplica filas.
- Gold es una vista que agrega los titulares por hora, los une con las velas y calcula un índice de miedo y codicia a partir del sentimiento.

La extracción lanza todas las peticiones en paralelo y reintenta con *backoff* exponencial solo los errores transitorios (red, 429, 5xx). Si una fuente falla, las demás siguen.

## Comprobaciones de los datos

Al terminar cada ejecución se evalúan diez reglas en SQL sobre el almacén (`src/storage/checks.py`), y se pueden consultar en cualquier momento en `/api/data-checks` o en la página de calidad:

- Son errores los que solo puede provocar una carga defectuosa: velas imposibles, puntuaciones fuera de rango, horas que no están en UTC, titulares con fecha futura o una vista Gold con más o menos filas que velas.
- Son avisos los que señalan a una fuente o al programador: horas sin vela, velas atrasadas, titulares repetidos, puntuaciones del motor heurístico mezcladas con las de FinBERT o una fuente que lleva una semana sin traer nada.

No detienen la ejecución: describen los datos, y las reglas que no se cumplen quedan apuntadas en `pipeline_runs`. La de las fuentes calladas existe porque Reddit cerró sus RSS públicos en noviembre de 2026 y el extractor siguió registrando un 404 cada hora durante semanas sin que se notara. Ya no se consulta; sus titulares anteriores se conservan.

## ¿Los titulares van antes que el precio?

`/api/lead-lag` calcula la correlación entre el sentimiento de cada hora y el retorno de las horas de alrededor, desfase a desfase, junto a la banda en la que caería el 95 % de las veces si no hubiera relación. Une las series por la hora y no por el número de fila, para que una vela perdida no desplace el resto, y no da resultado con menos de 30 pares.

Con los datos de la demo a finales de diciembre de 2026, solo BTC se sale de esa banda, por muy poco (0,07) y hacia atrás: los titulares se parecen al precio de las horas anteriores y no dicen nada de las siguientes. En ETH y SOL no hay relación apreciable.

La tabla Gold completa se puede descargar en CSV o en Parquet (`/api/export-csv` y `/api/export-parquet`).

## Decisiones que condicionan el diseño

DuckDB admite un solo proceso escritor por archivo, y de ahí salen varias cosas:

- La API corre en un único proceso, con una conexión compartida y un cursor por petición.
- El límite de peticiones vive en memoria, porque no hay más procesos con los que compartirlo.
- La CLI no puede escribir mientras la API está en marcha.

Con FinBERT en CPU una ejecución tarda desde unos segundos hasta varios minutos, más de lo que aguantan un proxy o un navegador. Por eso la API responde `202` y ejecuta en segundo plano; el progreso se guarda en la tabla `pipeline_runs`, la web lo consulta cada dos segundos y sobrevive a recargar la página. Si el servidor se reinicia a mitad, la ejecución queda marcada como fallida.

Las consultas a DuckDB y la lectura de Parquet son bloqueantes, así que van al *thread pool* de FastAPI en lugar de al *event loop*.

## Seguridad de la demo

La web es pública y permite lanzar ejecuciones, así que hay que acotar lo que puede hacer un visitante anónimo:

- `API_SECRET_KEY` solo la conoce el servidor de Next.js (`app/api/admin/[...slug]/route.ts`); nunca llega al navegador.
- Ese proxy solo deja pasar una lista cerrada de rutas (`lib/adminRoutes.ts`): las lecturas y las acciones que ofrece la propia web.
- Solo puede haber una ejecución a la vez y, desde la web, 30 por hora entre todos los visitantes, porque cada una pide sus titulares a Google News y a dos docenas de medios. Las programadas no cuentan.
- Hay un límite de peticiones por cliente, que en IPv6 es por red, y topes para los textos que se clasifican a la vez, para lo que se envía y para lo que contesta cada fuente.
- Las páginas solo ejecutan los scripts que llevan el *nonce* de esa respuesta (`frontend/src/proxy.ts`). `/docs` usa una versión fija de Swagger UI y el navegador comprueba su huella antes de ejecutarla.
- Desde SQL no se llega a otros ficheros ni a la red: DuckDB se abre con el acceso externo cerrado. FinBERT se carga siempre en la misma revisión y solo en formato *safetensors*, que no puede llevar código.
- Dentro del contenedor la API escucha en `127.0.0.1` y solo confía en `X-Forwarded-For` si viene del proxy local.
- En producción la API no arranca con la clave por defecto; `start.sh` genera una aleatoria si no hay ninguna configurada.

Si Next.js se expone sin un proxy inverso delante, un cliente puede falsear `X-Forwarded-For` y saltarse el límite de peticiones. Detrás de uno, como en Hugging Face Spaces, no ocurre.

Con `docker-compose.yml`, además, la aplicación no tiene salida a Internet. Lo que descarga pasa por el contenedor `egress` (`src/egress.py`), un proxy que solo abre conexiones con las fuentes del pipeline, así que quien consiguiera ejecutar algo dentro no tendría a dónde mandarlo ni podría entrar en la red local. Los dos contenedores corren sin privilegios, con el disco en solo lectura salvo `data`, el código en manos de root y topes de memoria, CPU y procesos.

## Limitaciones

- Se puntúa el titular y, si el feed lo trae, el resumen; no el artículo completo.
- El índice de miedo y codicia es un cálculo propio sobre el sentimiento de los titulares, no el índice que publican otros sitios.
- No predice precios ni pretende hacerlo. El objetivo es el pipeline, no la señal.

## Ejecutarlo en local

Hace falta Python 3.12 y Node.

```bash
py -m venv venv
.\venv\Scripts\pip install -c requirements.lock -e ".[ml,dev]"
cd frontend
npm ci
```

```bash
copy .env.example .env
```

La API y el servidor de Next.js leen el mismo `.env`.

Para arrancar, doble clic en `start.bat` o `.\start.ps1` en Windows. Con Docker (28 o posterior), `docker compose up`; en Linux, `data` tiene que ser del usuario 1000. La web queda en `http://localhost:3000` y la API, con su Swagger, en `http://localhost:8080/docs`.

Con `PIPELINE_SCHEDULE_MINUTES` la propia API ejecuta el pipeline completo cada tantos minutos, activo tras activo y con las últimas `PIPELINE_SCHEDULE_HOURS` horas de velas (24 por defecto). Si una parada deja un hueco más largo, pide también lo que falta: hasta 1000 velas y una semana de noticias. El `docker-compose.yml` lo deja en 60, una vez por hora. Si al llegar la hora hay otra ejecución en marcha, esa vuelta se salta. Vale `0` por defecto, desactivado.

El pipeline también se puede lanzar desde la línea de comandos, con la API parada:

```powershell
.\run_pipeline.ps1 -Symbol BTCUSDT -Hours 24
.\venv\Scripts\python -m src.main --symbol BTCUSDT --hours 24 --mock-nlp
```

`--mock-nlp` sustituye FinBERT por un motor heurístico, útil para probar sin descargar el modelo.

## Tests

La CI ejecuta esto mismo en cada push, y busca secretos en el historial con gitleaks y fallos conocidos con Semgrep:

```bash
ruff check src tests benchmarks
ruff format --check src tests benchmarks
mypy
pytest -m "not network" --cov=src
pip-audit --requirement requirements.lock --no-deps --disable-pip
```

```bash
cd frontend
npm run lint
npm run typecheck
npm test
npm run build
npm audit --omit=dev
```

La imagen se publica con cada etiqueta `v*`, y los lunes se reconstruye la última para recoger los parches de seguridad del sistema. Antes de publicarla, la CI la revisa con Trivy y la arranca con el `docker-compose.yml` para comprobar que FinBERT carga y que solo se llega a las fuentes.

`requirements.lock` fija las versiones con las que pasan los tests, herramientas incluidas, y `requirements.docker.lock` las que instala la imagen, con la huella de cada fichero. Tras cambiar `pyproject.toml` o `requirements.txt` hay que regenerar los dos:

```bash
uv pip compile pyproject.toml --extra ml --extra dev --universal --python-version 3.12 --no-annotate --no-header -o requirements.lock
uv pip compile requirements.txt -c requirements.lock --python-version 3.12 --python-platform x86_64-manylinux_2_28 --torch-backend cpu --generate-hashes --no-annotate --no-header -o requirements.docker.lock
```

## Estructura

```
src/
  extractors/   Binance, Google News y RSS
  storage/      Lago Bronze, esquema, almacén DuckDB y comprobaciones
  nlp/          Limpieza de texto, FinBERT y motor heurístico
  pipeline/     Orquestador
  analytics/    Retornos, volatilidad, momento del sentimiento y desfases
  dashboard/    API: rutas, seguridad y ejecuciones en segundo plano
  egress.py     Salida a Internet del contenedor
  main.py       CLI
frontend/       Web en Next.js
tests/
```
