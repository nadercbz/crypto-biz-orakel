"""Crypto Biz Orakel: ein Befehl bringt die Datenbank auf den neuesten Stand.

Aufruf: python3.14 orakel_update.py [--push]

Was passiert, alles kostenlos und ohne Schlüssel:
  1. Kurse BTC und ETH: die bisherige Reihe aus den *_daten.js plus die neuen Tage von Yahoo Finance.
  2. Tagesquellen mit denselben festen Regeln wie in quelle_kalender.py und quelle_faktoren.py, nur neue Ereignisse kommen dazu:
       Stimmung     Fear & Greed bis 20 Anstieg, ab 80 Rücksetzer, je Richtung höchstens einmal in 30 Tagen (alternative.me)
       Magnetsturm  Kp ab 7, Tag danach Rücksetzer, höchstens einmal in 7 Tagen (GFZ Potsdam)
       Erdbeben     ab Stärke 7, Tag danach Rücksetzer (USGS)
       Wirtschaft   Leitzins (New York Fed), Arbeitslosigkeit und Inflation (BLS), Veröffentlichungstage wie in quelle_wirtschaft.py
  3. btc_astro_rueckblick_daten.py rechnet beide Coins neu (braucht ephem und numpy, also python3.14).
  4. Mit --push: Commit und Push, GitHub Pages stellt es unter nadercbz.github.io/crypto-biz-orakel live.

Nicht automatisch: Nachrichten (Krypto Ereignisse, Krieg und Politik). Die werden ohne Blick auf Kurse von Hand recherchiert.
Monatsreihen (Märkte, Wikipedia, On Chain) brauchen die großen Rohdaten von quelle_faktoren.py und quelle_mehr.py.
Nie eine Regel am Kurs anpassen.
"""
import datetime as dt
import json
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

HIER = Path(__file__).parent
Q = HIER / "quellen"
HEUTE = dt.date.today()
NEU = []  # Liste der neuen Ereignisse für die Ausgabe
kom = lambda v, n=1: f"{v:.{n}f}".replace(".", ",")
MONAT = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]


def hol(url, daten=None):
    req = urllib.request.Request(url, data=daten, headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def dazu(id_, neue, nur_nach_letztem=True):
    """Hängt neue Ereignisse an quellen/<id>.json und an die ETH Kopie, wenn es sie gibt. Bestehendes bleibt unverändert.
    nur_nach_letztem: nur Ereignisse nach dem letzten vorhandenen, damit die Vergangenheit nie umgeschrieben wird."""
    for datei in (Q / f"{id_}.json", Q / "eth" / f"{id_}.json"):
        if not datei.exists():
            continue
        q = json.loads(datei.read_text())
        da = {(e["d"], e["n"]) for e in q["ereignisse"]}
        grenze = max((e["d"] for e in q["ereignisse"] if e["d"] <= str(HEUTE)), default="") if nur_nach_letztem else ""
        plus = [e for e in neue if (e["d"], e["n"]) not in da and e["d"] > grenze]
        if not plus:
            continue
        q["ereignisse"] = sorted(q["ereignisse"] + plus, key=lambda e: e["d"])
        datei.write_text(json.dumps(q, ensure_ascii=False, indent=0))
        if datei.parent == Q:
            NEU.extend(f"{q['name']}: {e['d']} {e['n']}" for e in plus)


def letzte(id_, t=None):
    q = json.loads((Q / f"{id_}.json").read_text())
    return max((dt.date.fromisoformat(e["d"]) for e in q["ereignisse"] if t is None or e.get("t") == t), default=dt.date(2000, 1, 1))


# 1. Kurse
def kurse(coin, alt_js, ziel):
    k = json.loads(re.search(r"const KURSE = (\[.*?\]);\n", alt_js.read_text(), re.S).group(1))
    K = {d: v for d, v in k}
    r = hol(f"https://query1.finance.yahoo.com/v8/finance/chart/{coin}-USD?range=3mo&interval=1d")["chart"]["result"][0]
    neu = 0
    for t, c in zip(r["timestamp"], r["indicators"]["quote"][0]["close"]):
        d = str(dt.datetime.fromtimestamp(t, dt.UTC).date())
        if c is None:
            continue
        if d in K:
            assert abs(K[d] - c) / c < 0.02, f"{coin} {d}: alt {K[d]}, Yahoo {c}. Bitte prüfen, bevor etwas überschrieben wird."
        else:
            K[d], neu = c, neu + 1
    tage = sorted(K)
    ts = [int(dt.datetime.fromisoformat(d).replace(tzinfo=dt.UTC).timestamp()) for d in tage]
    ziel.write_text(json.dumps({"chart": {"result": [{"timestamp": ts, "indicators": {"quote": [{"close": [K[d] for d in tage]}]}}]}}))
    print(f"{coin}: {neu} neue Tage, letzter Kurs {tage[-1]} {round(K[tage[-1]], 2)} (der laufende Tag zählt nicht)")


# 2a. Stimmung
def stimmung():
    werte = sorted((dt.datetime.fromtimestamp(int(x["timestamp"]), dt.UTC).date(), int(x["value"])) for x in hol("https://api.alternative.me/fng/?limit=0")["data"])
    E, letzt = [], {"up": dt.date(2000, 1, 1), "down": dt.date(2000, 1, 1)}
    for d, v in werte:
        k = "up" if v <= 20 else "down" if v >= 80 else None
        if k and (d - letzt[k]).days >= 30:
            letzt[k] = d
            E.append({"d": d.isoformat(), "n": f"Fear & Greed bei {v}, {'extreme Angst' if k == 'up' else 'extreme Gier'}", "t": "Stimmung", "k": k,
                      "quelle": "https://alternative.me/crypto/fear-and-greed-index/"})
    dazu("stimmung", E)


# 2b. Magnetstürme
def magnetsturm():
    ab = letzte("magnetsturm") - dt.timedelta(days=10)
    k = hol(f"https://kp.gfz.de/app/json/?start={ab}T00:00:00Z&end={HEUTE}T23:59:59Z&index=Kp")
    tag_max = {}
    for t, v in zip(k["datetime"], k["Kp"]):
        d = dt.date.fromisoformat(t[:10])
        tag_max[d] = max(tag_max.get(d, 0), v)
    E, letzt = [], letzte("magnetsturm") - dt.timedelta(days=1)  # Ereignis steht am Tag danach
    for d in sorted(tag_max):
        if d < HEUTE and tag_max[d] >= 7 and (d - letzt).days >= 7:
            letzt = d
            E.append({"d": (d + dt.timedelta(days=1)).isoformat(), "n": f"Magnetsturm, Kp {kom(tag_max[d])}", "t": "Magnetsturm", "k": "down",
                      "quelle": "https://kp.gfz-potsdam.de/en/"})
    dazu("magnetsturm", E)


# 2c. Erdbeben
def erdbeben():
    ab = letzte("erdbeben") - dt.timedelta(days=1)
    E = []
    for f in hol(f"https://earthquake.usgs.gov/fdsnws/event/1/query?format=geojson&starttime={ab}&minmagnitude=7")["features"]:
        d = dt.datetime.fromtimestamp(f["properties"]["time"] / 1000, dt.UTC).date() + dt.timedelta(days=1)
        E.append({"d": d.isoformat(), "n": f"Erdbeben Stärke {kom(f['properties']['mag'])}", "t": "Erdbeben", "k": "down",
                  "quelle": "https://earthquake.usgs.gov/earthquakes/search/"})
    dazu("erdbeben", E)


# 2d. Wirtschaft
def folgemonat(j, m, tag):
    j, m = (j + 1, 1) if m == 12 else (j, m + 1)
    return f"{j}-{m:02d}-{tag:02d}"


def wirtschaft():
    E = []
    fed = "https://markets.newyorkfed.org/api/rates/unsecured/effr/search.json"
    zins = sorted(hol(f"{fed}?startDate={HEUTE - dt.timedelta(days=400)}&endDate={HEUTE}")["refRates"], key=lambda r: r["effectiveDate"])
    for a, b in zip(zins, zins[1:]):
        if b["targetRateTo"] != a["targetRateTo"]:
            runter = b["targetRateTo"] < a["targetRateTo"]
            E.append({"d": b["effectiveDate"], "n": f"Fed {'senkt' if runter else 'erhöht'} Leitzins auf {kom(b['targetRateFrom'], 2)} bis {kom(b['targetRateTo'], 2)} %",
                      "t": "Zinsen", "k": "up" if runter else "down", "quelle": fed})
    antwort = hol("https://api.bls.gov/publicAPI/v2/timeseries/data/",
                  json.dumps({"seriesid": ["LNS14000000", "CUUR0000SA0"], "startyear": str(HEUTE.year - 2), "endyear": str(HEUTE.year)}).encode())
    reihen = {s["seriesID"]: {(int(x["year"]), int(x["period"][1:])): float(x["value"]) for x in s["data"] if x["period"].startswith("M") and x["value"] not in ("", "-")}
              for s in antwort["Results"]["series"]}
    alo = reihen["LNS14000000"]
    for (j, m), v in sorted(alo.items()):
        vor = alo.get((j - 1, 12) if m == 1 else (j, m - 1))
        if vor is not None and abs(v - vor) >= 0.05:
            E.append({"d": folgemonat(j, m, 8), "n": f"Arbeitslosigkeit {'sinkt' if v < vor else 'steigt'} auf {kom(v)} % ({MONAT[m - 1]})",
                      "t": "Arbeitsmarkt", "k": "up" if v < vor else "down", "quelle": "https://data.bls.gov/timeseries/LNS14000000"})
    cpi = reihen["CUUR0000SA0"]
    rate = {(j, m): round((v / cpi[(j - 1, m)] - 1) * 100, 1) for (j, m), v in cpi.items() if (j - 1, m) in cpi}
    for (j, m), v in sorted(rate.items()):
        vor = rate.get((j - 1, 12) if m == 1 else (j, m - 1))
        if vor is not None and abs(v - vor) >= 0.05:
            E.append({"d": folgemonat(j, m, 15), "n": f"Inflation {'sinkt' if v < vor else 'steigt'} auf {kom(v)} % ({MONAT[m - 1]})",
                      "t": "Inflation", "k": "up" if v < vor else "down", "quelle": "https://data.bls.gov/timeseries/CUUR0000SA0"})
    # je Art nur, was nach dem letzten bekannten Ereignis dieser Art kommt
    for art in ("Zinsen", "Arbeitsmarkt", "Inflation"):
        grenze = letzte("wirtschaft", art)
        dazu("wirtschaft", [e for e in E if e["t"] == art and dt.date.fromisoformat(e["d"]) > grenze and e["d"] <= str(HEUTE)], nur_nach_letztem=False)


if __name__ == "__main__":
    tmp = Path(tempfile.mkdtemp())
    kurse("BTC", HIER / "btc_astro_rueckblick_daten.js", tmp / "btc.json")
    kurse("ETH", HIER / "eth_astro_rueckblick_daten.js", tmp / "eth.json")
    for schritt in (stimmung, magnetsturm, erdbeben, wirtschaft):
        try:
            schritt()
        except Exception as fehler:  # eine ausgefallene Quelle stoppt nicht das ganze Update
            print(f"Warnung: {schritt.__name__} nicht erreichbar ({fehler}), bleibt wie es war")
    print("Neue Ereignisse:", *(NEU or ["keine"]), sep="\n  ")
    for js, roh, coin in (("btc_astro_rueckblick_daten.js", "btc.json", "BTC"), ("eth_astro_rueckblick_daten.js", "eth.json", "ETH")):
        subprocess.run([sys.executable, str(HIER / "btc_astro_rueckblick_daten.py"), str(tmp / roh), str(HIER / js), coin], check=True, capture_output=True)
        print(f"{coin} neu gerechnet")
    if "--push" in sys.argv:
        git = ["git", "-C", str(HIER)]
        subprocess.run(git + ["add", "-A"], check=True)
        if subprocess.run(git + ["diff", "--cached", "--quiet"]).returncode:
            subprocess.run(git + ["-c", "user.name=Dashboard", "-c", "user.email=dashboard@local", "commit", "-qm", f"Orakel Update {HEUTE.strftime('%d.%m.%Y')}"], check=True)
            subprocess.run(git + ["push", "-q"], check=True)
            print("Live in ein bis zwei Minuten: https://nadercbz.github.io/crypto-biz-orakel/")
