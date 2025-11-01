# backend/app.py
import os, time, re
from pathlib import Path
from typing import Dict, Tuple, Any

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

# --- Load .env next to this file (works no matter where uvicorn is started) ---
dotenv_path = Path(__file__).with_name(".env")
if dotenv_path.exists():
    load_dotenv(dotenv_path=dotenv_path)

def _sanitize_key(raw: str | None) -> str:
    """Trim spaces, strip wrapping quotes, remove BOM/newlines, and collapse hidden whitespace."""
    if not raw:
        return ""
    s = raw.replace("\ufeff", "").strip()           # strip BOM + outer spaces
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        s = s[1:-1].strip()                          # strip surrounding quotes
    s = s.replace("\r", "").replace("\n", "").strip()# strip any embedded newlines
    return s

def _load_api_key() -> str:
    # Accept both common env names
    key = _sanitize_key(os.getenv("OPENWEATHER_API_KEY") or os.getenv("OPENWEATHERMAP_API_KEY"))
    # Validate: OpenWeather keys are hex-ish/alphnum strings (length ~ 30–64)
    if key:
        if not re.fullmatch(r"[A-Za-z0-9]{20,64}", key):
            raise RuntimeError("OPENWEATHER_API_KEY loaded but looks malformed (unexpected characters/length). "
                               "Edit backend/.env and paste the key without quotes or spaces.")
    return key

API_KEY = _load_api_key()

app = FastAPI(title="weather-ish", version="0.5")

# CORS for local dev
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*"],
)

# Tiny in-memory cache
_CACHE: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}
CACHE_TTL = 120

def _cache_get(key):
    ent = _CACHE.get(key)
    if not ent:
        return None
    exp, data = ent
    if time.time() > exp:
        _CACHE.pop(key, None)
        return None
    return data

def _cache_set(key, data, ttl=CACHE_TTL):
    _CACHE[key] = (time.time() + ttl, data)

# ---- Provider calls ---------------------------------------------------------

async def _ow_get(client: httpx.AsyncClient, url: str, params: dict) -> dict:
    """Call OpenWeather and return JSON, raising HTTPException with upstream body on error."""
    r = await client.get(url, params=params)
    if r.status_code >= 400:
        body = r.text
        # mask the key if it somehow appears
        if params.get("appid"):
            body = body.replace(params["appid"], "***")
        raise HTTPException(status_code=r.status_code, detail=body)
    return r.json()

async def _fetch_weather_and_forecast(city: str, units: str) -> Dict[str, Any]:
    if not API_KEY:
        raise HTTPException(status_code=500, detail="OPENWEATHER_API_KEY missing on server")
    CURRENT = "https://api.openweathermap.org/data/2.5/weather"
    FORECAST = "https://api.openweathermap.org/data/2.5/forecast"
    params = {"q": city, "appid": API_KEY, "units": units}

    # Safe debug: show only length of key to prove it's present
    print("[debug] provider params:", {"q": city, "appid_len": len(params["appid"]), "units": units})

    async with httpx.AsyncClient(timeout=8.0) as client:
        cur = await _ow_get(client, CURRENT, params=params)
        fc  = await _ow_get(client, FORECAST, params={**params, "cnt": 12})
    return {"current": cur, "forecast": fc}

# ---- API endpoints ----------------------------------------------------------

@app.get("/api/weather")
async def get_weather(
    city: str = Query(..., min_length=1, description="City like 'San Diego' or 'Paris, FR'"),
    units: str = Query("imperial", pattern="^(imperial|metric)$"),
    nocache: bool = Query(False, description="Bypass server cache"),
):
    c = (city or "").strip()
    if not c:
        raise HTTPException(status_code=400, detail="city cannot be empty")

    key = (c.lower(), units)
    if not nocache:
        cached = _cache_get(key)
        if cached:
            return cached

    raw = await _fetch_weather_and_forecast(c, units)
    cur = raw.get("current", {})
    fc  = raw.get("forecast", {})

    try:
        w0 = (cur.get("weather") or [{}])[0] or {}
        main   = cur.get("main") or {}
        wind   = cur.get("wind") or {}
        sys    = cur.get("sys") or {}
        clouds = cur.get("clouds") or {}

        normalized = {
            "current": {
                "city": cur.get("name", c),
                "country": sys.get("country"),
                "temp": main.get("temp"),
                "feels_like": main.get("feels_like"),
                "description": (w0.get("description") or "").title(),
                "main": w0.get("main"),
                "id": w0.get("id"),
                "humidity": main.get("humidity"),
                "wind_speed": wind.get("speed"),
                "icon": w0.get("icon"),
                "clouds": clouds.get("all"),
                "visibility": cur.get("visibility"),
                "dt": cur.get("dt"),
                "sunrise": sys.get("sunrise"),
                "sunset": sys.get("sunset"),
            },
            "forecast": [
                {
                    "dt": it.get("dt"),
                    "temp": (it.get("main") or {}).get("temp"),
                    "description": ((it.get("weather") or [{}])[0].get("description") or "").title(),
                    "clouds": (it.get("clouds") or {}).get("all"),
                    "id": (it.get("weather") or [{}])[0].get("id"),
                }
                for it in (fc.get("list") or [])
            ],
            "units": units,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"unexpected provider format: {e!r}")

    _cache_set(key, normalized)
    return normalized

# ---- Safe debug endpoints ---------------------------------------------------

@app.get("/api/debug/key")
def debug_key():
    k = API_KEY
    l = len(k or "")
    if l >= 8:
        sample = k[:4] + "..." + k[-4:]
    elif l > 0:
        sample = f"{k[0]}...({l} chars)"
    else:
        sample = "MISSING"
    return {"env_len": l, "env_sample": sample}

@app.get("/api/health/openweather")
async def health_openweather():
    """Quick smoke test to confirm the key works (queries a fixed city)."""
    if not API_KEY:
        raise HTTPException(status_code=500, detail="OPENWEATHER_API_KEY missing on server")
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            r = await client.get(
                "https://api.openweathermap.org/data/2.5/weather",
                params={"q": "London", "appid": API_KEY, "units": "metric"},
            )
            ok = r.status_code
            body = r.text
            # mask key if it appears
            body = body.replace(API_KEY, "***")
            return {"status": ok, "body": body[:300]}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"upstream error: {e!r}")
