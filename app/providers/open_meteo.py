import logging
from datetime import datetime
from typing import Any, Dict
from zoneinfo import ZoneInfo

import httpx

from app.config import HTTP_TIMEOUT, OPEN_METEO_URL
from app.providers.base import UTC

logger = logging.getLogger(__name__)

# nombre en el ensemble -> modelo en Open-Meteo
MODELS = {
    "ecmwf": "ecmwf_ifs025",
    "gfs": "gfs_seamless",
    "icon": "icon_seamless",
}
VARIABLES = {
    "td": "temperature_2m",
    "sr": "precipitation",  # acumulado de la hora anterior
    "rp": "precipitation_probability",
    "vsd": "wind_speed_10m",
    "vg": "wind_gusts_10m",
    "vd": "wind_direction_10m",
}


async def fetch(lat: float, lon: float, timeout: float = HTTP_TIMEOUT) -> Dict[str, Any]:
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": ",".join(VARIABLES.values()),
        "models": ",".join(MODELS.values()),
        "timezone": "auto",
        "forecast_days": 10,
        "wind_speed_unit": "kmh",
    }

    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.get(f"{OPEN_METEO_URL}/v1/forecast", params=params)
        r.raise_for_status()
        data = r.json()

    tz = ZoneInfo(data["timezone"])
    hourly = data["hourly"]
    times = [datetime.fromisoformat(t).replace(tzinfo=tz).astimezone(UTC) for t in hourly["time"]]

    series = {}
    for name, model in MODELS.items():
        cols = {v: hourly.get(f"{api}_{model}") or [None] * len(times) for v, api in VARIABLES.items()}
        series[name] = {
            t: {v: cols[v][i] for v in VARIABLES}
            for i, t in enumerate(times)
            if cols["td"][i] is not None
        }

    return {"series": series, "tz": data["timezone"]}


async def warmup() -> None:
    """
    Un Open-Meteo auto-hospedado recién iniciado tarda minutos en la primera consulta
    (descarga metadatos de S3); después responde en 1-4 s. Se dispara al arrancar.
    """
    if "api.open-meteo.com" in OPEN_METEO_URL:
        return
    try:
        await fetch(-17.783, -63.182, timeout=900)
        logger.info("Open-Meteo precalentado")
    except Exception as e:
        logger.warning("No se pudo precalentar Open-Meteo: %r", e)
