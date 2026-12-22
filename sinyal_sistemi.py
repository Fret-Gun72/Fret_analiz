import os, io, json, asyncio, datetime as dt
import requests
import pandas as pd

TODAY = dt.date.today().isoformat()
HIST = "sinyal_gecmisi.csv"
UA = {"User-Agent": "Mozilla/5.0 fret-analiz"}
row = {"tarih": TODAY}
notes = []


def safe(name, fn):
    try:
        v = fn()
        row[name] = v
    except Exception as e:
        row[name] = None
        notes.append(f"{name}: HATA {type(e).__name__}: {str(e)[:120]}")


def gdelt():
    r = requests.get(
        "https://api.gdeltproject.org/api/v2/doc/doc",
        params={"query": "shipping disruption", "mode": "timelinevol",
                "format": "json", "timespan": "7d"},
        headers=UA, timeout=40)
    data = r.json()["timeline"][0]["data"]
    vals = [d["value"] for d in data]
    return round(sum(vals[-24:]) / max(len(vals[-24:]), 1), 4)


def no2():
    r = requests.get(
        "https://air-quality-api.open-meteo.com/v1/air-quality",
        params={"latitude": 31.23, "longitude": 121.47,
                "hourly": "nitrogen_dioxide", "past_days": 3,
                "forecast_days": 1},
        timeout=40)
    v = [x for x in r.json()["hourly"]["nitrogen_dioxide"] if x is not None]
    return round(sum(v[-24:]) / len(v[-24:]), 2)


def fred(series):
    def f():
        r = requests.get("https://fred.stlouisfed.org/graph/fredgraph.csv",
                         params={"id": series}, headers=UA, timeout=40)
        df = pd.read_csv(io.StringIO(r.text))
        s = pd.to_numeric(df.iloc[:, 1], errors="coerce").dropna()
        return float(s.iloc[-1])
    return f


async def ais_run(key):
    import websockets
    ids = set()
    async with websockets.connect("wss://stream.aisstream.io/v0/stream") as ws:
        await ws.send(json.dumps({
            "APIKey": key,
            "BoundingBoxes": [[[40.95, 28.95], [41.25, 29.2]]],
            "FilterMessageTypes": ["PositionReport"]}))
        end = asyncio.get_event_loop().time() + 25
        while asyncio.get_event_loop().time() < end:
            try:
                m = await asyncio.wait_for(ws.recv(), timeout=5)
            except asyncio.TimeoutError:
                continue
            d = json.loads(m)
            mm = d.get("MetaData", {}).get("MMSI")
            if mm:
                ids.add(mm)
    return len(ids)


def ais():
    key = os.environ.get("AISSTREAM_KEY", "")
    if not key:
        raise RuntimeError("AISSTREAM_KEY yok")
    return asyncio.run(ais_run(key))


safe("gdelt_gemi", gdelt)
safe("no2_sanghay", no2)
safe("fred_brent", fred("DCOILBRENTEU"))
safe("fred_dgs10", fred("DGS10"))
safe("ais_bogaz_gemi", ais)

prices = {"altin": "GC=F", "eurusd": "EURUSD=X",
          "dxy": "DX-Y.NYB", "usdtry": "USDTRY=X"}
pch = {}
try:
    import yfinance as yf
    for k, t in prices.items():
        try:
            s = yf.download(t, period="1mo", progress=False,
                            auto_adjust=True)["Close"].squeeze().dropna()
            row[k] = round(float(s.iloc[-1]), 4)
            pch[k] = (round(float(s.iloc[-1] / s.iloc[-2] - 1) * 100, 2),
                      round(float(s.iloc[-1] / s.iloc[-6] - 1) * 100, 2))
        except Exception as e:
            row[k] = None
            notes.append(f"{k}: HATA {type(e).__name__}: {str(e)[:100]}")
except Exception as e:
    notes.append(f"yfinance: HATA {e}")

if os.path.exists(HIST):
    h = pd.read_csv(HIST)
    h = h[h["tarih"] != TODAY]
    h = pd.concat([h, pd.DataFrame([row])], ignore_index=True)
else:
    h = pd.DataFrame([row])
h.to_csv(HIST, index=False)

print(f"SINYAL RAPORU - {TODAY}")
print("Arastirma amaclidir, yatirim tavsiyesi degildir.\n")
print("Fiyatlar (son | 1g % | 5g %)")
for k in prices:
    if k in pch:
        print(f"  {k:8s} {row[k]} | {pch[k][0]:+} | {pch[k][1]:+}")
    else:
        print(f"  {k:8s} veri yok")
print("\nSinyaller (bugun | gecmis ortalamasina gore z)")
sig = ["gdelt_gemi", "no2_sanghay", "fred_brent", "fred_dgs10", "ais_bogaz_gemi"]
for c in sig:
    v = row.get(c)
    if v is None:
        print(f"  {c:16s} veri yok")
        continue
    s = pd.to_numeric(h[c], errors="coerce").dropna()
    if len(s) >= 10 and s.std() > 0:
        z = round((v - s.mean()) / s.std(), 2)
        print(f"  {c:16s} {v} | z={z}")
    else:
        print(f"  {c:16s} {v} | z icin {len(s)}/10 gun")
print(f"\nBiriken gun sayisi: {len(h)}")
if notes:
    print("\nUyarilar:")
    for n in notes:
        print("  -", n)
