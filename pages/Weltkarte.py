
import io
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st

VERSION = "v0.1"
st.set_page_config(page_title="Meine Weltkarte", page_icon="📍", layout="centered")

TZ = ZoneInfo("Europe/Berlin")
GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
SPALTEN = ["datum", "ort", "land", "lat", "lon", "farbe", "notiz", "link"]
FARBEN = {
    "Rot": "#E53935",
    "Orange": "#FB8C00",
    "Gelb": "#FDD835",
    "Grün": "#43A047",
    "Blau": "#1E88E5",
    "Violett": "#8E24AA",
    "Grau": "#757575",
}
SYMBOL = {"Rot": "🔴", "Orange": "🟠", "Gelb": "🟡", "Grün": "🟢",
          "Blau": "🔵", "Violett": "🟣", "Grau": "⚪"}
MAX_ZEILEN = 2000

st.markdown(
    """
<style>
html, body, [class*="css"] { font-size: 1.1rem; }
.stButton>button, .stFormSubmitButton>button, .stDownloadButton>button {
    min-height: 3.2rem; font-size: 1.15rem; width: 100%;
}
</style>
""",
    unsafe_allow_html=True,
)


def leer():
    return pd.DataFrame(columns=SPALTEN)


def kuerze(x, n):
    return re.sub(r"\s+", " ", str(x if pd.notna(x) else "")).strip()[:n]


def pruefe_csv(df):
    fehlend = [s for s in SPALTEN if s not in df.columns]
    if fehlend:
        raise ValueError("Es fehlen Spalten: " + ", ".join(fehlend))
    df = df[SPALTEN].head(MAX_ZEILEN).copy()
    df["lat"] = pd.to_numeric(df["lat"], errors="coerce")
    df["lon"] = pd.to_numeric(df["lon"], errors="coerce")
    df = df[df["lat"].between(-90, 90) & df["lon"].between(-180, 180)]
    for sp, n in (("datum", 10), ("ort", 80), ("land", 60), ("notiz", 300), ("link", 300)):
        df[sp] = df[sp].apply(lambda x: kuerze(x, n))
    df["farbe"] = df["farbe"].apply(lambda x: x if x in FARBEN else "Grau")
    df["link"] = df["link"].apply(lambda x: x if re.match(r"^https?://", x) else "")
    return df.reset_index(drop=True)


@st.cache_data(ttl=3600, show_spinner=False)
def suche_orte(name):
    try:
        r = requests.get(GEO_URL, params={"name": name, "count": 8,
                                          "language": "de", "format": "json"}, timeout=12)
        r.raise_for_status()
        res = r.json().get("results") or []
    except Exception:
        return [], "Die Ortssuche ist gerade nicht erreichbar."
    out = []
    for x in res:
        if "latitude" in x and "longitude" in x:
            out.append({
                "name": x.get("name", ""),
                "region": x.get("admin1", ""),
                "land": x.get("country", ""),
                "lat": x["latitude"],
                "lon": x["longitude"],
            })
    return out, ("" if out else "Kein Ort gefunden. Versuche es mit einer anderen Schreibweise.")


def beschreibe(o):
    teile = [o["name"]] + [t for t in (o["region"], o["land"]) if t and t != o["name"]]
    return ", ".join(teile)


if "punkte" not in st.session_state:
    st.session_state["punkte"] = leer()
if "treffer" not in st.session_state:
    st.session_state["treffer"] = []

st.title("📍 Meine Weltkarte")
st.caption("Deine Orte, deine Farben. Nichts wird online gespeichert, die Datei bewahrst du selbst auf.")

with st.expander("Gespeicherte Karte laden"):
    up = st.file_uploader("CSV-Datei von früher", type=["csv"])
    if up is not None and st.button("Diese Datei laden"):
        try:
            df = pd.read_csv(io.BytesIO(up.getvalue()), dtype=str, keep_default_na=False)
            st.session_state["punkte"] = pruefe_csv(df)
            st.success(f"{len(st.session_state['punkte'])} Orte geladen.")
        except Exception as e:
            st.error(f"Die Datei passt nicht: {str(e)[:200]}")

st.subheader("Ort hinzufügen")
with st.form("suche"):
    name = st.text_input("Stadt suchen", placeholder="z. B. Lhasa oder Bern, Schweiz")
    los = st.form_submit_button("🔎 Suchen")
if los and name.strip():
    treffer, hinweis = suche_orte(name.strip())
    st.session_state["treffer"] = treffer
    if hinweis:
        st.info(hinweis)

treffer = st.session_state["treffer"]
if treffer:
    wahl = st.selectbox("Welcher Ort?", range(len(treffer)),
                        format_func=lambda n: beschreibe(treffer[n]))
    farbe = st.selectbox("Farbe", list(FARBEN), format_func=lambda f: f"{SYMBOL[f]} {f}")
    notiz = st.text_input("Notiz (freiwillig)", max_chars=300)
    link = st.text_input("Link zum Artikel (freiwillig)", max_chars=300)
    if st.button("📍 Marker setzen"):
        if link.strip() and not re.match(r"^https?://", link.strip()):
            st.warning("Der Link muss mit http:// oder https:// beginnen.")
        else:
            o = treffer[wahl]
            neu = pd.DataFrame([{
                "datum": datetime.now(TZ).strftime("%Y-%m-%d"),
                "ort": o["name"], "land": o["land"], "lat": o["lat"], "lon": o["lon"],
                "farbe": farbe, "notiz": notiz.strip(), "link": link.strip(),
            }])
            st.session_state["punkte"] = pd.concat([st.session_state["punkte"], neu],
                                                   ignore_index=True)
            st.session_state["treffer"] = []
            st.success(f"{o['name']} ist eingetragen.")
            st.rerun()

punkte = st.session_state["punkte"]
st.subheader("Karte")
if punkte.empty:
    st.caption("Noch keine Orte. Suche oben eine Stadt.")
else:
    karte = punkte.copy()
    karte["hex"] = karte["farbe"].map(FARBEN)
    st.map(karte, latitude="lat", longitude="lon", color="hex", size=60000, zoom=1)

    st.download_button("💾 Karte als Datei speichern",
                       punkte.to_csv(index=False).encode("utf-8"),
                       file_name="weltkarte.csv", mime="text/csv")
    st.caption("Speichere die Datei, bevor du die Seite schliesst. Sonst sind die Orte weg.")

    st.subheader("Meine Orte")
    for n, z in punkte.iloc[::-1].iterrows():
        with st.container(border=True):
            st.markdown(f"{SYMBOL.get(z['farbe'], '⚪')} **{z['ort']}**, {z['land']}")
            st.caption(z["datum"])
            if z["notiz"]:
                st.write(z["notiz"])
            if z["link"]:
                st.markdown(f"[Artikel öffnen]({z['link']})")
            if st.button("Entfernen", key=f"del_{n}"):
                st.session_state["punkte"] = punkte.drop(index=n).reset_index(drop=True)
                st.rerun()

st.caption(f"Weltkarte {VERSION}")
