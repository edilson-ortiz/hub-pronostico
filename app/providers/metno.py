from datetime import datetime
from typing import Any, Dict

import httpx

from app.config import HTTP_TIMEOUT, METNO_USER_AGENT
from app.providers.base import HOUR, densify, empty_point

URL = "https://api.met.no/weatherapi/locationforecast/2.0/complete"


async def fetch(lat: float, lon: float) -> Dict[str, Any]:
    # MET Norway pide máximo 4 decimales en las coordenadas
    params = {"lat": round(lat, 4), "lon": round(lon, 4)}
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, headers={"User-Agent": METNO_USER_AGENT}) as client:
        r = await client.get(URL, params=params)
        r.raise_for_status()
        data = r.json()

    anchors, precip = [], {}
    for entry in data["properties"]["timeseries"]:
        t = datetime.fromisoformat(entry["time"])
        d = entry["data"]
        inst = d["instant"]["details"]
        ws = inst.get("wind_speed")
        gust = inst.get("wind_speed_of_gust")
        anchors.append((t, {
            "td": inst.get("air_temperature"),
            "vsd": ws * 3.6 if ws is not None else None,
            "vg": gust * 3.6 if gust is not None else None,
            "vd": inst.get("wind_from_direction"),
        }))

        # next_N_hours en t = lluvia entre t y t+N; se guarda al final de cada hora.
        # Primero vienen pasos de 1h y luego de 6h: el de 6h se reparte sin pisar lo horario.
        n1 = (d.get("next_1_hours") or {}).get("details", {})
        n6 = (d.get("next_6_hours") or {}).get("details", {})
        if "precipitation_amount" in n1:
            precip[t + HOUR] = n1["precipitation_amount"]
        elif "precipitation_amount" in n6:
            for k in range(1, 7):
                precip.setdefault(t + k * HOUR, n6["precipitation_amount"] / 6)

    series = densify(anchors)
    for t, amount in precip.items():
        series.setdefault(t, empty_point())["sr"] = amount

    return {"series": {"metno": series}, "tz": None}
