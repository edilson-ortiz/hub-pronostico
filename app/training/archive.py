"""
Archivador de pronósticos para entrenar/calibrar el consenso.

Ventusky y MET Norway no publican pronósticos pasados: si no se guardan hoy,
no habrá con qué medir su error. Cada ejecución guarda, para cada punto de
points.json, la serie horaria de cada fuente y del consenso tal como estaba
en ese momento (con su anticipación en horas).

Uso:
  python -m app.training.archive           # una pasada
  python -m app.training.archive --loop    # cada ARCHIVE_EVERY_HOURS (default 6)
"""
import argparse
import asyncio
import json
import logging
import os
import sqlite3
import time
from datetime import datetime
from pathlib import Path

from app.config import WEIGHTS
from app.ensemble import combine, fetch_all
from app.providers.base import HOUR, UTC, floor_hour

logger = logging.getLogger("archive")

DB_PATH = Path(os.getenv("TRAINING_DB", "data/training.db"))
POINTS_PATH = Path(os.getenv("TRAINING_POINTS", Path(__file__).parent / "points.json"))
EVERY_HOURS = float(os.getenv("ARCHIVE_EVERY_HOURS", "6"))
VARS = ("td", "sr", "rp", "vsd", "vg", "vd")

SCHEMA = """
CREATE TABLE IF NOT EXISTS forecasts (
    run_time   TEXT NOT NULL,   -- hora UTC en que se consultó
    point_id   TEXT NOT NULL,
    source     TEXT NOT NULL,   -- ventusky, ecmwf, gfs, icon, metno, consenso
    valid_time TEXT NOT NULL,   -- hora UTC pronosticada (fin del intervalo)
    lead_hours INTEGER NOT NULL,
    td REAL, sr REAL, rp REAL, vsd REAL, vg REAL, vd REAL,
    PRIMARY KEY (run_time, point_id, source, valid_time)
);
CREATE INDEX IF NOT EXISTS ix_fc_valid ON forecasts (point_id, valid_time, source);
"""


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.executescript(SCHEMA)
    return con


async def archive_point(con: sqlite3.Connection, point: dict, run_time: datetime) -> int:
    series, _, estado, _ = await fetch_all(point["lat"], point["lon"])
    start = run_time + HOUR
    consenso = combine(series, WEIGHTS, start, start + 10 * 24 * HOUR)

    rows = []
    for source, ser in series.items():
        for t, p in ser.items():
            if t >= start:
                rows.append((source, t, p))
    rows += [("consenso", h["t"], h) for h in consenso]

    con.executemany(
        f"INSERT OR REPLACE INTO forecasts VALUES (?,?,?,?,?,{','.join('?' * len(VARS))})",
        [
            (run_time.isoformat(), point["id"], source, t.isoformat(), int((t - run_time) / HOUR),
             *(p.get(v) for v in VARS))
            for source, t, p in rows
        ],
    )
    con.commit()
    fallas = [n for n, e in estado.items() if not e["ok"]]
    if fallas:
        logger.warning("%s: fuentes caídas %s", point["id"], fallas)
    return len(rows)


async def run_once() -> None:
    points = json.loads(POINTS_PATH.read_text(encoding="utf-8"))
    run_time = floor_hour(datetime.now(UTC))
    con = connect()
    try:
        for point in points:
            try:
                n = await archive_point(con, point, run_time)
                logger.info("%s: %d filas", point["id"], n)
            except Exception as e:
                logger.error("%s: falló %r", point["id"], e)
            await asyncio.sleep(2)  # no saturar a Ventusky
    finally:
        con.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--loop", action="store_true")
    args = parser.parse_args()
    while True:
        asyncio.run(run_once())
        if not args.loop:
            break
        time.sleep(EVERY_HOURS * 3600)


if __name__ == "__main__":
    main()
