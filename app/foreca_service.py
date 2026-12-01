"""
Pronóstico de Foreca con la MISMA salida que VentuskyService.

Fuente (endpoints internos de foreca.com, no son API pública documentada):
  GET https://api.foreca.net/locations/{lon},{lat}.json      -> localidad más cercana (¡lon primero!)
  GET https://www.foreca.com/{id}/{slug}/hourly?day={0..8}   -> pronóstico hora a hora del día N;
      la página trae los datos como JSON dentro de renderHourly({ data: [...] }).

Foreca no da el punto exacto sino la localidad más cercana: `location.lat/lon/altitud_m`
son los de esa localidad. Hora a hora durante los 9 días (hoy + 8), igual que Ventusky.
"""
import asyncio
import json
import re
from datetime import datetime
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

import httpx

from app import alt_common as c
from app.config import DEFAULT_TZ
from app.ventusky_service import VentuskyService

LOCATIONS_URL = "https://api.foreca.net/locations/{lon:.4f},{lat:.4f}.json"
HOURLY_URL = "https://www.foreca.com/{id}/{slug}/hourly?day={day}"
API_HEADERS = {
    "User-Agent": c.BROWSER_UA,
    "Referer": "https://www.foreca.com/",
    "Origin": "https://www.foreca.com",
    "Accept": "application/json",
}
PAGE_HEADERS = {"User-Agent": c.BROWSER_UA, "Accept": "text/html"}

NUBES = {0: "despejado", 1: "mayormente despejado", 2: "parcialmente nublado",
         3: "mayormente nublado", 4: "nublado"}
PRECIP = {0: "lluvia", 1: "aguanieve", 2: "nieve"}


def condicion(symb: str | None) -> str | None:
    """Símbolo Foreca [d|n][nubes 0-4][precip 0-4][tipo 0-2], ej. d310 -> 'lluvia ligera'."""
    if not symb or len(symb) < 4 or not symb[1:4].isdigit():
        return None
    nubes, intensidad, tipo = int(symb[1]), int(symb[2]), int(symb[3])
    if intensidad == 0:
        return NUBES.get(nubes)
    if intensidad >= 4:
        return "tormenta"
    base = PRECIP.get(tipo, "lluvia")
    return {1: f"{base} ligera", 2: base, 3: f"{base} fuerte"}[intensidad]


def _slug(texto: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", texto or "x").strip("-") or "x"


def _extraer_horas(html: str) -> List[Dict[str, Any]]:
    i = html.find("renderHourly(")
    j = html.find("data:", i) if i >= 0 else -1
    k = html.find("[", j) if j >= 0 else -1
    if k < 0:
        raise c.FuenteError("Foreca: no se encontraron datos horarios en la página.")
    datos, _ = json.JSONDecoder().raw_decode(html, k)
    return datos


async def _descargar(lat: float, lon: float) -> Dict[str, Any]:
    async with httpx.AsyncClient(timeout=c.HTTP_TIMEOUT, follow_redirects=True) as client:
        r = await client.get(LOCATIONS_URL.format(lat=lat, lon=lon), headers=API_HEADERS)
        if r.status_code != 200:
            raise c.FuenteError(f"Foreca locations HTTP {r.status_code}: {r.text[:200]}")
        loc = r.json()
        if "id" not in loc:
            raise c.FuenteError("Foreca no devolvió la localidad.")
        slug = _slug(f"{loc.get('name', '')}-{loc.get('countryName', '')}")

        async def dia(n: int) -> List[Dict[str, Any]]:
            resp = await client.get(HOURLY_URL.format(id=loc["id"], slug=slug, day=n), headers=PAGE_HEADERS)
            resp.raise_for_status()
            return _extraer_horas(resp.text)

        paginas = await asyncio.gather(*(dia(n) for n in range(c.DIAS + 1)), return_exceptions=True)

    if isinstance(paginas[0], Exception):
        raise c.FuenteError(f"Foreca hourly: {paginas[0]}")
    horas: List[Dict[str, Any]] = []
    for p in paginas:
        if isinstance(p, Exception):
            break  # se usa lo que haya hasta el primer día que falló
        horas.extend(p)
    return {"loc": loc, "horas": horas}


def _serie(horas: List[Dict[str, Any]], tz) -> Dict[datetime, Dict[str, Any]]:
    serie = {}
    for h in horas:
        try:
            t = datetime.strptime(h["time"][:16], "%Y-%m-%dT%H:%M").replace(tzinfo=tz)
        except (KeyError, ValueError, TypeError):
            continue
        vsd = h.get("windskmh")
        if vsd is None and h.get("winds") is not None:
            vsd = h["winds"] * 3.6
        vg = h.get("maxwindkmh")
        if vg is None and h.get("maxwind") is not None:
            vg = h["maxwind"] * 3.6
        serie[t] = {
            "td": h.get("temp"),
            "sr": h.get("rain"),
            "rp": h.get("rainp"),
            "vsd": vsd,
            "vg": vg,
            "vd": h.get("windd"),
            "cond": condicion(h.get("symb")),
        }
    return serie


class ForecaService(VentuskyService):
    """Misma interfaz y mismos getters que VentuskyService; solo cambia de dónde salen los datos."""

    async def load_forecast(self):
        data = await c.cache.get_or_set(
            ("foreca", *c.clave(self.lat, self.lon)),
            lambda: _descargar(self.lat, self.lon),
        )
        loc = data["loc"]
        tz_name = loc.get("timezone") or DEFAULT_TZ
        tz = ZoneInfo(tz_name)
        note = c.nota(
            loc.get("lat", self.lat), loc.get("lon", self.lon),
            c.entero(loc.get("elevation")), tz_name, tz,
        )
        c.poblar(self, _serie(data["horas"], tz), tz, note)
