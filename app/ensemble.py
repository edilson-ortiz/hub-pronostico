"""
Motor de consenso: combina las series horarias de todas las fuentes con un
promedio ponderado y entrega las mismas vistas que /forecast (hourly, daily,
tramos) más probabilidad de lluvia completa, rango de lluvia y confianza.
"""
import asyncio
import logging
import math
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from app.cache import TTLCache
from app.config import CACHE_TTL_SECONDS, CREDITOS, DEFAULT_TZ, WEIGHTS
from app.providers import metno, open_meteo, ventusky
from app.providers.base import HOUR, UTC, Series, floor_hour

logger = logging.getLogger(__name__)

PROVIDERS = {
    "ventusky": ventusky.fetch,
    "open_meteo": open_meteo.fetch,
    "metno": metno.fetch,
}

WET_MM = 0.1  # mm/h a partir del cual una fuente "dice que llueve"
HORIZON_DAYS = 9
HORARIOS = [2, 5, 8, 11, 14, 17, 20, 23]  # mismos cortes de 3h que /forecast/hourly
TRAMOS_RANGOS = {
    "madrugada": range(0, 6),
    "mañana": range(6, 12),
    "tarde": range(12, 18),
    "noche": range(18, 24),
}
COMPASS = ["N", "NE", "E", "SE", "S", "SO", "O", "NO"]

_cache = TTLCache(CACHE_TTL_SECONDS)


class EnsembleError(Exception):
    pass


# ----------------------------------------------------------------------
# Helpers numéricos
# ----------------------------------------------------------------------
def _wmean(pairs: List[Tuple[float, float]]) -> Optional[float]:
    total = sum(w for _, w in pairs)
    return sum(v * w for v, w in pairs) / total if total else None


def _circular_mean(pairs: List[Tuple[float, float]]) -> Optional[float]:
    x = sum(w * math.cos(math.radians(d)) for d, w in pairs)
    y = sum(w * math.sin(math.radians(d)) for d, w in pairs)
    if abs(x) < 1e-9 and abs(y) < 1e-9:
        return None
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def _sector(deg: Optional[float]) -> Optional[int]:
    return None if deg is None else int((deg + 22.5) // 45) % 8


def _r1(v: Optional[float]) -> Optional[float]:
    return None if v is None else round(v, 1)


def _block_confidence(hours: List[Dict[str, Any]]) -> str:
    """
    Qué tanto coinciden las fuentes en el bloque (1 hora, tramo o día):
      - lluvia: fracción ponderada de fuentes que dan el bloque como lluvioso
        (1 mm/día, 0.5 mm/tramo o 3h, 0.1 mm/h); 50/50 es el peor caso.
      - temperatura: desviación estándar ponderada de la máxima de cada fuente.
    """
    n = len(hours)
    wet_mm = 1.0 if n >= 12 else 0.5 if n >= 3 else WET_MM
    pesos: Dict[str, float] = {}
    per_sr: Dict[str, List[float]] = {}
    per_td: Dict[str, List[float]] = {}
    for h in hours:
        pesos.update(h["pesos"])
        for s, v in h["sr_fuentes"].items():
            per_sr.setdefault(s, []).append(v)
        for s, v in h["td_fuentes"].items():
            per_td.setdefault(s, []).append(v)

    score = 1.0
    sr_tot = {s: sum(v) for s, v in per_sr.items() if len(v) >= 0.8 * n}
    if len(sr_tot) >= 2:
        acuerdo = _wmean([(1.0 if v >= wet_mm else 0.0, pesos[s]) for s, v in sr_tot.items()])
        score -= 0.5 * (1 - abs(2 * acuerdo - 1))
    td_max = {s: max(v) for s, v in per_td.items() if len(v) >= 0.8 * n}
    if len(td_max) >= 2:
        mean = _wmean([(v, pesos[s]) for s, v in td_max.items()])
        std = math.sqrt(_wmean([((v - mean) ** 2, pesos[s]) for s, v in td_max.items()]))
        score -= 0.5 * min(std / 3, 1)
    if max(len(sr_tot), len(td_max)) < 2:
        score *= 0.6
    return _confidence_label(score)


def _confidence_label(score: float) -> str:
    return "alta" if score >= 0.75 else "media" if score >= 0.5 else "baja"


# ----------------------------------------------------------------------
# Combinación hora a hora
# ----------------------------------------------------------------------
def combine(series: Dict[str, Series], weights: Dict[str, float], start: datetime, end: datetime) -> List[Dict[str, Any]]:
    hours = []
    t = start
    while t <= end:
        contrib = {s: ser[t] for s, ser in series.items() if t in ser and weights.get(s, 0) > 0}
        if contrib:
            h: Dict[str, Any] = {"t": t}
            for v in ("td", "sr", "rp", "vsd", "vg"):
                h[v] = _wmean([(p[v], weights[s]) for s, p in contrib.items() if p.get(v) is not None])
            h["vd"] = _circular_mean([(p["vd"], weights[s]) for s, p in contrib.items() if p.get("vd") is not None])

            sr_src = {s: p["sr"] for s, p in contrib.items() if p.get("sr") is not None}
            h["acuerdo_lluvia"] = _wmean([(1.0 if v >= WET_MM else 0.0, weights[s]) for s, v in sr_src.items()])
            h["fuentes"] = sorted(contrib)
            h["pesos"] = {s: weights[s] for s in contrib}
            h["sr_fuentes"] = sr_src
            h["td_fuentes"] = {s: p["td"] for s, p in contrib.items() if p.get("td") is not None}

            # Sin ninguna fuente probabilística: usar el acuerdo entre modelos como probabilidad
            if h["rp"] is None and h["acuerdo_lluvia"] is not None:
                h["rp"] = h["acuerdo_lluvia"] * 100
            hours.append(h)
        t += HOUR
    return hours


def aggregate(hours: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Resume un bloque de horas (tramo o día) con las mismas claves que /forecast."""
    td = [h["td"] for h in hours if h["td"] is not None]
    rp = [h["rp"] for h in hours if h["rp"] is not None]
    vsd = [h["vsd"] for h in hours if h["vsd"] is not None]
    vg = [h["vg"] for h in hours if h["vg"] is not None]
    sectors = [s for s in (_sector(h["vd"]) for h in hours) if s is not None]
    sector = Counter(sectors).most_common(1)[0][0] if sectors else None

    # Lluvia total según cada fuente (solo si cubre al menos 80% del bloque)
    per_source: Dict[str, List[float]] = {}
    for h in hours:
        for s, v in h["sr_fuentes"].items():
            per_source.setdefault(s, []).append(v)
    totals = [sum(v) for v in per_source.values() if len(v) >= 0.8 * len(hours)]

    return {
        "sr": round(sum(h["sr"] or 0 for h in hours), 1),
        "sr_rango": [round(min(totals), 1), round(max(totals), 1)] if totals else None,
        "rp": round(max(rp)) if rp else None,
        "td_min": _r1(min(td)) if td else None,
        "td_max": _r1(max(td)) if td else None,
        "vsd": _r1(sum(vsd) / len(vsd)) if vsd else None,
        "vg": _r1(max(vg)) if vg else None,
        "vdId": COMPASS[sector] if sector is not None else None,
        "vd45": sector * 45 if sector is not None else None,
        "confianza": _block_confidence(hours),
    }


# ----------------------------------------------------------------------
# Resultado
# ----------------------------------------------------------------------
class EnsembleForecast:
    def __init__(
        self,
        hours: List[Dict[str, Any]],
        tz: ZoneInfo,
        location: Dict[str, Any],
        fuentes: Dict[str, Any],
        series: Optional[Dict[str, Series]] = None,
    ):
        self.tz = tz
        self.series = series or {}
        self.location = location
        self.fuentes = fuentes
        self.hours = hours
        for h in self.hours:
            h["local"] = h["t"].astimezone(tz)

    def _days(self) -> List[Tuple[date, List[Dict[str, Any]]]]:
        days: Dict[date, List[Dict[str, Any]]] = {}
        for h in self.hours:
            days.setdefault(h["local"].date(), []).append(h)
        ordered = sorted(days.items())
        # El último día suele quedar cortado por el horizonte de las fuentes: no reportarlo a medias
        if len(ordered) > 1 and len(ordered[-1][1]) < 24:
            ordered.pop()
        return ordered

    def _day_id(self, d: date) -> str:
        offset = (d - datetime.now(self.tz).date()).days
        return "hoy" if offset == 0 else f"d_{offset}"

    def _hour_out(self, h: Dict[str, Any]) -> Dict[str, Any]:
        sector = _sector(h["vd"])
        return {
            "h": h["local"].strftime("%H:%M"),
            "td": _r1(h["td"]),
            "sr": _r1(h["sr"]),
            "rp": round(h["rp"]) if h["rp"] is not None else None,
            "vdId": COMPASS[sector] if sector is not None else None,
            "vd45": sector * 45 if sector is not None else None,
            "vsd": _r1(h["vsd"]),
            "vg": _r1(h["vg"]),
            "confianza": _block_confidence([h]),
        }

    def _block_3h(self, day_hours: List[Dict[str, Any]], end_hour: int) -> Optional[Dict[str, Any]]:
        """Bloque (H-3h, H] con el mismo significado que el JSON de Ventusky."""
        block = [h for h in day_hours if end_hour - 2 <= h["local"].hour <= end_hour]
        if not block:
            return None
        anchor = next((h for h in block if h["local"].hour == end_hour), block[-1])
        out = self._hour_out(anchor)
        out["h"] = f"{end_hour:02d}:00"
        out["sr"] = round(sum(h["sr"] or 0 for h in block), 1)
        rps = [h["rp"] for h in block if h["rp"] is not None]
        out["rp"] = round(max(rps)) if rps else None
        vgs = [h["vg"] for h in block if h["vg"] is not None]
        out["vg"] = _r1(max(vgs)) if vgs else None
        out["confianza"] = _block_confidence(block)
        return out

    # --- Vistas públicas (mismo formato que /forecast) ---
    def hourly(self, paso: int = 3) -> List[Dict[str, Any]]:
        result = []
        for d, day_hours in self._days():
            day_id = self._day_id(d)
            if paso == 1 or day_id == "hoy":
                horarios = [self._hour_out(h) for h in day_hours]
                granularidad = 1
            else:
                horarios = [b for b in (self._block_3h(day_hours, H) for H in HORARIOS) if b]
                granularidad = 3
            result.append({
                "id": day_id,
                "fecha": d.strftime("%d/%m/%Y"),
                "granularidad_horas": granularidad,
                "horarios": horarios,
            })
        return result

    def next_24h(self) -> List[Dict[str, Any]]:
        return [self._hour_out(h) for h in self.hours[:24]]

    def daily(self) -> List[Dict[str, Any]]:
        return [
            {"fecha": d.strftime("%d/%m/%Y"), "horas": len(day_hours), **aggregate(day_hours)}
            for d, day_hours in self._days()
        ]

    def tramos(self) -> List[Dict[str, Any]]:
        result = []
        for d, day_hours in self._days():
            resumen: Dict[str, Any] = {"fecha": d.strftime("%d/%m/%Y")}
            for tramo, rango in TRAMOS_RANGOS.items():
                bloque = [h for h in day_hours if h["local"].hour in rango]
                if bloque:
                    resumen[tramo] = aggregate(bloque)
            result.append(resumen)
        return result


# ----------------------------------------------------------------------
# Orquestación
# ----------------------------------------------------------------------
async def _fetch_provider(name: str, lat: float, lon: float) -> Dict[str, Any]:
    key = (name, round(lat, 3), round(lon, 3))
    return await _cache.get_or_set(key, lambda: PROVIDERS[name](lat, lon))


async def fetch_all(lat: float, lon: float) -> Tuple[Dict[str, Series], Optional[str], Dict[str, Any], Dict[str, Any]]:
    names = list(PROVIDERS)
    results = await asyncio.gather(*(_fetch_provider(n, lat, lon) for n in names), return_exceptions=True)

    series: Dict[str, Series] = {}
    estado: Dict[str, Any] = {}
    meta: Dict[str, Any] = {}
    tz_name = None
    for name, res in zip(names, results):
        if isinstance(res, Exception):
            logger.warning("Fuente %s falló: %r", name, res)
            estado[name] = {"ok": False, "error": type(res).__name__}
            continue
        series.update(res["series"])
        meta.update({k: v for k, v in res.get("meta", {}).items() if v is not None})
        tz_name = tz_name or res.get("tz")
        estado[name] = {"ok": True, "modelos": sorted(res["series"])}

    if not series:
        raise EnsembleError("Ninguna fuente de pronóstico respondió.")
    return series, tz_name, estado, meta


async def build_ensemble(lat: float, lon: float, weights: Optional[Dict[str, float]] = None) -> EnsembleForecast:
    weights = weights or WEIGHTS
    series, tz_name, estado, meta = await fetch_all(lat, lon)
    tz = ZoneInfo(tz_name or DEFAULT_TZ)

    start = floor_hour(datetime.now(UTC)) + HOUR
    hours = combine(series, weights, start, start + timedelta(days=HORIZON_DAYS))
    if not hours:
        raise EnsembleError("Las fuentes no devolvieron datos para el horizonte pedido.")

    fuentes = {
        "proveedores": estado,
        "pesos": {s: w for s, w in weights.items() if s in series and w > 0},
        "creditos": CREDITOS,
    }
    location = {"lat": lat, "lon": lon, "zona_horaria": str(tz), **meta}
    return EnsembleForecast(hours, tz, location, fuentes, series)


async def per_source_daily(lat: float, lon: float) -> Dict[str, Any]:
    """Resumen diario de cada fuente por separado, para comparar y calibrar pesos."""
    series, tz_name, estado, _ = await fetch_all(lat, lon)
    tz = ZoneInfo(tz_name or DEFAULT_TZ)
    start = floor_hour(datetime.now(UTC)) + HOUR
    end = start + timedelta(days=HORIZON_DAYS)
    out = {}
    for name, ser in series.items():
        hours = combine({name: ser}, {name: 1.0}, start, end)
        out[name] = EnsembleForecast(hours, tz, {}, {}).daily() if hours else []
    return {"proveedores": estado, "fuentes": out}


COMPARE_VARS = ("td", "sr", "rp", "vsd", "vg", "vd")


async def compare(lat: float, lon: float) -> Dict[str, Any]:
    """
    Series horarias alineadas de cada fuente y del consenso, más el resumen diario
    de cada una. Es lo que consume el panel /ui para ver cómo se promedia.
    """
    fc = await build_ensemble(lat, lon)
    hours = [h for _, day_hours in fc._days() for h in day_hours]
    times = [h["t"] for h in hours]

    fuentes = {
        name: {v: [_r1(ser[t].get(v)) if t in ser else None for t in times] for v in COMPARE_VARS}
        for name, ser in fc.series.items()
    }
    consenso = {v: [_r1(h[v]) for h in hours] for v in COMPARE_VARS}
    consenso["confianza"] = [_block_confidence([h]) for h in hours]

    diario = {"consenso": fc.daily()}
    for name, ser in fc.series.items():
        own = combine({name: ser}, {name: 1.0}, times[0], times[-1])
        diario[name] = EnsembleForecast(own, fc.tz, {}, {}).daily() if own else []

    return {
        "location": fc.location,
        "fuentes_info": fc.fuentes,
        "horas": [h["local"].strftime("%Y-%m-%dT%H:%M") for h in hours],
        "fuentes": fuentes,
        "consenso": consenso,
        "diario": diario,
    }
