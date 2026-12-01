"""
Formato común de todas las fuentes.

Cada proveedor devuelve una serie horaria por modelo: {hora_utc: punto}.
La hora marca el FINAL del intervalo, igual que Ventusky y Open-Meteo:
  sr en 14:00 = lluvia acumulada entre 13:00 y 14:00.

Punto: td (°C), sr (mm/h), rp (% prob. lluvia), vsd (km/h), vg (ráfaga km/h),
       vd (dirección del viento en grados, de dónde sopla).
"""
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Tuple

UTC = timezone.utc
HOUR = timedelta(hours=1)

Point = Dict[str, Any]
Series = Dict[datetime, Point]

INSTANT_VARS = ("td", "vsd", "vg")


def empty_point() -> Point:
    return {"td": None, "sr": None, "rp": None, "vsd": None, "vg": None, "vd": None}


def floor_hour(dt: datetime) -> datetime:
    return dt.replace(minute=0, second=0, microsecond=0)


def densify(anchors: List[Tuple[datetime, Point]]) -> Series:
    """
    Convierte puntos espaciados (3h, 6h) en serie horaria: interpola linealmente
    td/vsd/vg y toma la dirección del ancla más cercana. No toca sr/rp, que el
    proveedor reparte según el significado de su acumulado.
    """
    anchors = sorted(anchors, key=lambda a: a[0])
    out: Series = {}
    for (t0, p0), (t1, p1) in zip(anchors, anchors[1:]):
        steps = max(int((t1 - t0) / HOUR), 1)
        for k in range(steps):
            f = k / steps
            p = empty_point()
            for v in INSTANT_VARS:
                a, b = p0.get(v), p1.get(v)
                if a is not None and b is not None:
                    p[v] = a + (b - a) * f
                elif k == 0:
                    p[v] = a
            p["vd"] = p0.get("vd") if f < 0.5 else p1.get("vd")
            out[t0 + k * HOUR] = p
    if anchors:
        t, p = anchors[-1]
        last = empty_point()
        for v in (*INSTANT_VARS, "vd"):
            last[v] = p.get(v)
        out[t] = last
    return out
