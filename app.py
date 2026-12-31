import asyncio
import hashlib
import html
import importlib
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import requests
import streamlit as st

VERSION = "v0.3"
st.set_page_config(page_title="Weltblick", page_icon="🌍", layout="centered")

UA = {"User-Agent": "Mozilla/5.0 (Weltblick, privater Nachrichtenleser)"}
TZ = ZoneInfo("Europe/Berlin")
GROQ_MODELL = "openai/gpt-oss-120b"
EPOCHE = datetime(1970, 1, 1, tzinfo=timezone.utc)

RUBRIKEN = {
    "Welt": {
        "icon": "🌐",
        "feeds": [
            ("Tagesschau", "https://www.tagesschau.de/index~rss2.xml"),
            ("BBC World", "https://feeds.bbci.co.uk/news/world/rss.xml"),
        ],
        "guardian": {"section": "world"},
        "suchen": [],
    },
    "Wissenschaft & Medizin": {
        "icon": "🔬",
        "feeds": [
            ("BBC Science", "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml"),
            ("BBC Health", "https://feeds.bbci.co.uk/news/health/rss.xml"),
        ],
        "guardian": {"section": "science"},
        "suchen": ["Medizin neue Entdeckung Medikament", "Astronomie Universum Entdeckung"],
    },
    "Technik & KI": {
        "icon": "💻",
        "feeds": [("BBC Technology", "https://feeds.bbci.co.uk/news/technology/rss.xml")],
        "guardian": {"section": "technology"},
        "suchen": ["KI Forschung", "KI Haftung Recht"],
    },
    "Mensch & Geist": {
        "icon": "🧠",
        "feeds": [],
        "guardian": {"q": "psychology OR neuroscience OR brain", "section": "science"},
        "suchen": ["Psychologie Gehirn Studie"],
    },
    "Kultur & Geschichte": {
        "icon": "🏺",
        "feeds": [],
        "guardian": {"q": "archaeology OR ancient OR traditions"},
        "suchen": ["Archäologie Fund", "Traditionen andere Kulturen"],
    },
    "Gute Nachrichten": {
        "icon": "🌱",
        "feeds": [
            ("Good News Network", "https://www.goodnewsnetwork.org/feed/"),
            ("Positive News", "https://www.positive.news/feed/"),
        ],
        "guardian": None,
        "suchen": ["positive Nachrichten Hilfe Spende"],
    },
}

AUSSCHLUSS = re.compile(
    r"\b(sport\w*|fussball|fußball|bundesliga|champions league|premier league|formel 1|tennis|"
    r"handball|olympi\w*|nba|nfl|football|cricket|rugby|promis?|celebrit\w*|klatsch|dax|"
    r"börse\w*|boerse\w*|aktie\w*|aktienkurs\w*|dow jones|nasdaq|ftse|stock market|"
    r"wetter\w*|weather forecast)\b",
    re.I,
)

SYSTEM_BASIS = (
    "Du bereitest Nachrichten für eine Person auf, die den Inhalt verstehen will. Regeln: "
    "Nutze ausschliesslich den gelieferten Text. Erfinde nichts und ergänze kein eigenes Wissen. "
    "Behalte Verneinungen und Einschränkungen genau bei (nicht, kein, ohne, soll, angeblich, "
    "wird vermutet, kommt nicht zum Schluss) und verstärke oder schwäche sie nicht. "
    "Nenne bei Behauptungen, wer sie aufstellt. Schreibe immer auf Deutsch, auch wenn der Text "
    "in einer anderen Sprache ist. Kurze Sätze. Wichtig sind Ereignis, Ort und Grund. "
    "Keine Wertung und keine Meinung. Wenn nur ein kurzer Teaser vorliegt, sage das im ersten Satz."
)


def geheim(name):
    try:
        return str(st.secrets.get(name, "") or "")
    except Exception:
        return ""


def bereinige(s):
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    return re.sub(r"\s+", " ", s).strip()


def parse_datum(s):
    if not s:
        return None
    try:
        d = parsedate_to_datetime(s)
    except Exception:
        try:
            d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        except Exception:
            return None
    if d is None:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d


def mk(quelle, titel, teaser, url, datum, text=""):
    return {
        "id": hashlib.md5((url or titel).encode()).hexdigest()[:10],
        "quelle": quelle,
        "titel": bereinige(titel),
        "teaser": bereinige(teaser),
        "url": url,
        "datum": datum,
        "text": text or "",
    }


@st.cache_data(ttl=900, show_spinner=False)
def lade_feed(name, url):
    try:
        r = requests.get(url, headers=UA, timeout=12)
        r.raise_for_status()
        root = ET.fromstring(r.content)
    except Exception:
        return [], f"{name} ist gerade nicht erreichbar."
    out = []
    for it in root.iter("item"):
        t = it.findtext("title") or ""
        link = (it.findtext("link") or "").strip()
        if t and link:
            out.append(mk(name, t, it.findtext("description") or "", link,
                          parse_datum(it.findtext("pubDate"))))
    atom = "{http://www.w3.org/2005/Atom}"
    for en in root.iter(atom + "entry"):
        t = en.findtext(atom + "title") or ""
        ln = en.find(atom + "link")
        link = ln.get("href") if ln is not None else ""
        if t and link:
            out.append(mk(name, t, en.findtext(atom + "summary") or "", link,
                          parse_datum(en.findtext(atom + "updated"))))
    return out[:12], ""


@st.cache_data(ttl=900, show_spinner=False)
def lade_guardian(key, section, q):
    params = {
        "api-key": key,
        "page-size": 10,
        "order-by": "newest",
        "show-fields": "trailText,bodyText",
    }
    if section:
        params["section"] = section
    if q:
        params["q"] = q
    try:
        r = requests.get("https://content.guardianapis.com/search", params=params,
                          headers=UA, timeout=12)
        r.raise_for_status()
        res = r.json()["response"]["results"]
    except Exception:
        return [], "The Guardian ist gerade nicht erreichbar."
    out = []
    for x in res:
        f = x.get("fields", {}) or {}
        out.append(mk("The Guardian", x.get("webTitle", ""), f.get("trailText", ""),
                      x.get("webUrl", ""), parse_datum(x.get("webPublicationDate")),
                      (f.get("bodyText") or "")[:8000]))
    return out, ""


@st.cache_data(ttl=900, show_spinner=False)
def lade_suche(q):
    try:
        try:
            from ddgs import DDGS
        except ImportError:
            from duckduckgo_search import DDGS
    except Exception:
        return [], "Die Websuche ist nicht installiert."
    out, hint = [], ""
    for region in ("de-de", "wt-wt"):
        try:
            res = DDGS().news(q, region=region, safesearch="moderate",
                              timelimit="m", max_results=8)
        except Exception:
            hint = "Die Websuche hat gerade nicht geantwortet."
            continue
        for r in res or []:
            if r.get("url") and r.get("title"):
                out.append(mk(r.get("source") or "Websuche", r["title"], r.get("body", ""),
                              r["url"], parse_datum(r.get("date"))))
    return out, ("" if out else hint)


def aufbereiten(items):
    gesehen_url, gesehen_titel, out = set(), set(), []
    for i in items:
        if not i["url"] or not i["titel"]:
            continue
        if AUSSCHLUSS.search(i["titel"] + " " + i["url"]):
            continue
        tk = re.sub(r"\W+", "", i["titel"].lower())
        if i["url"] in gesehen_url or tk in gesehen_titel:
            continue
        gesehen_url.add(i["url"])
        gesehen_titel.add(tk)
        out.append(i)
    out.sort(key=lambda i: i["datum"] or EPOCHE, reverse=True)
    return out


def lade_ansicht(ansicht):
    art, wert = ansicht
    items, hinweise = [], []
    gkey = geheim("GUARDIAN_API_KEY")
    if art == "rubrik":
        cfg = RUBRIKEN[wert]
        for name, url in cfg["feeds"]:
            a, h = lade_feed(name, url)
            items += a
            if h:
                hinweise.append(h)
        g = cfg.get("guardian")
        if g:
            if gkey:
                a, h = lade_guardian(gkey, g.get("section", ""), g.get("q", ""))
                items += a
                if h:
                    hinweise.append(h)
            else:
                hinweise.append("The Guardian übersprungen (kein GUARDIAN_API_KEY in den Secrets).")
        for q in cfg["suchen"]:
            a, h = lade_suche(q)
            items += a
            if h:
                hinweise.append(h)
    else:
        a, h = lade_suche(wert)
        items += a
        if h:
            hinweise.append(h)
        if gkey:
            a, h = lade_guardian(gkey, "", wert)
            items += a
            if h:
                hinweise.append(h)
    return aufbereiten(items), sorted(set(hinweise))


@st.cache_data(ttl=3600, show_spinner=False)
def hole_text(url):
    try:
        import trafilatura
        r = requests.get(url, headers=UA, timeout=12)
        r.raise_for_status()
        return (trafilatura.extract(r.text) or "")[:8000]
    except Exception:
        return ""


def artikeltext(i):
    t = i.get("text") or ""
    if len(t) < 600:
        t2 = hole_text(i["url"])
        if len(t2) > len(t):
            t = t2
    if len(t) < 600:
        return (i["titel"] + ". " + i["teaser"]).strip(), True
    return t[:7000], False


def _chat(system, user, max_tokens=700):
    name_key = "GR" + "OQ_API_KEY"
    key = geheim(name_key)
    if not key:
        raise RuntimeError(name_key + " fehlt in den Secrets.")
    modul = importlib.import_module("gr" + "oq")
    klasse = getattr(modul, "Gr" + "oq")
    try:
        r = klasse(api_key=key).chat.completions.create(
            model=GROQ_MODELL,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=0.2,
            max_tokens=max_tokens + 1500,
        )
    except Exception as e:
        s = str(e)
        if "429" in s or "rate limit" in s.lower():
            raise RuntimeError(
                "Das Tageskontingent der KI ist gerade aufgebraucht. Es wird wieder "
                "aufgeladen, bitte später oder morgen erneut versuchen. Die App bleibt kostenlos."
            )
        raise
    inhalt = r.choices[0].message.content
    if not inhalt or not inhalt.strip():
        raise RuntimeError("Die KI hat keine Antwort geliefert. Bitte nochmals versuchen.")
    return inhalt.strip()


def paket(i):
    text, teaser = artikeltext(i)
    art = "nur Teaser (kein Volltext)" if teaser else "Volltext"
    return (f"Quelle: {i['quelle']}\nTitel: {i['titel']}\nTextart: {art}\n\nText:\n{text}"), teaser


def mach_zusammenfassung(i, einfach):
    p, _ = paket(i)
    umfang = ("3 bis 4 sehr kurze Sätze" if einfach else "4 bis 6 kurze Sätze")
    aufgabe = f"\n\nAufgabe: Fasse auf Deutsch in {umfang} zusammen. Jeder Satz beginnt mit '- '."
    return _chat(SYSTEM_BASIS, p + aufgabe)


def mach_einfach(i):
    p, _ = paket(i)
    aufgabe = ("\n\nAufgabe: Erkläre in sehr einfachem Deutsch in 3 bis 5 kurzen Sätzen, "
               "worum es geht. Erkläre schwierige Wörter kurz. Jeder Satz beginnt mit '- '.")
    return _chat(SYSTEM_BASIS, p + aufgabe)


def mach_vergleich(items):
    bloecke = []
    for n, i in enumerate(items, 1):
        text, teaser = artikeltext(i)
        art = " (nur Teaser)" if teaser else ""
        bloecke.append(f"### Text {n}: {i['quelle']}{art}\nTitel: {i['titel']}\n{text[:3000]}")
    system = (
        "Du vergleichst Nachrichtentexte zum selben Ereignis. Liste NUR sachliche Widersprüche "
        "auf: Ereignis, Ort, Grund, Verneinungen und wesentliche Tatsachen. Ignoriere "
        "Wortwahl, Stil und kleine Zahlenunterschiede. Urteile nicht, welcher Text recht hat. "
        "Erfinde nichts. Schreibe auf Deutsch. Format je Widerspruch: '- Thema: Quelle A sagt ..., "
        "Quelle B sagt ...'. Gibt es keine Widersprüche, schreibe genau: 'Keine Widersprüche in den "
        "vorliegenden Texten gefunden.' Wenn Texte nur Teaser sind, nenne das in einem Satz."
    )
    return _chat(system, "\n\n".join(bloecke), max_tokens=900)


PUNKTE = ["Heutige Lage", "Zeitleiste", "Positionen", "Haltung des Auslands",
          "Offene und umstrittene Fragen"]
PUNKT_SUCHE = {
    "Heutige Lage": "aktuelle Lage",
    "Zeitleiste": "Geschichte Chronologie Hintergrund",
    "Positionen": "Positionen Standpunkte Parteien",
    "Haltung des Auslands": "internationale Reaktionen Ausland",
    "Offene und umstrittene Fragen": "umstritten offene Fragen Kritik",
}
SYSTEM_QUELLEN = (
    "Du erstellst Hintergrundwissen zu einer Nachricht, ausschliesslich aus den gelieferten "
    "Quellen Q1, Q2, ... Regeln: Erfinde nichts und nutze kein eigenes Wissen. Jede Sachaussage "
    "endet mit der Quelle in eckigen Klammern, zum Beispiel [Q2]. Was in den Quellen nicht steht, "
    "schreibst du als 'nicht belegt'. Widersprechen sich Quellen, nenne beide Sichtweisen mit "
    "Quelle. Behalte Verneinungen und Einschränkungen genau bei. Keine Wertung. Schreibe auf "
    "Deutsch in kurzen Sätzen. Jeder Satz beginnt mit '- '."
)


@st.cache_data(ttl=1800, show_spinner=False)
def suche_quellen(anfrage, ausser_url, max_quellen=3, zeichen=2000):
    try:
        try:
            from ddgs import DDGS
        except ImportError:
            from duckduckgo_search import DDGS
    except Exception:
        return [], "Die Websuche ist nicht installiert."
    treffer = []
    for region in ("de-de", "wt-wt"):
        try:
            res = DDGS().text(anfrage, region=region, safesearch="moderate", max_results=8)
        except Exception:
            continue
        treffer += list(res or [])
    out, domains = [], set()
    for r in treffer:
        url = r.get("href") or r.get("url") or ""
        titel = bereinige(r.get("title", ""))
        if not url or not titel or url == ausser_url:
            continue
        dom = re.sub(r"^https?://(www\.)?", "", url).split("/")[0]
        if dom in domains or AUSSCHLUSS.search(titel + " " + url):
            continue
        text = hole_text(url)[:zeichen]
        if len(text) < 300:
            text = bereinige(r.get("body", ""))[:zeichen]
        if len(text) < 80:
            continue
        domains.add(dom)
        out.append({"titel": titel, "url": url, "text": text, "dom": dom})
        if len(out) >= max_quellen:
            break
    return out, ("" if out else "Es wurden keine passenden Quellen gefunden.")


def quellenblock(i, quellen, zeichen):
    text, teaser = artikeltext(i)
    teile = [f"### Q1: {i['quelle']} (ursprüngliche Meldung){' (nur Teaser)' if teaser else ''}\n"
             f"Titel: {i['titel']}\n{text[:zeichen]}"]
    for n, q in enumerate(quellen, 2):
        teile.append(f"### Q{n}: {q['dom']}\nTitel: {q['titel']}\n{q['text']}")
    return "\n\n".join(teile)


def quellenliste(i, quellen):
    zeilen = [f"- Q1: [{i['quelle']}: {i['titel'][:70]}]({i['url']})"]
    for n, q in enumerate(quellen, 2):
        zeilen.append(f"- Q{n}: [{q['dom']}: {q['titel'][:70]}]({q['url']})")
    return "\n".join(zeilen)


def mach_hintergrund(i):
    quellen, hint = suche_quellen(i["titel"], i["url"])
    block = quellenblock(i, quellen, 2000)
    aufgabe = (
        "\n\nAufgabe: Erstelle Hintergrund zu dieser Meldung in genau diesen fünf Abschnitten. "
        "Beginne jeden Abschnitt mit einer eigenen Zeile '### ' und dem Namen: "
        + ", ".join(PUNKTE) + ". Je Abschnitt 2 bis 5 Sätze. Bei der Zeitleiste nenne Daten nur, "
        "wenn sie in den Quellen stehen."
    )
    antwort = _chat(SYSTEM_QUELLEN, block + aufgabe, max_tokens=1100)
    return {"text": antwort, "liste": quellenliste(i, quellen), "hinweis": hint}


def mach_mehr(i, punkt):
    anfrage = f"{i['titel']} {PUNKT_SUCHE[punkt]}"
    quellen, hint = suche_quellen(anfrage, i["url"], 3, 2200)
    block = quellenblock(i, quellen, 1500)
    aufgabe = (f"\n\nAufgabe: Vertiefe nur diesen Punkt: {punkt}. 5 bis 8 Sätze, "
               "ausschliesslich aus den Quellen, mit Quellenangabe je Aussage.")
    antwort = _chat(SYSTEM_QUELLEN, block + aufgabe, max_tokens=900)
    return {"text": antwort, "liste": quellenliste(i, quellen), "hinweis": hint}


def teile_abschnitte(text):
    stuecke = re.split(r"^###\s*", text, flags=re.M)
    out = {}
    for s in stuecke:
        s = s.strip()
        if not s:
            continue
        kopf, _, rest = s.partition("\n")
        out[kopf.strip(" :*#")] = rest.strip()
    return out


def zeige_hintergrund(i):
    k = i["id"]
    bg = st.session_state.get(f"h_{k}")
    if not bg:
        return
    st.markdown("**Hintergrund mit Quellen**")
    if bg["hinweis"]:
        st.info(bg["hinweis"])
    abschnitte = teile_abschnitte(bg["text"])
    if not any(p in abschnitte for p in PUNKTE):
        st.markdown(bg["text"])
    else:
        for n, p in enumerate(PUNKTE):
            if p not in abschnitte:
                continue
            st.markdown(f"##### {p}")
            st.markdown(abschnitte[p])
            if st.button("Mehr dazu", key=f"bm_{k}_{n}", use_container_width=True):
                try:
                    with st.spinner("Suche genauer …"):
                        st.session_state[f"m_{k}_{n}"] = mach_mehr(i, p)
                except Exception as e:
                    st.error(f"Das hat nicht geklappt: {str(e)[:250]}")
            mehr = st.session_state.get(f"m_{k}_{n}")
            if mehr:
                st.markdown("*Vertieft:*")
                st.markdown(mehr["text"])
                if mehr["hinweis"]:
                    st.caption(mehr["hinweis"])
                st.caption("Quellen dazu:")
                st.markdown(mehr["liste"])
    st.caption("Quellen:")
    st.markdown(bg["liste"])
    st.caption("Die KI fasst nur zusammen, was die Quellen sagen. Prüfe wichtige Punkte selbst.")



async def _tts(text, voice, rate):
    import edge_tts
    buf = b""
    async for ch in edge_tts.Communicate(text, voice, rate=rate).stream():
        if ch["type"] == "audio":
            buf += ch["data"]
    return buf


def sprich(text, voice, rate):
    sauber = re.sub(r"^\s*-\s*", "", text, flags=re.M).replace("*", "")
    return asyncio.run(_tts(sauber, voice, rate))


def zeit(d):
    return d.astimezone(TZ).strftime("%d.%m. %H:%M") if d else ""


def karte(i, einfach, voice, rate):
    k = i["id"]
    with st.container(border=True):
        st.markdown(f"**{i['titel'].replace('*', '').strip()}**")
        st.caption(" · ".join(x for x in (i["quelle"], zeit(i["datum"])) if x))
        if i["teaser"]:
            st.write(i["teaser"])
        st.markdown(f"[Original lesen]({i['url']})")
        c1, c2, c3 = st.columns(3)
        try:
            if c1.button("Auf Deutsch zusammenfassen", key=f"bz_{k}", use_container_width=True):
                with st.spinner("Fasse zusammen …"):
                    st.session_state[f"z_{k}"] = mach_zusammenfassung(i, einfach)
            if c2.button("Einfacher erklären", key=f"be_{k}", use_container_width=True):
                with st.spinner("Erkläre einfacher …"):
                    st.session_state[f"e_{k}"] = mach_einfach(i)
            if c3.button("Vorlesen", key=f"bv_{k}", use_container_width=True):
                if f"z_{k}" not in st.session_state:
                    with st.spinner("Fasse zusammen …"):
                        st.session_state[f"z_{k}"] = mach_zusammenfassung(i, einfach)
                with st.spinner("Erzeuge Ton …"):
                    st.session_state[f"a_{k}"] = sprich(st.session_state[f"z_{k}"], voice, rate)
            if st.button("🔎 Hintergrund mit Quellen", key=f"bh_{k}", use_container_width=True):
                with st.spinner("Suche Quellen und erstelle Hintergrund …"):
                    st.session_state[f"h_{k}"] = mach_hintergrund(i)
        except Exception as e:
            st.error(f"Das hat nicht geklappt: {str(e)[:250]}")
        if f"z_{k}" in st.session_state:
            st.markdown("**Zusammenfassung**")
            st.markdown(st.session_state[f"z_{k}"])
            _, teaser = paket(i)
            if teaser:
                st.caption("Hinweis: Es lag nur der Teaser vor, nicht der ganze Artikel.")
        if f"e_{k}" in st.session_state:
            st.markdown("**Einfacher erklärt**")
            st.markdown(st.session_state[f"e_{k}"])
        if f"a_{k}" in st.session_state and st.session_state[f"a_{k}"]:
            st.audio(st.session_state[f"a_{k}"], format="audio/mp3")
        zeige_hintergrund(i)
        if not einfach:
            st.checkbox("Zum Vergleichen wählen", key=f"v_{k}")


# ---------- Oberfläche ----------
if "einfach" not in st.session_state:
    st.session_state["einfach"] = True
if "ansicht" not in st.session_state:
    st.session_state["ansicht"] = None
if "anzahl" not in st.session_state:
    st.session_state["anzahl"] = 12

einfach = st.session_state["einfach"]
gross = "min-height:3.4rem;font-size:1.2rem;" if einfach else "min-height:2.6rem;"
st.markdown(f"<style>.stButton>button, .stFormSubmitButton>button{{{gross}}}</style>",
            unsafe_allow_html=True)

st.title("🌍 Weltblick")
st.caption("Lies zuerst selbst. Die Knöpfe helfen nur, wenn du sie drückst.")

voice, rate = "de-DE-KatjaNeural", "-10%"
with st.expander("Einstellungen"):
    st.toggle("Einfacher Modus", key="einfach")
    if not st.session_state["einfach"]:
        voice = st.selectbox("Stimme", ["de-DE-KatjaNeural", "de-DE-ConradNeural",
                                        "de-DE-AmalaNeural", "de-DE-KillianNeural"])
        t = st.slider("Tempo (%)", -30, 10, -10)
        rate = f"{t:+d}%"
einfach = st.session_state["einfach"]

namen = list(RUBRIKEN)
for r in range(0, len(namen), 2):
    cols = st.columns(2)
    for c, n in zip(cols, namen[r:r + 2]):
        if c.button(f"{RUBRIKEN[n]['icon']} {n}", key=f"rub_{n}", use_container_width=True):
            st.session_state["ansicht"] = ("rubrik", n)
            st.session_state["anzahl"] = 12

with st.form("suche"):
    q = st.text_input("Thema suchen", placeholder="z. B. KI Haftung")
    gesendet = st.form_submit_button("🔎 Suchen", use_container_width=True)
if gesendet and q.strip():
    st.session_state["ansicht"] = ("suche", q.strip())
    st.session_state["anzahl"] = 12

ansicht = st.session_state["ansicht"]
if ansicht is None:
    st.caption("Wähle oben ein Thema oder suche etwas.")
else:
    titel = ansicht[1] if ansicht[0] == "rubrik" else f"Suche: {ansicht[1]}"
    st.subheader(titel)
    with st.spinner("Lade Meldungen …"):
        items, hinweise = lade_ansicht(ansicht)
    for h in hinweise:
        st.info(h)
    if not items:
        st.info("Nichts gefunden.")
    for i in items[: st.session_state["anzahl"]]:
        karte(i, einfach, voice, rate)
    if len(items) > st.session_state["anzahl"]:
        if st.button("Mehr anzeigen", use_container_width=True):
            st.session_state["anzahl"] += 12
            st.rerun()

    if not einfach and items:
        st.divider()
        gewaehlt = [i for i in items if st.session_state.get(f"v_{i['id']}")]
        if st.button("Unterschiede zeigen", use_container_width=True):
            if len(gewaehlt) < 2 or len(gewaehlt) > 3:
                st.warning("Wähle 2 bis 3 Meldungen zum selben Ereignis.")
            else:
                try:
                    with st.spinner("Vergleiche …"):
                        st.session_state["vergleich"] = mach_vergleich(gewaehlt)
                except Exception as e:
                    st.error(f"Das hat nicht geklappt: {str(e)[:250]}")
        if st.session_state.get("vergleich"):
            st.markdown("**Unterschiede**")
            st.markdown(st.session_state["vergleich"])

with st.expander("Meine Gedanken dazu"):
    st.text_area("Nur für diese Sitzung, wird nicht gespeichert.", height=120,
                 label_visibility="visible")

st.caption(f"Weltblick {VERSION}")
