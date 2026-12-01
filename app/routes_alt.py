"""
/windy/* y /foreca/*: mismos endpoints, parámetros y respuestas que /forecast/* (Ventusky).
Sirven de respaldo directo: basta cambiar el prefijo de la URL en la aplicación.

  /forecast/hourly?lat=..&lon=..   ->   /windy/hourly?lat=..&lon=..   o   /foreca/hourly?lat=..&lon=..
"""
import asyncio
from typing import Any, Callable, Dict, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from app.foreca_service import ForecaService
from app.promedio import promediar
from app.ventusky_service import VentuskyService
from app.windy_service import WindyService


def _crear_router(prefix: str, tag: str, crear: Callable[..., Any], extra: Callable[..., Dict[str, Any]]) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=[tag])

    async def _build_service(lat: float, lon: float, opciones: Dict[str, Any]):
        svc = crear(lat, lon, **opciones)
        try:
            await svc.load_forecast()
        except Exception as e:
            raise HTTPException(status_code=502, detail=str(e))
        return svc

    @router.get("/hourly")
    async def forecast_hourly(
        lat: float = Query(..., description="Latitud", example=-17.783),
        lon: float = Query(..., description="Longitud", example=-63.182),
        opciones: Dict[str, Any] = Depends(extra),
    ):
        """Pronóstico hora a hora (8 horarios por día). Mismo formato que /forecast/hourly."""
        svc = await _build_service(lat, lon, opciones)
        return {"location": svc.note, "data": svc.get_forecast_hourly()}

    @router.get("/daily")
    async def forecast_daily(
        lat: float = Query(..., description="Latitud", example=-17.783),
        lon: float = Query(..., description="Longitud", example=-63.182),
        opciones: Dict[str, Any] = Depends(extra),
    ):
        """Resumen diario: min/max temperatura, lluvia, viento. Mismo formato que /forecast/daily."""
        svc = await _build_service(lat, lon, opciones)
        return {"location": svc.note, "data": svc.get_forecast_daily()}

    @router.get("/tramos")
    async def forecast_tramos(
        lat: float = Query(..., description="Latitud", example=-17.783),
        lon: float = Query(..., description="Longitud", example=-63.182),
        opciones: Dict[str, Any] = Depends(extra),
    ):
        """Pronóstico por tramos: madrugada, mañana, tarde, noche. Mismo formato que /forecast/tramos."""
        svc = await _build_service(lat, lon, opciones)
        return {"location": svc.note, "data": svc.get_forecast_by_tramos()}

    @router.get("/next24h")
    async def forecast_next_24h(
        lat: float = Query(..., description="Latitud", example=-17.783),
        lon: float = Query(..., description="Longitud", example=-63.182),
        opciones: Dict[str, Any] = Depends(extra),
    ):
        """Próximas 24 horas hora a hora. Mismo formato que /forecast/next24h."""
        svc = await _build_service(lat, lon, opciones)
        return {"location": svc.note, "data": svc.get_forecast_next_24h()}

    @router.get("/daytramo")
    async def forecast_daytramo(
        lat: float = Query(..., description="Latitud", example=-17.783),
        lon: float = Query(..., description="Longitud", example=-63.182),
        opciones: Dict[str, Any] = Depends(extra),
    ):
        """Días y tramos juntos. Mismo formato que /forecast/daytramo."""
        svc = await _build_service(lat, lon, opciones)
        return {
            "location": svc.note,
            "daily": svc.get_forecast_daily(),
            "tramo": svc.get_forecast_by_tramos(),
        }

    return router


def _opciones_windy(
    modelo: Literal["ecmwf", "gfs", "icon", "default"] = Query("ecmwf", description="Modelo de Windy (ecmwf es el que Windy muestra por defecto)"),
) -> Dict[str, Any]:
    return {"modelo": modelo}


def _sin_opciones() -> Dict[str, Any]:
    return {}


windy_router = _crear_router("/windy", "windy", WindyService, _opciones_windy)
foreca_router = _crear_router("/foreca", "foreca", ForecaService, _sin_opciones)


# ----------------------------------------------------------------------
# /todas/*: las 3 fuentes en una sola respuesta + su promedio.
# Cada bloque (promedio, ventusky, windy, foreca) tiene exactamente el formato
# de /forecast/<endpoint>; una fuente que falla viene en null y su error en "errores".
# ----------------------------------------------------------------------
VISTAS: Dict[str, Callable[[Any], Dict[str, Any]]] = {
    "hourly": lambda s: {"location": s.note, "data": s.get_forecast_hourly()},
    "daily": lambda s: {"location": s.note, "data": s.get_forecast_daily()},
    "tramos": lambda s: {"location": s.note, "data": s.get_forecast_by_tramos()},
    "next24h": lambda s: {"location": s.note, "data": s.get_forecast_next_24h()},
    "daytramo": lambda s: {
        "location": s.note,
        "daily": s.get_forecast_daily(),
        "tramo": s.get_forecast_by_tramos(),
    },
}

todas_router = APIRouter(prefix="/todas", tags=["todas"])


async def _cargar_todas(lat: float, lon: float, modelo: str):
    servicios = {
        "ventusky": VentuskyService(lat, lon),
        "windy": WindyService(lat, lon, modelo),
        "foreca": ForecaService(lat, lon),
    }
    resultados = await asyncio.gather(*(s.load_forecast() for s in servicios.values()), return_exceptions=True)
    ok, errores = {}, {}
    for (nombre, svc), res in zip(servicios.items(), resultados):
        if isinstance(res, Exception):
            errores[nombre] = str(res) or type(res).__name__
        else:
            ok[nombre] = svc
    if not ok:
        raise HTTPException(status_code=502, detail={"errores": errores})
    return ok, errores


def _registrar_todas(nombre: str, vista: Callable[[Any], Dict[str, Any]]) -> None:
    async def endpoint(
        lat: float = Query(..., description="Latitud", example=-17.783),
        lon: float = Query(..., description="Longitud", example=-63.182),
        opciones: Dict[str, Any] = Depends(_opciones_windy),
    ):
        ok, errores = await _cargar_todas(lat, lon, opciones["modelo"])
        prom = promediar(list(ok.values()), lat, lon)
        return {
            "fuentes": list(ok),
            "errores": errores,
            "promedio": vista(prom),
            **{f: (vista(ok[f]) if f in ok else None) for f in FUENTES},
        }

    endpoint.__doc__ = (
        f"Ventusky, Windy y Foreca en una sola respuesta, más su promedio. "
        f"Cada bloque tiene el mismo formato que /forecast/{nombre}."
    )
    todas_router.add_api_route(f"/{nombre}", endpoint, methods=["GET"], name=f"todas_{nombre}")


FUENTES = ("ventusky", "windy", "foreca")
for _nombre, _vista in VISTAS.items():
    _registrar_todas(_nombre, _vista)
