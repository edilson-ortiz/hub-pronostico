# Ventusky Forecast API

API REST de pronóstico meteorológico construida con **FastAPI** y **Docker**.

---

## Estructura del proyecto

```
ventusky-api/
├── app/
│   ├── __init__.py
│   ├── main.py              # Entrada de la app FastAPI
│   ├── routes.py            # Endpoints REST
│   └── ventusky_service.py  # Scraping y lógica de negocio
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── README.md
```

---

## Requisitos

- [Docker](https://docs.docker.com/get-docker/) ≥ 24
- [Docker Compose](https://docs.docker.com/compose/install/) ≥ 2

---

## Levantar con Docker Compose

```bash
# 1. Clonar / copiar el proyecto
cd ventusky-api

# 2. Construir la imagen
docker compose build

# 3. Levantar en background
docker compose up -d

# 4. Ver logs
docker compose logs -f

# 5. Detener
docker compose down
```

La API quedará disponible en: **http://localhost:3001**

---

## Endpoints

### `GET /health`
Verificación de estado del servicio.

```bash
curl http://localhost:8000/health
# {"status":"ok"}
```

---

### `GET /forecast/hourly`
Pronóstico hora a hora (8 horarios por día).

| Parámetro | Tipo  | Requerido | Descripción |
|-----------|-------|-----------|-------------|
| `lat`     | float | ✅        | Latitud     |
| `lon`     | float | ✅        | Longitud    |

```bash
curl "http://localhost:8000/forecast/hourly?lat=-17.783&lon=-63.182"
```

---

### `GET /forecast/daily`
Resumen diario: temperatura min/max, lluvia acumulada, velocidad y ráfaga de viento.

```bash
curl "http://localhost:8000/forecast/daily?lat=-17.783&lon=-63.182"
```

---

### `GET /forecast/tramos`
Pronóstico dividido por tramos del día: `madrugada`, `mañana`, `tarde`, `noche`.

```bash
curl "http://localhost:8000/forecast/tramos?lat=-17.783&lon=-63.182"
```

---

## Respaldo: Windy (`/windy/*`) y Foreca (`/foreca/*`)

Mismos endpoints, parámetros y **formato de respuesta idéntico** a `/forecast/*`
(mismas claves y tipos). Si Ventusky falla, basta cambiar el prefijo en la app:

```bash
curl "http://localhost:3001/windy/daily?lat=-17.783&lon=-63.182"
curl "http://localhost:3001/windy/daily?lat=-17.783&lon=-63.182&modelo=gfs"   # ecmwf (default), gfs, icon, default
curl "http://localhost:3001/foreca/daily?lat=-17.783&lon=-63.182"
```

Endpoints en cada una: `hourly`, `daily`, `tramos`, `next24h`, `daytramo`.

| | Ventusky | Windy | Foreca |
|---|---|---|---|
| Días (`d_1…`) | 8 | ~4 (horizonte de Windy) | 8 |
| `hoy` / `next24h` | hora a hora | interpolado desde pasos de 3 h | hora a hora |
| `rp` (prob. lluvia) | sí (luego `-1`) | siempre `-1` (Windy no la da) | sí |
| `location` | punto de la grilla | coordenada pedida (altitud vía Open-Meteo) | localidad Foreca más cercana |
| `condicion` (next24h) | texto de Ventusky | según la lluvia (no hay nubosidad) | según el símbolo de Foreca |

- Respuestas en caché 30 min por coordenada (`ALT_CACHE_TTL_SECONDS`).
- Son endpoints internos de windy.com y foreca.com, no APIs oficiales: pueden cambiar o bloquearse sin aviso.
- Código: `app/windy_service.py`, `app/foreca_service.py` (heredan de `VentuskyService`
  y reutilizan sus getters sin modificarlos), `app/alt_common.py`, `app/routes_alt.py`.

### Las 3 juntas + promedio (`/todas/*`)

Consulta Ventusky, Windy y Foreca en paralelo y devuelve todo en una respuesta.
Cada bloque tiene **exactamente** el formato de `/forecast/<endpoint>`:

```json
{
  "fuentes":  ["ventusky", "windy", "foreca"],
  "errores":  {},
  "promedio": { "location": {...}, "data": [...] },
  "ventusky": { "location": {...}, "data": [...] },
  "windy":    { "location": {...}, "data": [...] },
  "foreca":   { "location": {...}, "data": [...] }
}
```

- Endpoints: `/todas/hourly`, `/todas/daily`, `/todas/tramos`, `/todas/next24h`, `/todas/daytramo` (opcional `&modelo=` para Windy).
- `promedio`: mismo peso para las 3. Temperatura, lluvia y viento = media; `rp` = media ignorando `-1`;
  dirección = media circular; `condicion` = la más repetida. Los días 5–8 promedian solo Ventusky y Foreca (Windy no llega).
- Si una fuente falla, viene en `null`, su error en `errores` y el promedio se hace con las demás.
  Solo responde 502 si fallan las tres.

---

## Motor de consenso (`/ensemble/*`)

Combina varias fuentes con un promedio ponderado hora a hora y devuelve el mismo
formato que `/forecast/*`, más campos extra. Si una fuente falla, su peso se
reparte entre las demás.

| Fuente | Modelo | Peso por defecto |
|--------|--------|------------------|
| Ventusky (scraping) | mezcla propia de Ventusky | 0.30 |
| Open-Meteo | ECMWF IFS (el que Windy muestra por defecto) | 0.30 |
| Open-Meteo | GFS (NOAA) | 0.15 |
| Open-Meteo | ICON (DWD) | 0.15 |
| MET Norway | base ECMWF | 0.10 |

Endpoints: `/ensemble/hourly` (`paso=1` o `3`), `/ensemble/daily`,
`/ensemble/tramos`, `/ensemble/next24h`, `/ensemble/daytramo` y
`/ensemble/fuentes` (resumen diario de cada fuente por separado, para comparar).

Campos extra:

| Campo | Descripción |
|-------|-------------|
| `rp` | Probabilidad de lluvia (%) completa los 8 días; donde Ventusky da `-1`, la aportan ECMWF/GFS |
| `sr_rango` | Lluvia mínima y máxima entre fuentes `[min, max]` |
| `confianza` | `alta` / `media` / `baja` según qué tanto coinciden las fuentes |
| `horas` | Horas incluidas en el día (hoy es parcial) |

Variables de entorno:

| Variable | Uso |
|----------|-----|
| `ENSEMBLE_WEIGHTS` | JSON para cambiar pesos, ej. `{"gfs": 0.05, "ventusky": 0.4}` |
| `CACHE_TTL_SECONDS` | Duración de la caché por coordenada (default 1200) |
| `OPEN_METEO_URL` | Open-Meteo propio (en docker-compose: `http://open-meteo:8080`). Por defecto usa la API pública, que es solo para pruebas / uso no comercial |
| `METNO_USER_AGENT` | MET Norway exige identificar la app con un contacto, ej. `iagro-api/1.0 contacto@dominio.com` |

### Open-Meteo propio (gratis y comercial)

`docker compose up -d` levanta también el contenedor `open-meteo` (código AGPL-3.0,
datos CC BY 4.0). No descarga todo: lee los modelos bajo demanda desde el bucket
público de AWS y los guarda en el volumen `open-meteo-data`.

- La **primera** consulta tras crear el contenedor tarda varios minutos; la API la
  dispara sola al arrancar (precalentamiento). Luego responde en 1–4 s.
- Mientras no responde, el consenso sigue funcionando con Ventusky y MET Norway.
- Las respuestas de `/ensemble` incluyen `fuentes.creditos`: la licencia CC BY 4.0
  exige citar la fuente (basta una línea tipo "Datos: Open-Meteo, MET Norway").

---

## Campos de respuesta

| Campo  | Descripción                        |
|--------|------------------------------------|
| `td`   | Temperatura (°C)                   |
| `sr`   | Lluvia acumulada (mm)              |
| `rp`   | Probabilidad de lluvia (%)         |
| `vsd`  | Velocidad del viento (km/h)        |
| `vg`   | Ráfaga de viento (km/h)            |
| `vdId` | Dirección del viento (ID)          |
| `vd45` | Dirección del viento (45°)         |

---

## Desarrollo local (sin Docker)

```bash
# Crear entorno virtual
python -m venv .venv
source .venv/bin/activate        # Linux/Mac
.venv\Scripts\activate           # Windows

# Instalar dependencias
pip install -r requirements.txt

# Correr la API
uvicorn app.main:app --reload --port 8000
```
