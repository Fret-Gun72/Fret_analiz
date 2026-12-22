import io
import os
import time
import datetime as dt

import pandas as pd
import requests

TODAY = dt.date.today().isoformat()
HIST = "sinyal_gecmisi.csv"
UA = {"User-Agent": "Mozilla/5.0 fret-analiz"}

SEHIRLER = {
    "sanghay": (31.23, 121.47),
    "guangzhou": (23.13, 113.26),
    "rotterdam": (51.92, 4.48),
    "houston": (29.76, -95.37),
    "mumbai": (19.08, 72.88),
}
GDELT_SORGULAR = {
    "gdelt_nakliye": "shipping disruption",
    "gdelt_enerji": "oil supply",
    "gdelt_catisma": "sanctions",
}
FRED = {
    "fred_brent": "DCOILBRENTEU",
    "fred_dgs10": "DGS10",
    "fred_dolar_endeks": "DTWEXBGS",
}
FRED_YEDEK = {
    "fred_brent": "BZ=F",
    "fred_dgs10": "^TNX",
}
FIYATLAR = {
    "altin": "GC=F",
    "eurusd": "EURUSD=X",
    "dxy": "DX-Y.NYB",
    "usdtry": "USDTRY=X",
}

row = {"tarih": TODAY}
notes = []
pch = {}


def retry(fn, n=3, bekle=6):
    son = None
    for i in range(n):
        try:
            return fn()
        except Exception as e:
            son = e
            if i < n - 1:
                time.sleep(bekle * (i + 1))
    raise son


def safe(name, fn):
    try:
        row[name] = retry(fn)
    except Exception as e:
        row[name] = None
        notes.append(f"{name}: {type(e).__name__}: {str(e)[:90]}")


def ortalama(v, ad):
    if not v:
        raise ValueError(f"{ad}: bos veri")
    return round(sum(v) / len(v), 4)


def gdelt(q):
    def f():
        r = requests.get(
            "https://api.gdeltproject.org/api/v2/doc/doc",
            params={"query": q, "mode": "timelinevol",
                    "format": "json", "timespan": "7d"},
            headers=UA, timeout=60)
        if r.status_code == 429:
            time.sleep(15)
            raise RuntimeError("429 limit")
        r.raise_for_status()
        txt = r.text.strip()
        if not txt.startswith("{"):
            raise ValueError(f"JSON degil: {txt[:60]!r}")
        tl = r.json().get("timeline") or []
        if not tl:
            raise ValueError("timeline bos")
        v = [d["value"] for d in tl[0]["data"]][-24:]
        return ortalama(v, "gdelt")
    return f


def no2(lat, lon):
    def f():
        r = requests.get(
            "https://air-quality-api.open-meteo.com/v1/air-quality",
            params={"latitude": lat, "longitude": lon,
                    "hourly": "nitrogen_dioxide",
                    "past_days": 3, "forecast_days": 1},
            headers=UA, timeout=60)
        r.raise_for_status()
        v = [x for x in r.json()["hourly"]["nitrogen_dioxide"]
             if x is not None][-24:]
        return round(ortalama(v, "no2"), 2)
    return f


def yf_son(ticker):
    import yfinance as yf
    s = yf.download(ticker, period="1mo", progress=False,
                    auto_adjust=True)["Close"].squeeze().dropna()
    if s.empty:
        raise ValueError(f"{ticker} bos")
    return float(s.iloc[-1])


def fred(sid, ad):
    def f():
        try:
            r = requests.get(
                "https://fred.stlouisfed.org/graph/fredgraph.csv",
                params={"id": sid}, headers=UA, timeout=(15, 45))
            r.raise_for_status()
            df = pd.read_csv(io.StringIO(r.text))
            s = pd.to_numeric(df.iloc[:, 1], errors="coerce").dropna()
            if s.empty:
                raise ValueError("FRED bos seri")
            return float(s.iloc[-1])
        except Exception as e:
            yedek = FRED_YEDEK.get(ad)
            if not yedek:
                raise
            v = yf_son(yedek)
            notes.append(f"{ad}: FRED yok ({type(e).__name__}), yfinance {yedek} kullanildi")
            return v
    return f


def fiyatlari_al():
    import yfinance as yf
    for k, t in FIYATLAR.items():
        try:
            s = yf.download(t, period="1mo", progress=False,
                            auto_adjust=True)["Close"].squeeze().dropna()
            if len(s) < 6:
                raise ValueError("yetersiz veri")
            row[k] = round(float(s.iloc[-1]), 4)
            pch[k] = (round(float(s.iloc[-1] / s.iloc[-2] - 1) * 100, 2),
                      round(float(s.iloc[-1] / s.iloc[-6] - 1) * 100, 2))
        except Exception as e:
            row[k] = None
            notes.append(f"{k}: {type(e).__name__}: {str(e)[:80]}")


def gecmisi_guncelle():
    yeni = pd.DataFrame([row])
    if os.path.exists(HIST):
        h = pd.read_csv(HIST)
        h = h[h["tarih"] != TODAY]
        h = pd.concat([h, yeni], ignore_index=True)
    else:
        h = yeni
    h.to_csv(HIST, index=False)
    return h


def rapor(h):
    print(f"SINYAL RAPORU - {TODAY}")
    print("Arastirma amaclidir, yatirim tavsiyesi degildir.\n")
    print("Fiyatlar (son | 1g % | 5g %)")
    for k in FIYATLAR:
        if k in pch:
            print(f"  {k:8s} {row[k]} | {pch[k][0]:+} | {pch[k][1]:+}")
        else:
            print(f"  {k:8s} veri yok")

    print("\nSinyaller (bugun | z-skoru)")
    sinyaller = [c for c in row if c != "tarih" and c not in FIYATLAR]
    for c in sinyaller:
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


def main():
    for k, q in GDELT_SORGULAR.items():
        safe(k, gdelt(q))
        time.sleep(6)
    for s, (la, lo) in SEHIRLER.items():
        safe(f"no2_{s}", no2(la, lo))
    for k, sid in FRED.items():
        safe(k, fred(sid, k))
    try:
        fiyatlari_al()
    except Exception as e:
        notes.append(f"yfinance: {e}")
    rapor(gecmisi_guncelle())


main()
