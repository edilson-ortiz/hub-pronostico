import json
import os

# Peso de cada fuente/modelo en el consenso. Se renormalizan hora a hora con las
# fuentes que respondieron, así que no es obligatorio que sumen 1.
# "ecmwf" es el modelo que Windy muestra por defecto.
DEFAULT_WEIGHTS = {
    "ventusky": 0.30,
    "ecmwf": 0.30,
    "gfs": 0.15,
    "icon": 0.15,
    "metno": 0.10,
}


def _load_weights() -> dict:
    # Ej: ENSEMBLE_WEIGHTS='{"ventusky": 0.4, "metno": 0}'
    raw = os.getenv("ENSEMBLE_WEIGHTS")
    if not raw:
        return dict(DEFAULT_WEIGHTS)
    return {**DEFAULT_WEIGHTS, **{k: float(v) for k, v in json.loads(raw).items()}}


WEIGHTS = _load_weights()
CACHE_TTL_SECONDS = int(os.getenv("CACHE_TTL_SECONDS", "1200"))
DEFAULT_TZ = os.getenv("DEFAULT_TZ", "America/La_Paz")
HTTP_TIMEOUT = float(os.getenv("HTTP_TIMEOUT", "20"))

# Open-Meteo auto-hospedado (open source, uso comercial permitido): ver docker-compose.yml.
# La API pública api.open-meteo.com solo sirve para pruebas / uso no comercial.
OPEN_METEO_URL = os.getenv("OPEN_METEO_URL", "https://api.open-meteo.com").rstrip("/")

# MET Norway es gratis (CC BY 4.0) pero exige un User-Agent con la app y un contacto
# (email o web). Identificaciones falsas o aleatorias las tratan como abuso.
METNO_USER_AGENT = os.getenv("METNO_USER_AGENT", "iagro-forecast-api/1.0")

# Atribución exigida por CC BY 4.0; se devuelve en cada respuesta de /ensemble.
CREDITOS = [
    "Open-Meteo (open-meteo.com) - modelos ECMWF, NOAA GFS y DWD ICON, CC BY 4.0",
    "MET Norway (api.met.no), CC BY 4.0",
    "Ventusky (ventusky.com)",
]
