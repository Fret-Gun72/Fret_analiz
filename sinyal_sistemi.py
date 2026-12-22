import os, io, json, time, asyncio, datetime as dt
import requests
import pandas as pd

TODAY = dt.date.today().isoformat()
HIST = "sinyal_gecmisi.csv"
UA = {"User-Agent": "Mozilla/5.0 fret-analiz"}
row = {"tarih": TODAY}
notes = []

SEHIRLER = {
    "sanghay": (31.23, 121.47), "guangzhou": (23.13, 113.26),
    "rotterdam": (51.92, 4.48), "houston": (29.76, -95.37),
    "mumbai": (19.08, 72.88),
}
KUTULAR = {
    "bogaz": [[40.95, 28.95], [41.25, 29.2]],
    "hormuz": [[25.8, 55.8], [26.9, 57.0]],
    "suez": [[29.8, 32.2], [31.4, 32.7]],
    "singapur": [[1.1, 103.5], [1.5, 104.2]],
    "rotterdam": [[51.8, 3.9], [52.1, 4.6]],
}
GDELT_SORGULAR = {
    "gdelt_nakliye": "shipping disruption",
    "gdelt_enerji": "oil supply",
    "gdelt_catisma": "sanctions",
}
FRED = {"fred_brent": "DCOILBRENTEU", "fred_dgs10": "DGS10",
        "fred_dolar_endeks": "DTWEXBGS"}


def retry(fn, n=3, bekle=6):
    son = None
    for i in range(n):
        try:
            return fn()
        except Exception as e:
            son = e
            time.sleep(bekle * (i + 1))
    raise son


def safe(name, fn):
    try:
        row[name] = retry(fn)
    except Exception as e:
        row[name] = None
        notes.append(f"{name}: {type(e).__name__}: {str(e)[:90]}")


def gdelt(q):
    def f():
        r = requests.get(
            "https://api.gdeltproject.org/api/v2/doc/doc",
            params={"query": q, "mode": "timelinevol",
                    "format": "json", "timespan": "7d"},
            headers=UA, timeout=60)
        data = r.json()["timeline"][0]["data"]
        v = [d["value"] for d in data][-24:]
        return round(sum(v) / len(v), 4)
    return f


def no2(lat, lon):
    def f():
        r = requests.get(
            "https://air-quality-api.open-meteo.com/v1/air-quality",
            params={"latitude": lat, "longitude": lon,
                    "hourly": "nitrogen_dioxide", "past_days": 3,
                    "forecast_days": 1}, timeout=60)
        v = [x for x in r.json()["hourly"]["nitrogen_dioxide"]
             if x is not None][-24:]
        return round(sum(v) / len(v), 2)
    return f


def fred(sid):
    def f():
        r = requests.get("https://fred.stlouisfed.org/graph/fredgraph.csv",
                         params={"id": sid}, headers=UA, timeout=90)
        df = pd.read_csv(io.StringIO(r.text))
        s = pd.to_numeric(df.iloc[:, 1], errors="coerce").dropna()
        return float(s.iloc[-1])
    return f


async def ais_run(key, sure=45):
    import websockets
    ids = {k: set() for k in KUTULAR}
    async with websockets.connect("wss://stream.aisstream.io/v0/stream") as ws:
        await ws.send(json.dumps({
            "APIKey": key,
            "BoundingBoxes": list(KUTULAR.values()),
            "FilterMessageTypes": ["PositionReport"]}))
        loop = asyncio.get_event_loop()
        end = loop.time() + sure
        while loop.time() < end:
            try:
                m = await asyncio.wait_for(ws.recv(), timeout=5)
            except asyncio.TimeoutError:
                continue
            d = json.loads(m)
            md = d.get("MetaData", {})
            mm, la, lo = md.get("MMSI"), md.get("latitude"), md.get("longitude")
            if mm is None or la is None or lo is None:
                continue
            for k, ((a, b), (c, e)) in KUTULAR.items() and \
                    [(k, v) for k, v in KUTULAR.items()]:
                if a <= la <= c and b <= lo <= e:
                    ids[k].add(mm)
    return {k: len(v) for k, v in ids.items()}


for k, q in GDELT_SORGULAR.items():
    safe(k, gdelt(q))
    time.sleep(6)
for s, (la, lo) in SEHIRLER.items():
    safe(f"no2_{s}", no2(la, lo))
for k, sid in FRED.items():
    safe(k, fred(sid))

key = os.environ.get("AISSTREAM_KEY", "")
if key:
    try:
        sonuc = retry(lambda: asyncio.run(ais_run(key)), n=2, bekle=5)
        for k, v in sonuc.items():
            row[f"gemi_{k}"] = v
    except Exception as e:
        notes.append(f"ais: {type(e).__name__}: {str(e)[:90]}")
else:
    notes.append("ais: AISSTREAM_KEY yok")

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
            notes.append(f"{k}: {type(e).__name__}: {str(e)[:80]}")
except Exception as e:
    notes.append(f"yfinance: {e}")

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

print("\nSinyaller (bugun | z-skoru)")
sig = [c for c in h.columns if c != "tarih" and c not in prices]
for c in sig:
    v = row.get(c)
    if v is None or pd.isna(v):
        print(f"  {c:20s} veri yok")
        continue
    s = pd.to_numeric(h[c], errors="coerce").dropna()
    if len(s) >= 10 and s.std() > 0:
        z = round((v - s.mean()) / s.std(), 2)
        isaret = " <-- DIKKAT" if abs(z) >= 2 else ""
        print(f"  {c:20s} {v} | z={z}{isaret}")
    else:
        print(f"  {c:20s} {v} | {len(s)}/10 gun")
print(f"\nBiriken gun sayisi: {len(h)}")
if notes:
    print("\nUyarilar:")
    for n in notes:
        print("  -", n)
