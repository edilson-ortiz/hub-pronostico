import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from app.providers import open_meteo
from app.routes import router
from app.routes_alt import foreca_router, todas_router, windy_router
from app.routes_ensemble import router as ensemble_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # En segundo plano: no bloquea el arranque de la API
    warmup = asyncio.create_task(open_meteo.warmup())
    yield
    warmup.cancel()


app = FastAPI(
    title="Ventusky Forecast API",
    description="API de pronóstico meteorológico basada en Ventusky y consenso multi-fuente.",
    version="1.1.0",
    lifespan=lifespan,
)

app.include_router(router)
app.include_router(windy_router)
app.include_router(foreca_router)
app.include_router(todas_router)
app.include_router(ensemble_router)
# Panel para comparar fuentes vs consenso
app.mount("/ui", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="ui")


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse("/ui/")


@app.get("/health")
async def health():
    return {"status": "ok"}
