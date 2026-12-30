# ============================================================
# Weltblick v0.1 (nicht getestet)
# Privat, nur auf Knopfdruck: Zusammenfassen · Einfacher erklären ·
# Vorlesen · Unterschiede zeigen. Nichts wird gespeichert (nur Sitzung).
# Secrets: GROQ_API_KEY, GUARDIAN_API_KEY (optional)
# ============================================================
import re, json, time, html, hashlib, asyncio
import urllib.request, urllib.parse
import xml.etree.ElementTree as ET
import streamlit as st
from groq import Groq

st.set_page_config(page_title="Weltblick", page_icon="🌍", layout="centered")

# ---------------- Quellen (feste Reihenfolge, neue Quelle = neuer Eintrag) ----------------
QUELLEN = [
    {"id": "tagesschau", "name": "Tagesschau", "sprache": "de"},
    {"id": "guardian", "name": "The Guardian", "sprache": "en"},
    {"id": "bbc", "name": "BBC World", "sprache": "en"},
]
TAGESSCHAU_RESSORTS = {"ausland", "inland", "wissen"}   # kein Sport, keine Wirtschaft/Börse
GUARDIAN_SECTIONS = "world|politics|science|environment"
BBC_FEED = "https://feeds.bbci.co.uk/news/world/rss.xml"
ANZAHL_NORMAL, ANZAHL_EINFACH = 10, 5
MAX_ZEICHEN_ARTIKEL = 6000
MAX_ZEICHEN_VERGLEICH = 3000
STIMME = "de-DE-KatjaNeural"
HEADERS = {"User-Agent": "Weltblick/0.1 (privat, nicht-kommerziell)"}

# ---------------- Abruf ----------------
def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

def strip_html(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()

def art_id(url):
    return hashlib.md5(url.encode()).hexdigest()[:10]

@st.cache_data(ttl=900, show_spinner=False)
def lade_tagesschau():
    try:
        data = json.loads(http_get("https://www.tagesschau.de/api2u/homepage/"))
        out = []
        for it in data.get("news", []):
            if it.get("type") not in (None, "story"):
                continue
            if (it.get("ressort") or "") not in TAGESSCHAU_RESSORTS:
                continue
            url = it.get("detailsweb") or it.get("shareURL")
            if not url or not it.get("title"):
                continue
            out.append({"id": art_id(url), "quelle": "tagesschau", "titel": it["title"],
                        "teaser": it.get("firstSentence") or "", "url": url,
                        "details": it.get("details"), "text": None, "sprache": "de"})
        return out, None
    except Exception as e:
        return [], f"Tagesschau nicht erreichbar ({e})"

@st.cache_data(ttl=900, show_spinner=False)
def lade_guardian(key):
    if not key:
        return [], "Guardian übersprungen (kein GUARDIAN_API_KEY in den Secrets)."
    try:
        q = urllib.parse.urlencode({"section": GUARDIAN_SECTIONS, "order-by": "newest",
                                    "page-size": 12, "show-fields": "trailText,bodyText",
                                    "api-key": key})
        data = json.loads(http_get("https://content.guardianapis.com/search?" + q))
        out = []
        for r in data.get("response", {}).get("results", []):
            f = r.get("fields", {})
            out.append({"id": art_id(r["webUrl"]), "quelle": "guardian",
                        "titel": r.get("webTitle", ""), "teaser": strip_html(f.get("trailText", "")),
                        "url": r["webUrl"], "details": None,
                        "text": strip_html(f.get("bodyText", "")) or None, "sprache": "en"})
        return out, None
    except Exception as e:
        return [], f"Guardian nicht erreichbar ({e})"

@st.cache_data(ttl=900, show_spinner=False)
def lade_bbc():
    try:
        root = ET.fromstring(http_get(BBC_FEED))
        out = []
        for it in root.iter("item"):
            url = (it.findtext("link") or "").strip()
            if not url:
                continue
            desc = strip_html(it.findtext("description") or "")
            out.append({"id": art_id(url), "quelle": "bbc", "titel": strip_html(it.findtext("title") or ""),
                        "teaser": desc, "url": url, "details": None,
                        "text": None, "sprache": "en"})
        return out, None
    except Exception as e:
        return [], f"BBC nicht erreichbar ({e})"

@st.cache_data(ttl=3600, show_spinner=False)
def lade_tagesschau_text(details_url):
    data = json.loads(http_get(details_url))
    teile = []
    for blk in data.get("content", []):
        if blk.get("type") in ("text", "headline", "box") and blk.get("value"):
            teile.append(strip_html(blk["value"]))
    return "\n\n".join(t for t in teile if t) or None

def artikel_text(a):
    """Bester verfügbarer Text. BBC liefert über den Feed nur den Teaser."""
    if a["text"]:
        return a["text"], False
    if a["quelle"] == "tagesschau" and a.get("details"):
        try:
            t = lade_tagesschau_text(a["details"])
            if t:
                return t, False
        except Exception:
            pass
    return (a["titel"] + ". " + a["teaser"]).strip(), True   # nur Teaser

# ---------------- Groq ----------------
def get_groq():
    return Groq(api_key=st.secrets["GROQ_API_KEY"])

@st.cache_data(ttl=600, show_spinner=False)
def groq_modell():
    prefs = ["llama-3.3-70b", "llama-4-maverick", "llama-4-scout", "gpt-oss-120b", "kimi-k2"]
    try:
        ids = [m.id for m in get_groq().models.list().data]
        ids = [i for i in ids if not any(x in i.lower() for x in ("whisper", "tts", "guard", "embed", "distil"))]
        for p in prefs:
            for i in ids:
                if p in i.lower():
                    return i
        return ids[0] if ids else "openai/gpt-oss-120b"
    except Exception:
        return "openai/gpt-oss-120b"

class GroqFehler(Exception):
    pass

def groq_chat(system, user, json_modus=False, max_tokens=900):
    kw = {"response_format": {"type": "json_object"}} if json_modus else {}
    letzte = None
    for versuch in range(2):
        try:
            r = get_groq().chat.completions.create(
                model=groq_modell(),
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                temperature=0.2, max_tokens=max_tokens, **kw)
            return r.choices[0].message.content
        except Exception as e:
            letzte = e
            time.sleep(4)
    msg = str(letzte)
    if "429" in msg or "rate" in msg.lower():
        raise GroqFehler("Groq ist gerade ausgelastet. Bitte eine Minute warten und nochmal drücken.")
    raise GroqFehler(f"Groq hat nicht geantwortet: {msg[:200]}")

SYS_ZUSAMMEN = (
    "Du fasst eine Nachrichtenmeldung auf Deutsch zusammen. Der Text kann Deutsch oder Englisch sein. "
    "Schreibe für das Vorlesen: kurze Sätze, keine Schachtelsätze, Abkürzungen ausschreiben. "
    "Beantworte nur, was im Text steht: Was ist passiert? Wo? Warum? "
    "Erfinde nichts. Steht etwas nicht im Text, schreibe 'Der Text sagt dazu nichts.' "
    "Keine Wertung, keine Meinung, keine Einleitung. Höchstens 6 Sätze. "
    "Zahlen und Verneinungen ('nicht', 'kein') genau übernehmen.")
SYS_EINFACH = (
    "Erkläre die Nachrichtenmeldung auf Deutsch in einfacher Sprache für jemanden ohne Vorwissen. "
    "Sehr kurze Sätze. Schwierige Wörter kurz in Klammern erklären. Jede Aussage muss aus dem Text stammen. "
    "Keine Wertung, nichts dazu erfinden. Höchstens 8 kurze Sätze. Verneinungen genau übernehmen.")
SYS_VERGLEICH = (
    "Du bekommst mehrere Meldungen zum selben Ereignis mit Nummern. Liste NUR inhaltliche Widersprüche "
    "(unterschiedliche Ursache, Ort, Ablauf, Täter, Folgen, Aussage) und separat abweichende Zahlen. "
    "Du entscheidest NIE, wer recht hat, und wertest nicht. Gibt es keine Widersprüche, gib leere Listen zurück. "
    "Antworte NUR mit JSON: {\"widersprueche\": [{\"thema\": \"..\", \"a_nr\": 1, \"a_deutsch\": \"..\", "
    "\"a_original\": \"wörtlicher Satz aus Meldung a_nr\", \"b_nr\": 2, \"b_deutsch\": \"..\", "
    "\"b_original\": \"wörtlicher Satz aus Meldung b_nr\"}], \"zahlen\": [{\"thema\": \"..\", \"angaben\": \"..\"}]}. "
    "'a_original' und 'b_original' müssen wörtlich im jeweiligen Text stehen.")

def repair_json(raw):
    s = re.sub(r"^```(json)?\s*|\s*```$", "", raw.strip(), flags=re.M)
    m = re.search(r"\{.*\}", s, flags=re.S)
    if not m:
        raise ValueError("Kein JSON")
    return re.sub(r",\s*([}\]])", r"\1", m.group(0))

# ---------------- Sprachausgabe (edge-tts, austauschbar) ----------------
def tts_bytes(text, voice, rate):
    import edge_tts
    async def run():
        com = edge_tts.Communicate(text, voice=voice, rate=rate)
        buf = bytearray()
        async for ch in com.stream():
            if ch["type"] == "audio":
                buf.extend(ch["data"])
        return bytes(buf)
    try:
        return asyncio.run(run())
    except RuntimeError:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(run())
        finally:
            loop.close()

# ---------------- Zustand ----------------
if "res" not in st.session_state:
    st.session_state.res = {}      # artikel-id -> {"sum","einfach","audio","hinweis"}
if "vergleich" not in st.session_state:
    st.session_state.vergleich = None

def R(aid):
    return st.session_state.res.setdefault(aid, {})

# ---------------- Kopf & Modus ----------------
einfach = st.toggle("Einfacher Modus", value=True, key="modus_einfach")
st.title("🌍 Weltblick")
st.caption("Lies zuerst selbst. Die Knöpfe helfen nur, wenn du sie drückst.")

css = "<style>.stButton>button{min-height:3rem;}"
if einfach:
    css += ".stButton>button{min-height:3.8rem;font-size:1.3rem;width:100%;} .stMarkdown p{font-size:1.2rem;line-height:1.6;}"
st.markdown(css + "</style>", unsafe_allow_html=True)

voice, rate = STIMME, "-10%"
if not einfach:
    with st.expander("Einstellungen"):
        voice = st.selectbox("Stimme", ["de-DE-KatjaNeural", "de-DE-ConradNeural", "de-DE-AmalaNeural",
                                        "de-DE-SeraphinaMultilingualNeural", "de-DE-FlorianMultilingualNeural"],
                             key="stimme")
        tempo = st.slider("Sprechtempo (%)", -30, 10, -10, 5, key="tempo")
        rate = f"{tempo:+d}%"

# ---------------- Artikel laden ----------------
guardian_key = st.secrets.get("GUARDIAN_API_KEY", "")
LADER = {"tagesschau": lade_tagesschau, "guardian": lambda: lade_guardian(guardian_key), "bbc": lade_bbc}
quellen_daten, ALLE = {}, {}
with st.spinner("Meldungen werden geladen …"):
    for q in QUELLEN:
        arts, fehler = LADER[q["id"]]()
        n = ANZAHL_EINFACH if einfach else ANZAHL_NORMAL
        quellen_daten[q["id"]] = (arts[:n], fehler)
        for a in arts:
            ALLE[a["id"]] = a

# ---------------- Aktionen ----------------
def mache_zusammenfassung(a):
    text, nur_teaser = artikel_text(a)
    R(a["id"])["hinweis"] = "Nur Titel und Teaser verfügbar, kein Volltext." if nur_teaser else ""
    R(a["id"])["sum"] = groq_chat(SYS_ZUSAMMEN, text[:MAX_ZEICHEN_ARTIKEL])

def mache_einfach(a):
    text, nur_teaser = artikel_text(a)
    R(a["id"])["hinweis"] = "Nur Titel und Teaser verfügbar, kein Volltext." if nur_teaser else ""
    R(a["id"])["einfach"] = groq_chat(SYS_EINFACH, text[:MAX_ZEICHEN_ARTIKEL])

def mache_audio(a):
    r = R(a["id"])
    if not r.get("sum") and not r.get("einfach"):
        mache_zusammenfassung(a)
    vorlese = r.get("einfach") or r.get("sum")
    r["audio"] = tts_bytes(vorlese, voice, rate)

def aktion(fn, a, label):
    try:
        with st.spinner(label):
            fn(a)
    except GroqFehler as e:
        st.warning(str(e))
    except Exception as e:
        R(a["id"])["audio"] = None
        st.warning(f"Das hat nicht geklappt: {str(e)[:200]}. Der Text steht trotzdem da.")

# ---------------- Anzeige ----------------
tabs = st.tabs([q["name"] for q in QUELLEN])
for tab, q in zip(tabs, QUELLEN):
    with tab:
        arts, fehler = quellen_daten[q["id"]]
        if fehler:
            st.info(fehler)
        for a in arts:
            with st.container(border=True):
                st.markdown(f"**{a['titel']}**")
                if a["teaser"]:
                    st.write(a["teaser"])
                st.markdown(f"[Original lesen]({a['url']})" + ("  ·  Sprache: Englisch" if a["sprache"] == "en" else ""))
                c1, c2, c3 = st.columns(3) if not einfach else (st.container(), st.container(), st.container())
                if c1.button("Auf Deutsch zusammenfassen", key=f"s_{a['id']}"):
                    aktion(mache_zusammenfassung, a, "Fasse zusammen …")
                if c2.button("Einfacher erklären", key=f"e_{a['id']}"):
                    aktion(mache_einfach, a, "Erkläre einfacher …")
                if c3.button("Vorlesen", key=f"v_{a['id']}"):
                    aktion(mache_audio, a, "Bereite Ton vor …")
                r = R(a["id"])
                if r.get("sum"):
                    st.markdown("**Zusammenfassung**")
                    st.write(r["sum"])
                if r.get("einfach"):
                    st.markdown("**Einfacher erklärt**")
                    st.write(r["einfach"])
                if r.get("hinweis"):
                    st.caption(r["hinweis"])
                if r.get("audio"):
                    st.audio(r["audio"], format="audio/mpeg")
                if not einfach:
                    st.checkbox("Zum Vergleichen wählen", key=f"cmp_{a['id']}")

# ---------------- Unterschiede zeigen ----------------
if not einfach:
    st.divider()
    st.subheader("Unterschiede zeigen")
    gewaehlt = [ALLE[k[4:]] for k, v in st.session_state.items()
                if k.startswith("cmp_") and v and k[4:] in ALLE]
    st.caption(f"{len(gewaehlt)} Meldung(en) gewählt. Wähle 2 bis 4 zum selben Ereignis.")
    if st.button("Unterschiede zeigen", disabled=not (2 <= len(gewaehlt) <= 4)):
        try:
            with st.spinner("Vergleiche …"):
                texte = {}
                teile = []
                for i, a in enumerate(gewaehlt, 1):
                    t, _ = artikel_text(a)
                    texte[i] = t[:MAX_ZEICHEN_VERGLEICH]
                    teile.append(f"MELDUNG {i} ({a['quelle']}):\n{texte[i]}")
                raw = groq_chat(SYS_VERGLEICH, "\n\n".join(teile), json_modus=True, max_tokens=1500)
                st.session_state.vergleich = {"data": json.loads(repair_json(raw)),
                                              "texte": texte, "arts": gewaehlt}
        except GroqFehler as e:
            st.warning(str(e))
        except Exception as e:
            st.warning(f"Vergleich fehlgeschlagen: {str(e)[:200]}")
    v = st.session_state.vergleich
    if v:
        d, texte, arts = v["data"], v["texte"], v["arts"]
        def quelle_von(nr):
            try:
                a = arts[int(nr) - 1]
                return f"[{a['quelle']}]({a['url']})", texte.get(int(nr), "")
            except Exception:
                return "?", ""
        wid = d.get("widersprueche", [])
        if not wid:
            st.success("Keine Widersprüche gefunden. Das heisst nicht, dass es keine gibt.")
        for w in wid:
            qa, ta = quelle_von(w.get("a_nr"))
            qb, tb = quelle_von(w.get("b_nr"))
            st.markdown(f"**{w.get('thema','')}**")
            ok_a = (w.get("a_original", "") or "x") in ta
            ok_b = (w.get("b_original", "") or "x") in tb
            st.write(f"{qa}: {w.get('a_deutsch','')}")
            st.caption(f"Original: {w.get('a_original','')}" + ("" if ok_a else "  (nicht wörtlich im Text gefunden, bitte im Original prüfen)"))
            st.write(f"{qb}: {w.get('b_deutsch','')}")
            st.caption(f"Original: {w.get('b_original','')}" + ("" if ok_b else "  (nicht wörtlich im Text gefunden, bitte im Original prüfen)"))
        for z in d.get("zahlen", []):
            st.caption(f"Zahlen ({z.get('thema','')}): {z.get('angaben','')}")
        st.caption("Die KI listet nur Unterschiede. Wer recht hat, entscheidest du.")

    with st.expander("Meine Gedanken dazu (nur in dieser Sitzung)"):
        st.text_area("Notiz", key="gedanken", label_visibility="collapsed")
