"""
Coklu sinyal -> altin / EURUSD / DXY / USDTRY olasiliksal tahmin iskeleti.
Kurulum: pip install requests pandas numpy yfinance scikit-learn websockets
Calistirma:
  python sinyal_sistemi.py --demo      # sentetik veriyle boru hattini test eder
  python sinyal_sistemi.py             # gercek veri (internet gerekir)
  python sinyal_sistemi.py --ais-topla # AIS sayaci (arka planda calistirilir)
Cikti kesin tahmin degil; olasilik + belirsizlik araligi + gecmis dogruluk uretir.
"""
import sys, os, io, json, asyncio, datetime as dt
import numpy as np, pandas as pd

HORIZON = 5
TARGETS = {"altin": "GC=F", "EURUSD": "EURUSD=X", "DXY": "DX-Y.NYB", "USDTRY": "USDTRY=X"}
SORGU = "(war OR conflict OR missile OR airstrike OR invasion)"
SEHIRLER = {"Hormuz_Bandar_Abbas": (27.18, 56.27), "Shanghai": (31.23, 121.47), "Istanbul": (41.01, 28.98)}
AIS_KUTU = [[[24.0, 54.0], [27.5, 60.0]]]  # Hurmuz civari [[lat,lon],[lat,lon]]
AIS_CSV = "ais_gunluk.csv"

def zskor(s, w=30):
    return (s - s.rolling(w, min_periods=10).mean()) / s.rolling(w, min_periods=10).std()

def gdelt(mode, timespan="3months"):
    import requests
    r = requests.get("https://api.gdeltproject.org/api/v2/doc/doc",
        params={"query": SORGU, "mode": mode, "timespan": timespan, "format": "json"}, timeout=60)
    d = pd.DataFrame(r.json()["timeline"][0]["data"])
    d["date"] = pd.to_datetime(d["date"], format="%Y%m%dT%H%M%SZ").dt.tz_localize(None)
    return d.set_index("date")["value"].resample("D").agg("sum" if "Vol" in mode else "mean")

def savas_sinyali():
    vol, tone = gdelt("TimelineVolRaw"), gdelt("TimelineTone")
    return pd.DataFrame({"haber_hacmi_z": zskor(vol), "haber_tonu_z": zskor(tone)})

def hava_kirliligi(gun=90):
    import requests
    out = {}
    for ad, (lat, lon) in SEHIRLER.items():
        r = requests.get("https://air-quality-api.open-meteo.com/v1/air-quality",
            params={"latitude": lat, "longitude": lon, "hourly": "nitrogen_dioxide",
                    "past_days": min(gun, 92), "forecast_days": 0}, timeout=60).json()
        s = pd.Series(r["hourly"]["nitrogen_dioxide"], index=pd.to_datetime(r["hourly"]["time"]))
        out[f"no2_{ad}_z"] = zskor(s.resample("D").mean())
    return pd.DataFrame(out)

def arac_satislari():
    import requests
    t = requests.get("https://fred.stlouisfed.org/graph/fredgraph.csv?id=TOTALSA", timeout=60).text
    d = pd.read_csv(io.StringIO(t), parse_dates=[0], index_col=0).iloc[:, 0].astype(float)
    ch = d.pct_change()
    ch.index = ch.index + pd.offsets.MonthEnd(1) + pd.Timedelta(days=15)  # yayin gecikmesi payi
    return pd.DataFrame({"abd_arac_satis_degisim": ch}).resample("D").ffill()

async def _ais_dinle(api_key, dakika=30):
    import websockets
    sayac, bitis = set(), dt.datetime.utcnow() + dt.timedelta(minutes=dakika)
    async with websockets.connect("wss://stream.aisstream.io/v0/stream") as ws:
        await ws.send(json.dumps({"APIKey": api_key, "BoundingBoxes": AIS_KUTU,
                                  "FilterMessageTypes": ["PositionReport"]}))
        while dt.datetime.utcnow() < bitis:
            m = json.loads(await ws.recv())
            sayac.add(m["MetaData"]["MMSI"])
    return len(sayac)

def ais_topla(api_key):
    n = asyncio.run(_ais_dinle(api_key))
    row = pd.DataFrame({"tarih": [dt.date.today().isoformat()], "benzersiz_gemi": [n]})
    row.to_csv(AIS_CSV, mode="a", header=not os.path.exists(AIS_CSV), index=False)

def ais_sinyali():
    d = pd.read_csv(AIS_CSV, parse_dates=["tarih"]).groupby("tarih")["benzersiz_gemi"].mean()
    return pd.DataFrame({"gemi_trafigi_z": zskor(d)})

def fiyatlar(baslangic):
    import yfinance as yf
    px = yf.download(list(TARGETS.values()), start=baslangic, progress=False)["Close"]
    return px.rename(columns={v: k for k, v in TARGETS.items()})

def sentetik(n=400, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2025-01-01", periods=n)
    X = pd.DataFrame(rng.normal(size=(n, 5)), index=idx,
        columns=["haber_hacmi_z", "haber_tonu_z", "no2_Hormuz_Bandar_Abbas_z",
                 "gemi_trafigi_z", "abd_arac_satis_degisim"])
    px = pd.DataFrame(index=idx)
    for k, w in {"altin": 0.002, "EURUSD": -0.0005, "DXY": 0.0004, "USDTRY": 0.001}.items():
        r = rng.normal(0, 0.008, n) + w * X["haber_hacmi_z"].shift(2).fillna(0).values
        px[k] = 100 * np.exp(np.cumsum(r))
    return X, px

def degerlendir(X, px):
    from sklearn.linear_model import Ridge, LogisticRegression
    from sklearn.preprocessing import StandardScaler
    from sklearn.pipeline import make_pipeline
    rapor = []
    for hedef in px.columns:
        ileri = np.log(px[hedef]).diff(HORIZON).shift(-HORIZON)
        df = X.shift(1).join(ileri.rename("y")).dropna(how="any")  # sinyal 1 gun gecikmeli: sizinti yok
        if len(df) < 120:
            continue
        F, y = df.drop(columns="y"), df["y"]
        tahmin, p_yukari, gercek = [], [], []
        adim, egitim_min = 10, int(len(df) * 0.5)
        for i in range(egitim_min, len(df) - HORIZON, adim):
            tr = slice(0, i - HORIZON)  # ortusen ufku disla
            te = slice(i, min(i + adim, len(df)))
            reg = make_pipeline(StandardScaler(), Ridge(alpha=50)).fit(F.iloc[tr], y.iloc[tr])
            clf = make_pipeline(StandardScaler(), LogisticRegression(C=0.05)).fit(F.iloc[tr], y.iloc[tr] > 0)
            tahmin += list(reg.predict(F.iloc[te])); p_yukari += list(clf.predict_proba(F.iloc[te])[:, 1])
            gercek += list(y.iloc[te])
        tahmin, p_yukari, gercek = map(np.array, (tahmin, p_yukari, gercek))
        isabet = np.mean((p_yukari > 0.5) == (gercek > 0))
        baz = max(np.mean(gercek > 0), 1 - np.mean(gercek > 0))
        # bootstrap: dogruluk icin guven araligi
        rng = np.random.default_rng(1)
        bs = [np.mean(((p_yukari > 0.5) == (gercek > 0))[rng.integers(0, len(gercek), len(gercek))]) for _ in range(1000)]
        # son gun icin guncel olasilik
        reg = make_pipeline(StandardScaler(), Ridge(alpha=50)).fit(F, y)
        clf = make_pipeline(StandardScaler(), LogisticRegression(C=0.05)).fit(F, y > 0)
        son = X.iloc[[-1]][F.columns].ffill().fillna(0)
        res = y - reg.predict(F)
        q = np.quantile(res, [0.1, 0.9]) + reg.predict(son)[0]
        rapor.append(dict(hedef=hedef, test_n=len(gercek), isabet=round(isabet, 3), baz_oran=round(baz, 3),
            isabet_90ar=f"{np.quantile(bs, .05):.2f}-{np.quantile(bs, .95):.2f}",
            guncel_p_yukari=round(clf.predict_proba(son)[0, 1], 3),
            beklenen_getiri_pct=round(100 * reg.predict(son)[0], 2),
            aralik_pct=f"{100*q[0]:.2f} .. {100*q[1]:.2f}"))
    return pd.DataFrame(rapor)

def main():
    if "--ais-topla" in sys.argv:
        import os
        anahtar = os.environ.get("AISSTREAM_KEY") or input("AISStream API anahtari: ").strip()
        ais_topla(anahtar); return
    if "--demo" in sys.argv:
        X, px = sentetik()
    else:
        bloklar = [savas_sinyali(), hava_kirliligi(), arac_satislari()]
        try: bloklar.append(ais_sinyali())
        except Exception: print("AIS verisi yok, atlandi (once --ais-topla calistir).")
        X = pd.concat(bloklar, axis=1).dropna(how="all")
        px = fiyatlar(X.index.min() - pd.Timedelta(days=10))
        X = X.reindex(px.index).ffill(limit=3)
    pd.set_option("display.width", 200)
    rapor = degerlendir(X, px)
    print(rapor.to_string(index=False))
    if "--demo" not in sys.argv and len(rapor):
        rapor.insert(0, "tarih", dt.date.today().isoformat())
        rapor.to_csv("rapor_gecmisi.csv", mode="a", header=not os.path.exists("rapor_gecmisi.csv"), index=False)
    print("\nUyari: isabet ~ baz_oran ise sinyalin ek bilgisi yok demektir. Yatirim tavsiyesi degildir.")

if __name__ == "__main__":
    main()
