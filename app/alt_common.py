"""
Piezas comunes para las fuentes alternativas a Ventusky (Windy, Foreca).

Cada fuente arma una serie HORARIA {datetime aware: punto} y `poblar()` la convierte
en los mismos atributos que VentuskyService.load_forecast() deja listos
(note, next_24h, hoy_horas, fecha_hoy, organized_days). Así los getters de
VentuskyService, sin ninguna modificación, devuelven exactamente el mismo formato.

Punto: td (°C), sr (mm en la hora que TERMINA en t), rp (%), vsd (km/h),
       vg (ráfaga km/h), vd (grados, de dónde sopla), cond (texto).
"""
import math
import os
from datetime import datetime, time, timedelta
from typing import Any, Dict, Optional

import httpx

from app.cache import TTLCache

HOUR = timedelta(hours=1)
HORARIOS = [2, 5, 8, 11, 14, 17, 20, 23]   # mismos cortes que VentuskyService.HORARIOS
DIAS = 8                                    # Ventusky entrega d_1 .. d_8
FILAS_24H = 25                              # Ventusky entrega 25 filas en next24h
COMPASS = ["N", "NE", "E", "SE", "S", "SO", "O", "NO"]
SIN_DATO_RP = -1                            # misma convención que Ventusky para "sin probabilidad"

BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
HTTP_TIMEOUT = float(os.getenv("HTTP_TIMEOUT", "20"))

# Los modelos se actualizan cada 6-12 h: no tiene sentido consultar más seguido.
cache = TTLCache(int(os.getenv("ALT_CACHE_TTL_SECONDS", "1800")))
_elevaciones: Dict[tuple, Optional[int]] = {}


class FuenteError(Exception):
    pass


# ----------------------------------------------------------------------
# Conversión de valores al estilo Ventusky
# ----------------------------------------------------------------------
def entero(x: Optional[float]) -> Optional[int]:
    return None if x is None else int(math.floor(x + 0.5))


def mm(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(float(x), 1)


def sector(deg: Optional[float]) -> Optional[int]:
    return None if deg is None else int(((deg % 360) + 22.5) // 45) % 8


def dir_texto(deg: Optional[float]) -> Optional[str]:
    s = sector(deg)
    return None if s is None else COMPASS[s]


def dir_45(deg: Optional[float]) -> Optional[int]:
    s = sector(deg)
    return None if s is None else s * 45


def prob(x: Optional[float]) -> int:
    return SIN_DATO_RP if x is None else entero(x)


def clave(lat: float, lon: float) -> tuple:
    return (round(lat, 2), round(lon, 2))


# ----------------------------------------------------------------------
# Altitud (Windy no la da). Open-Meteo elevation: gratis, sin clave.
# ----------------------------------------------------------------------
async def elevacion(lat: float, lon: float) -> Optional[int]:
    k = clave(lat, lon)
    if k in _elevaciones:
        return _elevaciones[k]
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            r = await client.get(
                "https://api.open-meteo.com/v1/elevation",
                params={"latitude": lat, "longitude": lon},
            )
            r.raise_for_status()
            valor = entero(r.json()["elevation"][0])
    except Exception:
        return None  # no se cachea el fallo: se reintenta en la próxima consulta
    _elevaciones[k] = valor
    return valor


# ----------------------------------------------------------------------
# Serie horaria -> atributos de VentuskyService
# ----------------------------------------------------------------------
def poblar(svc, serie: Dict[datetime, Dict[str, Any]], tz, note: Dict[str, Any]) -> None:
    """Deja `svc` (subclase de VentuskyService) igual que tras su load_forecast()."""
    if not serie:
        raise FuenteError("La fuente no devolvió datos.")

    local = {t.astimezone(tz): p for t, p in serie.items()}
    ahora = datetime.now(tz)
    hoy = ahora.date()
    hora_actual = ahora.replace(minute=0, second=0, microsecond=0)

    # --- next_24h: desde la próxima hora en punto, 25 filas (como la tabla de Ventusky) ---
    futuras = sorted(t for t in local if t > hora_actual)[:FILAS_24H]
    next_24h = []
    for t in futuras:
        p = local[t]
        offset = (t.date() - hoy).days
        next_24h.append({
            "hora": t.strftime("%H:%M"),
            "dia_relativo": "hoy" if offset == 0 else "mañana" if offset == 1 else "pasado mañana",
            "condicion": p.get("cond"),
            "temperatura_c": entero(p.get("td")),
            "precipitacion_mm": mm(p.get("sr")),
            "probabilidad_precipitacion": prob(p.get("rp")),
            "direccion_viento": dir_texto(p.get("vd")),
            "direccion_grados": dir_45(p.get("vd")),
            "velocidad_viento_kmh": entero(p.get("vsd")),
            "rafaga_kmh": entero(p.get("vg")),
        })

    # --- d_1 .. d_8: bloques de 3h (H-3h, H] como el JSON data-forecast de Ventusky ---
    organized_days = []
    for n in range(1, DIAS + 1):
        fecha = hoy + timedelta(days=n)
        horarios = []
        for H in HORARIOS:
            t = datetime.combine(fecha, time(H), tz)
            p = local.get(t)
            if p is None:
                break
            bloque = [b for b in (local.get(t - k * HOUR) for k in range(3)) if b]
            lluvias = [b["sr"] for b in bloque if b.get("sr") is not None]
            probs = [b["rp"] for b in bloque if b.get("rp") is not None]
            rafagas = [b["vg"] for b in bloque if b.get("vg") is not None]
            horarios.append({
                "h": f"{H:02d}:00",
                "td": entero(p.get("td")),
                "sr": mm(sum(lluvias)) if lluvias else 0,
                "rp": prob(max(probs) if probs else None),
                "vdId": dir_texto(p.get("vd")),
                "vd45": dir_45(p.get("vd")),
                "vsd": entero(p.get("vsd")),
                "vg": entero(max(rafagas)) if rafagas else None,
            })
        if len(horarios) < len(HORARIOS):
            break  # fin del horizonte de la fuente: no se reportan días a medias
        organized_days.append({
            "id": f"d_{n}",
            "fecha": fecha.strftime("%d/%m/%Y"),
            "horarios": horarios,
        })

    svc.note = note
    svc.next_24h = next_24h
    svc.hoy_horas = [h for h in next_24h if h["dia_relativo"] == "hoy"]
    svc.fecha_hoy = ahora.strftime("%d/%m/%Y")
    svc.organized_days = organized_days
    svc.astro_dates = [d["fecha"] for d in organized_days]


def nota(lat: float, lon: float, altitud: Optional[int], tz_name: str, tz) -> Dict[str, Any]:
    """Mismo formato que VentuskyService.note."""
    return {
        "lat": lat,
        "lon": lon,
        "altitud_m": altitud,
        "fecha_hora": datetime.now(tz).replace(second=0, microsecond=0, tzinfo=None).isoformat(),
        "zona_horaria": tz_name,
    }
