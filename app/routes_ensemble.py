from fastapi import APIRouter, HTTPException, Query

from app.ensemble import EnsembleError, EnsembleForecast, build_ensemble, compare, per_source_daily

router = APIRouter(prefix="/ensemble", tags=["ensemble"])

Lat = Query(..., description="Latitud", example=-17.783, ge=-90, le=90)
Lon = Query(..., description="Longitud", example=-63.182, ge=-180, le=180)


async def _build(lat: float, lon: float) -> EnsembleForecast:
    try:
        return await build_ensemble(lat, lon)
    except EnsembleError as e:
        raise HTTPException(status_code=502, detail=str(e))


def _envelope(fc: EnsembleForecast, **data):
    return {"location": fc.location, "fuentes": fc.fuentes, **data}


@router.get("/hourly")
async def ensemble_hourly(
    lat: float = Lat,
    lon: float = Lon,
    paso: int = Query(3, description="1 = hora a hora; 3 = cada 3h como /forecast/hourly"),
):
    """Pronóstico de consenso por hora (hoy hora a hora, siguientes días cada 3h)."""
    if paso not in (1, 3):
        raise HTTPException(status_code=422, detail="paso debe ser 1 o 3")
    fc = await _build(lat, lon)
    return _envelope(fc, data=fc.hourly(paso))


@router.get("/daily")
async def ensemble_daily(lat: float = Lat, lon: float = Lon):
    """Resumen diario de consenso: min/max, lluvia (y rango entre fuentes), prob., viento, confianza."""
    fc = await _build(lat, lon)
    return _envelope(fc, data=fc.daily())


@router.get("/tramos")
async def ensemble_tramos(lat: float = Lat, lon: float = Lon):
    """Consenso por tramos: madrugada, mañana, tarde, noche."""
    fc = await _build(lat, lon)
    return _envelope(fc, data=fc.tramos())


@router.get("/next24h")
async def ensemble_next_24h(lat: float = Lat, lon: float = Lon):
    """Consenso hora a hora para las próximas 24 horas."""
    fc = await _build(lat, lon)
    return _envelope(fc, data=fc.next_24h())


@router.get("/daytramo")
async def ensemble_daytramo(lat: float = Lat, lon: float = Lon):
    """Consenso por día y por tramos en una sola respuesta."""
    fc = await _build(lat, lon)
    return _envelope(fc, daily=fc.daily(), tramo=fc.tramos())


@router.get("/fuentes")
async def ensemble_fuentes(lat: float = Lat, lon: float = Lon):
    """Resumen diario de cada fuente por separado (para comparar y ajustar pesos)."""
    try:
        return await per_source_daily(lat, lon)
    except EnsembleError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.get("/comparar")
async def ensemble_comparar(lat: float = Lat, lon: float = Lon):
    """Series horarias de cada fuente y del consenso alineadas (para el panel /ui)."""
    try:
        return await compare(lat, lon)
    except EnsembleError as e:
        raise HTTPException(status_code=502, detail=str(e))
