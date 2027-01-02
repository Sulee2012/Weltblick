import html
import hashlib
import io
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st

VERSION = "v0.4"
st.set_page_config(page_title="Meine Weltkarte", page_icon="📍", layout="centered")

TZ = ZoneInfo("Europe/Berlin")
GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
BASIS = ["datum", "ort", "land", "lat", "lon", "farbe", "notiz", "link"]
ALLE = BASIS + ["bedeutung", "ursache"]
FARBEN = {
    "Grün": "#43A047",
    "Gelb": "#FDD835",
    "Orange": "#FB8C00",
    "Rot": "#E53935",
    "Violett": "#8E24AA",
    "Blau": "#1E88E5",
    "Grau": "#757575",
}
SYMBOL = {"Grün": "🟢", "Gelb": "🟡", "Orange": "🟠", "Rot": "🔴",
          "Violett": "🟣", "Blau": "🔵", "Grau": "⚪"}
STANDARD = {
    "Grün": "Ruhig und stabil",
    "Gelb": "Politischer Umbruch",
    "Orange": "Unruhen und Proteste",
    "Rot": "Krieg und bewaffneter Konflikt",
    "Violett": "Krise (Wirtschaft, Katastrophe)",
    "Blau": "Diplomatie und Abkommen",
    "Grau": "Beobachten, noch unklar",
}
URS = {
    "": "Nicht bewertet",
    "innen": "Von innen (Volk)",
    "außen": "Von außen (Einfluss)",
    "gemischt": "Beides gemischt",
    "unklar": "Unklar",
}
MAX_ZEILEN = 2000
NOTIZ_MAX = 5000

NEWS_KATEGORIEN = {
    "Welt": ("topic", "WORLD"),
    "Politik": ("topic", "NATION"),
    "Wirtschaft": ("topic", "BUSINESS"),
    "Technologie": ("topic", "TECHNOLOGY"),
    "Wissenschaft": ("topic", "SCIENCE"),
    "Gesundheit": ("topic", "HEALTH"),
    "Medien und Digitales": ("query", "Medien OR Digitalisierung OR Pressefreiheit"),
    "Sport": ("topic", "SPORTS"),
    "Wetter": ("query", "Unwetter OR Wetterextreme OR Klima"),
    "Promi und Kultur": ("topic", "ENTERTAINMENT"),
}

REGIONEN = {
    "Welt / Deutschland": ("de", "DE", "DE:de"),
    "Schweiz": ("de", "CH", "CH:de"),
    "Österreich": ("de", "AT", "AT:de"),
    "USA (englisch)": ("en-US", "US", "US:en"),
    "Grossbritannien (englisch)": ("en-GB", "GB", "GB:en"),
}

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

for _f in FARBEN:
    st.session_state.setdefault(f"leg_{_f}", STANDARD[_f])
st.session_state.setdefault("fz", 0)
st.session_state.setdefault("ez", 0)
st.session_state.setdefault("edit", None)
st.session_state.setdefault("meldung", None)
st.session_state.setdefault("merkliste", [])
st.session_state.setdefault("news_artikel", [])
st.session_state.setdefault("news_fehler", "")
st.session_state.setdefault("uebernehmen", None)


def bed(f):
    return st.session_state.get(f"leg_{f}", STANDARD.get(f, ""))


def leer():
    return pd.DataFrame(columns=ALLE)


def kuerze(x, n, zeilen=False):
    s = str(x if pd.notna(x) else "")
    if zeilen:
        s = re.sub(r"[ \t]+", " ", s.replace("\r", ""))
        s = re.sub(r"\n{3,}", "\n\n", s)
    else:
        s = re.sub(r"\s+", " ", s)
    return s.strip()[:n]


def datum_de(s):
    try:
        return datetime.strptime(s, "%Y-%m-%d").strftime("%d.%m.%Y")
    except Exception:
        return s


def datum_obj(s):
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return datetime.now(TZ).date()


def zaehler(text):
    n = len(text)
    if n > NOTIZ_MAX:
        st.error(f"{n} / {NOTIZ_MAX} Zeichen. Der Text ist {n - NOTIZ_MAX} Zeichen zu lang.")
    else:
        st.caption(f"{n} / {NOTIZ_MAX} Zeichen")


def news_text(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def zeit_de(s):
    try:
        d = parsedate_to_datetime(s)
        if d.tzinfo is None:
            return d.strftime("%d.%m.%Y %H:%M")
        return d.astimezone(TZ).strftime("%d.%m.%Y %H:%M")
    except Exception:
        return ""


def artikel_id(link):
    return hashlib.md5(link.encode("utf-8")).hexdigest()[:12]


def artikel_notiz(a):
    text = a.get("titel", "")
    if a.get("text"):
        text += "\n\n" + a["text"]
    if a.get("quelle"):
        text += "\n\nQuelle: " + a["quelle"]
    return kuerze(text, NOTIZ_MAX, zeilen=True)


def news_url(kategorie, region, suchwort):
    art, wert = NEWS_KATEGORIEN[kategorie]
    hl, gl, ceid = REGIONEN[region]
    params = {"hl": hl, "gl": gl, "ceid": ceid}

    if suchwort:
        q = suchwort
        if art == "query":
            q = f"{wert} {suchwort}"
        return "https://news.google.com/rss/search", {**params, "q": q}

    if art == "query":
        return "https://news.google.com/rss/search", {**params, "q": wert}

    return f"https://news.google.com/rss/headlines/section/topic/{wert}", params


@st.cache_data(ttl=900, show_spinner=False)
def lade_news(kategorie, region, suchwort):
    try:
        url, params = news_url(kategorie, region, suchwort)
        r = requests.get(
            url,
            params=params,
            timeout=15,
            headers={"User-Agent": "Mozilla/5.0 (Weltblick)"},
        )
        r.raise_for_status()
        root = ET.fromstring(r.content)
    except Exception:
        return [], "Die Nachrichten sind gerade nicht erreichbar. Bitte später erneut versuchen."

    artikel = []
    for item in root.findall(".//item")[:30]:
        titel = news_text(item.findtext("title", ""))
        link = (item.findtext("link", "") or "").strip()
        if not titel or not link:
            continue
        artikel.append({
            "titel": kuerze(titel, 220),
            "link": link,
            "quelle": kuerze(news_text(item.findtext("source", "")), 80),
            "zeit": zeit_de(item.findtext("pubDate", "")),
            "text": kuerze(news_text(item.findtext("description", "")), 400),
        })

    if not artikel:
        return [], "Keine Nachrichten für diese Auswahl gefunden."
    return artikel, ""


def pruefe_csv(df):
    fehlend = [s for s in BASIS if s not in df.columns]
    if fehlend:
        raise ValueError("Es fehlen Spalten: " + ", ".join(fehlend))
    for extra in ("bedeutung", "ursache"):
        if extra not in df.columns:
            df[extra] = ""
    df = df[ALLE].head(MAX_ZEILEN).copy()
    df["lat"] = pd.to_numeric(df["lat"], errors="coerce")
    df["lon"] = pd.to_numeric(df["lon"], errors="coerce")
    df = df[df["lat"].between(-90, 90) & df["lon"].between(-180, 180)].copy()
    for sp, n in (("datum", 10), ("ort", 80), ("land", 60), ("link", 300), ("bedeutung", 60)):
        df[sp] = df[sp].apply(lambda x: kuerze(x, n))
    df["notiz"] = df["notiz"].apply(lambda x: kuerze(x, NOTIZ_MAX, zeilen=True))
    df["farbe"] = df["farbe"].apply(lambda x: x if x in FARBEN else "Grau")
    df["link"] = df["link"].apply(lambda x: x if re.match(r"^https?://", x) else "")
    df["ursache"] = df["ursache"].apply(lambda x: x if x in URS else "")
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


def farb_text(f):
    t = bed(f)
    return f"{SYMBOL[f]} {f} – {t}" if t else f"{SYMBOL[f]} {f}"


def urs_text(k):
    return URS.get(k, "Nicht bewertet")


if "punkte" not in st.session_state:
    st.session_state["punkte"] = leer()
if "treffer" not in st.session_state:
    st.session_state["treffer"] = []

heute = datetime.now(TZ).date()

st.title("📍 Meine Weltkarte")
st.caption("Nachrichten lesen, Ereignisse sammeln. Nichts wird online gespeichert, die Datei bewahrst du selbst auf.")

if st.session_state["meldung"]:
    art, text = st.session_state["meldung"]
    (st.success if art == "ok" else st.warning)(text)
    st.session_state["meldung"] = None
    tab_news, tab_karte = st.tabs(["📰 Nachrichten", "📍 Meine Karte"])

with tab_news:
    st.subheader("🌍 Weltnachrichten")
    st.caption("Nachrichten lesen. Nur was dich interessiert, wandert später als Ereignis auf die Karte.")

    c1, c2 = st.columns(2)
    with c1:
        kat = st.selectbox("Rubrik", list(NEWS_KATEGORIEN), key="news_kat")
    with c2:
        reg = st.selectbox("Region", list(REGIONEN), key="news_reg")

    such = st.text_input(
        "Suchwort (freiwillig)",
        placeholder="z. B. Ukraine, Zölle, Erdbeben",
        key="news_such",
    )

    if st.button("🔄 Nachrichten laden", type="primary", key="news_load"):
        with st.spinner("Nachrichten werden geladen ..."):
            artikel, fehler = lade_news(kat, reg, such.strip())
        st.session_state["news_artikel"] = artikel
        st.session_state["news_fehler"] = fehler

    if st.session_state["news_fehler"]:
        st.warning(st.session_state["news_fehler"])

    artikel_liste = st.session_state["news_artikel"]
    if artikel_liste:
        st.caption(f"{len(artikel_liste)} Artikel · {kat} · {reg}")
        for a in artikel_liste:
            with st.container(border=True):
                st.markdown(f"**{a['titel']}**")
                if a["quelle"]:
                    st.caption(f"{a['quelle']} · {a['zeit']}")
                else:
                    st.caption(a["zeit"])
                if a["text"]:
                    st.write(a["text"])
                st.markdown(f"[Artikel öffnen]({a['link']})")

                schon = any(m["link"] == a["link"] for m in st.session_state["merkliste"])
                if schon:
                    st.caption("📌 Bereits für die Karte vorgemerkt.")
                else:
                    if st.button("📌 Für Karte vormerken", key=f"news_merk_{artikel_id(a['link'])}"):
                        st.session_state["merkliste"].append(a)
                        st.rerun()
    elif not st.session_state["news_fehler"]:
        st.caption("Wähle Rubrik und Region und lade die Nachrichten.")

    merk = st.session_state["merkliste"]
    if merk:
        with st.expander(f"📌 Merkliste ({len(merk)})"):
            for m in list(merk):
                st.markdown(f"- [{m['titel']}]({m['link']})")
                if st.button("Entfernen", key=f"news_merk_del_{artikel_id(m['link'])}"):
                    st.session_state["merkliste"] = [
                        x for x in st.session_state["merkliste"] if x["link"] != m["link"]
                    ]
                    st.rerun()
                    with tab_karte:
    st.subheader("📍 Meine Karte")

    merk = st.session_state["merkliste"]
    if merk:
        with st.expander(f"📌 Vorgemerkte Artikel ({len(merk)})", expanded=True):
            for m in list(merk):
                with st.container(border=True):
                    st.markdown(f"**{m['titel']}**")
                    if m["quelle"]:
                        st.caption(f"{m['quelle']} · {m['zeit']}")
                    else:
                        st.caption(m["zeit"])
                    c1, c2 = st.columns(2)
                    with c1:
                        if st.button("Ort zuordnen", key=f"map_use_{artikel_id(m['link'])}"):
                            st.session_state["uebernehmen"] = m
                            _fz = st.session_state["fz"]
                            st.session_state[f"not_{_fz}"] = artikel_notiz(m)
                            st.session_state[f"lnk_{_fz}"] = m["link"]
                            st.rerun()
                    with c2:
                        if st.button("Entfernen", key=f"map_del_{artikel_id(m['link'])}"):
                            st.session_state["merkliste"] = [
                                x for x in st.session_state["merkliste"] if x["link"] != m["link"]
                            ]
                            if st.session_state.get("uebernehmen", {}).get("link") == m["link"]:
                                st.session_state["uebernehmen"] = None
                            st.rerun()

    with st.expander("Gespeicherte Karten laden"):
        ups = st.file_uploader("Eine oder mehrere CSV-Dateien", type=["csv"],
                               accept_multiple_files=True)
        modus = None
        if ups:
            if st.button("Karte durch diese Dateien ersetzen"):
                modus = "ersetzen"
            if st.button("Zur Karte hinzufügen"):
                modus = "hinzu"
        if modus and ups:
            teile, fehler = [], []
            for u in ups:
                try:
                    d = pd.read_csv(io.BytesIO(u.getvalue()), dtype=str, keep_default_na=False)
                    teile.append(pruefe_csv(d))
                except Exception as e:
                    fehler.append(f"{u.name}: {str(e)[:120]}")
            if not teile:
                st.session_state["meldung"] = ("warn", "Keine Datei passt. " + " | ".join(fehler))
            else:
                datei = pd.concat(teile, ignore_index=True)
                hinweise = []
                if modus == "ersetzen":
                    neu = datei
                    for f in FARBEN:
                        t = datei.loc[(datei["farbe"] == f) & (datei["bedeutung"] != ""), "bedeutung"]
                        st.session_state[f"leg_{f}"] = t.iloc[0] if len(t) else STANDARD[f]
                else:
                    neu = pd.concat([st.session_state["punkte"], datei], ignore_index=True)
                    for f in FARBEN:
                        t = datei.loc[(datei["farbe"] == f) & (datei["bedeutung"] != ""), "bedeutung"]
                        if len(t) and t.iloc[0] != bed(f):
                            hinweise.append(f"{f}: '{t.iloc[0]}' statt '{bed(f)}'")
                vorher = len(neu)
                neu = neu.drop_duplicates(subset=["datum", "ort", "lat", "lon", "notiz"])
                neu = neu.head(MAX_ZEILEN).reset_index(drop=True)
                st.session_state["punkte"] = neu
                st.session_state["edit"] = None
                text = f"{len(neu)} Orte geladen."
                if vorher > len(neu):
                    text += f" {vorher - len(neu)} doppelte oder überzählige entfernt."
                if hinweise:
                    text += " Andere Bedeutung in der Datei, deine Legende gilt: " + "; ".join(hinweise)
                if fehler:
                    text += " Nicht geladen: " + " | ".join(fehler)
                st.session_state["meldung"] = ("ok", text)
            st.rerun()
    with st.expander("Farb-Bedeutungen ändern"):
        for f in FARBEN:
            st.text_input(f"{SYMBOL[f]} {f}", key=f"leg_{f}", max_chars=60)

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
    fz = st.session_state["fz"]
    if treffer:
        wahl = st.selectbox("Welcher Ort?", range(len(treffer)),
                            format_func=lambda n: beschreibe(treffer[n]))
    else:
        wahl = None
        st.caption("Suche zuerst einen Ort, dann kannst du ihn auswählen.")

    farbe = st.selectbox("Farbe", list(FARBEN), format_func=farb_text, key="farbe_neu")
    ursache = st.selectbox("Ursache der Lage (freiwillig)", list(URS), format_func=urs_text,
                           key="urs_neu")
    datum = st.date_input("Datum", value=heute, max_value=heute,
                          format="DD.MM.YYYY", key=f"dat_{fz}")
    notiz = st.text_area("Notiz (freiwillig)", height=130, key=f"not_{fz}")
    zaehler(notiz)
    link = st.text_input("Link zum Artikel (freiwillig)", max_chars=300, key=f"lnk_{fz}")

    if st.button("📍 Marker setzen"):
        if wahl is None:
            st.warning("Bitte zuerst einen Ort suchen und auswählen.")
        elif len(notiz) > NOTIZ_MAX:
            st.warning(f"Die Notiz ist {len(notiz) - NOTIZ_MAX} Zeichen zu lang. "
                       "Bitte kürzen, es wurde nichts gespeichert.")
        elif link.strip() and not re.match(r"^https?://", link.strip()):
            st.warning("Der Link muss mit http:// oder https:// beginnen.")
        else:
            o = treffer[wahl]
            neu = pd.DataFrame([{
                "datum": datum.strftime("%Y-%m-%d"),
                "ort": o["name"], "land": o["land"], "lat": o["lat"], "lon": o["lon"],
                "farbe": farbe, "notiz": notiz.strip(), "link": link.strip(),
                "bedeutung": bed(farbe), "ursache": ursache,
            }])
            st.session_state["punkte"] = pd.concat([st.session_state["punkte"], neu],
                                                   ignore_index=True)
            ueb = st.session_state.get("uebernehmen")
            if ueb and ueb.get("link") == link.strip():
                st.session_state["merkliste"] = [
                    x for x in st.session_state["merkliste"] if x["link"] != link.strip()
                ]
                st.session_state["uebernehmen"] = None
            st.session_state["treffer"] = []
            st.session_state["fz"] += 1
            st.session_state["meldung"] = ("ok", f"{o['name']} ist eingetragen.")
            st.rerun()

    punkte = st.session_state["punkte"]
    st.subheader("Karte")
    if punkte.empty:
        st.caption("Noch keine Orte. Suche oben eine Stadt.")
    else:
        for f in FARBEN:
            st.markdown(f"{SYMBOL[f]} **{f}**: {bed(f)}")
        karte = punkte.sort_values("datum", kind="stable").drop_duplicates(
            subset=["ort", "land"], keep="last").copy()
        karte["hex"] = karte["farbe"].map(FARBEN)
        st.map(karte, latitude="lat", longitude="lon", color="hex", size=60000, zoom=1)
        st.caption("Auf der Karte siehst du pro Ort die neueste Farbe.")

        out = punkte.copy()
        out["bedeutung"] = out["farbe"].map(bed)
        st.download_button("💾 Karte als Datei speichern",
                           out[ALLE].to_csv(index=False).encode("utf-8"),
                           file_name="weltkarte.csv", mime="text/csv")
        st.caption("Speichere die Datei, bevor du die Seite schliesst. Sonst sind die Orte weg.")

        st.subheader("Meine Orte")
        ez = st.session_state["ez"]

        gruppen = {}
        for n, z in punkte.iterrows():
            gruppen.setdefault((z["ort"], z["land"]), []).append(n)
        reihenfolge = sorted(
            gruppen,
            key=lambda k: max(punkte.loc[i, "datum"] for i in gruppen[k]),
            reverse=True,
        )

        for key in reihenfolge:
            ort, land = key
            idxs = sorted(gruppen[key], key=lambda i: (punkte.loc[i, "datum"], i))
            folge = " → ".join(SYMBOL.get(punkte.loc[i, "farbe"], "⚪") for i in idxs)
            with st.container(border=True):
                if len(idxs) > 1:
                    st.markdown(f"**{ort}**, {land} · {len(idxs)} Einträge  \n{folge}")
                else:
                    st.markdown(f"{folge} **{ort}**, {land}")
                for pos, n in enumerate(idxs):
                    z = punkte.loc[n]
                    if pos > 0 or len(idxs) > 1:
                        st.divider()
                    if st.session_state["edit"] == n:
                        st.markdown(f"Eintrag vom {datum_de(z['datum'])} bearbeiten")
                        with st.form(f"edit_{n}_{ez}"):
                            ef = st.selectbox("Farbe", list(FARBEN), format_func=farb_text,
                                              index=list(FARBEN).index(z["farbe"]),
                                              key=f"ef_{n}_{ez}")
                            eu = st.selectbox("Ursache der Lage", list(URS), format_func=urs_text,
                                              index=list(URS).index(z["ursache"]) if z["ursache"] in URS else 0,
                                              key=f"eu_{n}_{ez}")
                            ed = st.date_input("Datum", value=datum_obj(z["datum"]), max_value=heute,
                                               format="DD.MM.YYYY", key=f"ed_{n}_{ez}")
                            en = st.text_area("Notiz", value=z["notiz"], height=130,
                                              key=f"en_{n}_{ez}")
                            el = st.text_input("Link", value=z["link"], max_chars=300,
                                               key=f"el_{n}_{ez}")
                            s = st.form_submit_button("💾 Änderung speichern")
                            a = st.form_submit_button("Abbrechen")
                        if s:
                            if len(en) > NOTIZ_MAX:
                                st.error(f"{len(en)} / {NOTIZ_MAX} Zeichen. Die Notiz ist "
                                         f"{len(en) - NOTIZ_MAX} Zeichen zu lang, es wurde nichts gespeichert.")
                            elif el.strip() and not re.match(r"^https?://", el.strip()):
                                st.warning("Der Link muss mit http:// oder https:// beginnen.")
                            else:
                                st.session_state["punkte"].loc[
                                    n, ["farbe", "datum", "notiz", "link", "bedeutung", "ursache"]] = [
                                    ef, ed.strftime("%Y-%m-%d"), en.strip(), el.strip(), bed(ef), eu]
                                st.session_state["edit"] = None
                                st.session_state["ez"] += 1
                                st.rerun()
                        if a:
                            st.session_state["edit"] = None
                            st.session_state["ez"] += 1
                            st.rerun()
                    else:
                        st.markdown(f"{SYMBOL.get(z['farbe'], '⚪')} **{datum_de(z['datum'])}** · {bed(z['farbe'])}")
                        if z["ursache"]:
                            st.caption(f"Ursache: {urs_text(z['ursache'])}")
                        if z["notiz"]:
                            st.write(z["notiz"].replace("\n", "  \n"))
                        if z["link"]:
                            st.markdown(f"[Artikel öffnen]({z['link']})")
                        if st.button("✏️ Bearbeiten", key=f"bea_{n}"):
                            st.session_state["edit"] = n
                            st.rerun()
                        if st.button("Entfernen", key=f"del_{n}"):
                            st.session_state["punkte"] = punkte.drop(index=n).reset_index(drop=True)
                            st.session_state["edit"] = None
                            st.rerun()

st.caption(f"Weltkarte {VERSION}")
