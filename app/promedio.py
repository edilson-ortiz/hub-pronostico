"""
Promedio simple (mismo peso) de Ventusky, Windy y Foreca con el MISMO formato que /forecast.

Se promedian los datos internos de cada servicio (next_24h y los bloques de 3h de d_1..d_8)
y el resultado se carga en un VentuskyService sin descargar nada: sus getters, sin
modificar, arman hourly/daily/tramos/next24h/daytramo igual que para Ventusky.

Reglas:
  - td, sr, vsd, vg: promedio de las fuentes que tienen el dato.
  - rp: promedio ignorando -1/None (sin dato); si ninguna lo tiene -> -1.
  - dirección: promedio circular de los grados -> sector de 45° (vdId / vd45).
  - condicion: la más repetida entre fuentes (en empate, la de la primera fuente).
  - Un día o una hora entra si al menos una fuente lo tiene (Windy cubre ~4 días).
"""
import math
from collections import Counter
from typing import Any, Dict, List, Optional

from app import alt_common as c
from app.ventusky_service import VentuskyService


def _media(vals: List[Optional[float]]) -> Optional[float]:
    v = [x for x in vals if x is not None]
    return sum(v) / len(v) if v else None


def _media_rp(vals: List[Optional[float]]) -> Optional[float]:
    return _media([x for x in vals if x is not None and x >= 0])


def _media_circular(grados: List[Optional[float]]) -> Optional[float]:
    g = [x for x in grados if x is not None]
    if not g:
        return None
    x = sum(math.cos(math.radians(d)) for d in g)
    y = sum(math.sin(math.radians(d)) for d in g)
    if abs(x) < 1e-9 and abs(y) < 1e-9:
        return g[0]
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def _moda(vals: List[Optional[str]]) -> Optional[str]:
    v = [x for x in vals if x]
    return Counter(v).most_common(1)[0][0] if v else None


def _fila_24h(filas: List[Dict[str, Any]]) -> Dict[str, Any]:
    grados = _media_circular([f["direccion_grados"] for f in filas])
    return {
        "hora": filas[0]["hora"],
        "dia_relativo": filas[0]["dia_relativo"],
        "condicion": _moda([f["condicion"] for f in filas]),
        "temperatura_c": c.entero(_media([f["temperatura_c"] for f in filas])),
        "precipitacion_mm": c.mm(_media([f["precipitacion_mm"] for f in filas])),
        "probabilidad_precipitacion": c.prob(_media_rp([f["probabilidad_precipitacion"] for f in filas])),
        "direccion_viento": c.dir_texto(grados),
        "direccion_grados": c.dir_45(grados),
        "velocidad_viento_kmh": c.entero(_media([f["velocidad_viento_kmh"] for f in filas])),
        "rafaga_kmh": c.entero(_media([f["rafaga_kmh"] for f in filas])),
    }


def _bloque_3h(bloques: List[Dict[str, Any]]) -> Dict[str, Any]:
    grados = _media_circular([b["vd45"] for b in bloques])
    sr = _media([b["sr"] for b in bloques])
    return {
        "h": bloques[0]["h"],
        "td": c.entero(_media([b["td"] for b in bloques])),
        "sr": c.mm(sr) if sr is not None else 0,
        "rp": c.prob(_media_rp([b["rp"] for b in bloques])),
        "vdId": c.dir_texto(grados),
        "vd45": c.dir_45(grados),
        "vsd": c.entero(_media([b["vsd"] for b in bloques])),
        "vg": c.entero(_media([b["vg"] for b in bloques])),
    }


def promediar(servicios: List[VentuskyService], lat: float, lon: float) -> VentuskyService:
    """`servicios` ya cargados (load_forecast hecho). El primero manda en location y orden."""
    prom = VentuskyService(lat, lon)
    prom.note = servicios[0].note

    # --- next_24h: se alinean por (día relativo, hora) ---
    filas: Dict[tuple, List[Dict[str, Any]]] = {}
    for s in servicios:
        for f in s.next_24h or []:
            filas.setdefault((f["dia_relativo"], f["hora"]), []).append(f)
    orden = {"hoy": 0, "mañana": 1}
    claves = sorted(filas, key=lambda k: (orden.get(k[0], 2), k[1]))
    prom.next_24h = [_fila_24h(filas[k]) for k in claves][:c.FILAS_24H]
    prom.hoy_horas = [f for f in prom.next_24h if f["dia_relativo"] == "hoy"]
    prom.fecha_hoy = next((s.fecha_hoy for s in servicios if s.fecha_hoy), None)

    # --- d_1..d_8: se alinean por id de día y hora del bloque ---
    dias: Dict[str, Dict[str, Any]] = {}
    for s in servicios:
        for d in s.organized_days or []:
            dia = dias.setdefault(d["id"], {"fecha": d["fecha"], "slots": {}})
            for b in d["horarios"]:
                dia["slots"].setdefault(b["h"], []).append(b)
    prom.organized_days = []
    for dia_id in sorted(dias, key=lambda k: int(k.split("_")[1])):
        dia = dias[dia_id]
        prom.organized_days.append({
            "id": dia_id,
            "fecha": dia["fecha"],
            "horarios": [_bloque_3h(dia["slots"][h]) for h in sorted(dia["slots"])],
        })
    prom.astro_dates = [d["fecha"] for d in prom.organized_days]
    return prom
