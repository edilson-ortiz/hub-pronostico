from datetime import datetime, time, timedelta
from typing import Any, Dict
from zoneinfo import ZoneInfo

from app.config import DEFAULT_TZ
from app.providers.base import HOUR, UTC, densify, empty_point
from app.ventusky_service import VentuskyService


async def fetch(lat: float, lon: float) -> Dict[str, Any]:
    svc = VentuskyService(lat, lon)
    await svc.load_forecast()
    note = svc.note or {}
    tz_name = note.get("zona_horaria") or DEFAULT_TZ
    tz = ZoneInfo(tz_name)

    # 1) Días siguientes (JSON data-forecast, cada 3h). sr en H = acumulado de (H-3h, H];
    #    rp = -1 significa "sin dato" (Ventusky solo publica probabilidad ~3-4 días).
    anchors, precip, prob = [], {}, {}
    for dia in svc.organized_days or []:
        if not dia.get("fecha"):
            continue
        fecha = datetime.strptime(dia["fecha"], "%d/%m/%Y").date()
        for h in dia["horarios"]:
            t = datetime.combine(fecha, time(int(h["h"][:2])), tz).astimezone(UTC)
            anchors.append((t, {"td": h["td"], "vsd": h["vsd"], "vg": h["vg"], "vd": h["vd45"]}))
            for k in range(3):
                if h["sr"] is not None:
                    precip[t - k * HOUR] = h["sr"] / 3
                if h["rp"] is not None and h["rp"] >= 0:
                    prob[t - k * HOUR] = h["rp"]

    series = densify(anchors)
    for t in set(series) | set(precip):
        p = series.setdefault(t, empty_point())
        p["sr"] = precip.get(t)
        p["rp"] = prob.get(t)

    # 2) Próximas ~33h (tabla HTML, hora a hora): tiene prioridad sobre el JSON.
    #    Las horas no traen fecha; se avanza de día cuando la hora "retrocede".
    if note.get("fecha_hora"):
        ahora = datetime.fromisoformat(note["fecha_hora"]).replace(tzinfo=tz)
    else:
        ahora = datetime.now(tz)
    fecha, prev = ahora.date(), ahora.hour
    for row in svc.next_24h or []:
        if not row.get("hora"):
            continue
        hh = int(row["hora"][:2])
        if hh < prev:
            fecha += timedelta(days=1)
        prev = hh
        t = datetime.combine(fecha, time(hh), tz).astimezone(UTC)
        series[t] = {
            "td": row["temperatura_c"],
            "sr": row["precipitacion_mm"],
            "rp": row["probabilidad_precipitacion"],
            "vsd": row["velocidad_viento_kmh"],
            "vg": row["rafaga_kmh"],
            "vd": row["direccion_grados"],
        }

    return {
        "series": {"ventusky": series},
        "tz": tz_name,
        "meta": {"altitud_m": note.get("altitud_m")},
    }
