"""
Pronóstico de Windy con la MISMA salida que VentuskyService.

Fuente: endpoint JSON interno de windy.com (no es API pública documentada):
  GET https://node.windy.com/forecast/point/{modelo}/v3.0/{lat}/{lon}?step=3
  - pasos de 3h en hora local 02, 05, 08 ... 23 (los mismos cortes que Ventusky)
  - ~5 días, temperatura en Kelvin, viento en m/s, lluvia en mm por paso
  - no trae probabilidad de lluvia -> rp = -1 (igual que Ventusky cuando no tiene el dato)

Para "hoy" y next24h (que en Ventusky son hora a hora) se interpola temperatura y
viento entre pasos y la lluvia del paso se reparte en partes iguales.
"""
from datetime import datetime
from typing import Any, Dict
from zoneinfo import ZoneInfo

import httpx

from app import alt_common as c
from app.config import DEFAULT_TZ
from app.providers.base import HOUR, UTC, densify
from app.ventusky_service import VentuskyService

WINDY_URL = "https://node.windy.com/forecast/point"
MODELOS = ("ecmwf", "gfs", "icon", "default")
HEADERS = {
    "User-Agent": c.BROWSER_UA,
    "Referer": "https://www.windy.com/",
    "Origin": "https://www.windy.com",
    "Accept": "application/json",
}


async def _descargar(lat: float, lon: float, modelo: str) -> Dict[str, Any]:
    url = f"{WINDY_URL}/{modelo}/v3.0/{lat:.4f}/{lon:.4f}?step=3"
    async with httpx.AsyncClient(timeout=c.HTTP_TIMEOUT) as client:
        r = await client.get(url, headers=HEADERS)
    if r.status_code != 200:
        raise c.FuenteError(f"Windy HTTP {r.status_code}: {r.text[:200]}")
    data = r.json().get("data")
    if not data or not data.get("ts"):
        raise c.FuenteError("Windy devolvió un formato inesperado.")
    return data


def _condicion(mm_h: float, conv_frac: float) -> str:
    if mm_h < 0.1:
        return "sin precipitación"
    if conv_frac >= 0.5:
        return "chubascos" if mm_h < 4 else "tormenta"
    return "lluvia ligera" if mm_h < 1 else "lluvia" if mm_h < 4 else "lluvia fuerte"


def _serie(d: Dict[str, Any]) -> Dict[datetime, Dict[str, Any]]:
    n = len(d["ts"])

    def col(k):
        v = d.get(k)
        return v if v and len(v) == n else [None] * n

    temp, wind, gust, wdir = col("temperature"), col("wind"), col("windGust"), col("windDir")
    rain, conv = col("precipAmount"), col("precipConvectiveAmount")
    ts = [datetime.fromtimestamp(x / 1000, UTC) for x in d["ts"]]

    anchors = []
    for i, t in enumerate(ts):
        anchors.append((t, {
            "td": None if temp[i] is None else temp[i] - 273.15,
            "vsd": None if wind[i] is None else wind[i] * 3.6,
            "vg": None if gust[i] is None else gust[i] * 3.6,
            "vd": wdir[i],
        }))
    serie = densify(anchors)

    # Lluvia: el valor en t es lo acumulado desde el paso anterior; se reparte por hora.
    for i, t in enumerate(ts):
        paso = int((t - ts[i - 1]) / HOUR) if i > 0 else 3
        paso = max(paso, 1)
        total = rain[i] or 0.0
        frac_conv = (conv[i] or 0.0) / total if total > 0 else 0.0
        for k in range(paso):
            h = t - k * HOUR
            p = serie.get(h)
            if p is None:
                continue
            p["sr"] = total / paso
            p["cond"] = _condicion(total / paso, frac_conv)
    return serie


class WindyService(VentuskyService):
    """Misma interfaz y mismos getters que VentuskyService; solo cambia de dónde salen los datos."""

    def __init__(self, lat: float, lon: float, modelo: str = "ecmwf"):
        super().__init__(lat, lon)
        if modelo not in MODELOS:
            raise ValueError(f"modelo debe ser uno de {MODELOS}")
        self.modelo = modelo

    async def load_forecast(self):
        data = await c.cache.get_or_set(
            ("windy", self.modelo, *c.clave(self.lat, self.lon)),
            lambda: _descargar(self.lat, self.lon, self.modelo),
        )
        tz = ZoneInfo(DEFAULT_TZ)
        altitud = await c.elevacion(self.lat, self.lon)
        c.poblar(self, _serie(data), tz, c.nota(self.lat, self.lon, altitud, DEFAULT_TZ, tz))
