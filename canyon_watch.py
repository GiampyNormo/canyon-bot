#!/usr/bin/env python3
"""
Canyon stock watcher — Speedmax CF SLX 7 Di2
Configurazione: colore Glacier, telaio L, cockpit AeroShield taglia L/XL.

Ripercorre il configuratore di canyon.com come fa il sito (colore -> taglia ->
cockpit) e controlla se l'opzione "L/XL" è ancora disattivata (barrata).
Quando torna selezionabile manda un messaggio Telegram + notifica sul Mac.

Uso:
    python3 canyon_watch.py          # un controllo (da lanciare ogni 10 min)
    python3 canyon_watch.py --test   # invia una notifica di prova
"""

import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

# ----------------------------------------------------------------------------
# CONFIG
# ----------------------------------------------------------------------------
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "INCOLLA_QUI_IL_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "INCOLLA_QUI_IL_CHAT_ID")

BASE = "https://www.canyon.com"
PID = "4518"
STEP_URL = (f"{BASE}/on/demandware.store/Sites-RoW-Site/it_IT/"
            f"Product-IncludeNextComplexCustomizationStep?pid={PID}&firstLoad=1")
PRODUCT_URL = (f"{BASE}/it-it/bici-da-strada/bici-da-triathlon/speedmax/cf-slx/"
               f"speedmax-cf-slx-7-di2/{PID}.html?isComplexCustomization=true"
               "&co_RAHMENFARBE=R133_P03&co_RAHMENGROESSE=L")

# Percorso nel configuratore: Glacier -> L -> AeroShield -> estensioni Adjustable
PATH = ["R133_P03", "L", "AEROSHIELD", "UNISIZE"]
TARGET = "L/XL"  # taglia scocca cockpit
LABEL = "Speedmax CF SLX 7 Di2 · Glacier · L · cockpit L/XL"

STATE_FILE = Path(__file__).with_name(".canyon_state.json")
ERROR_ALERT_AFTER = 6  # errori consecutivi prima di avvisarti (~1 ora a 10 min)

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "it-IT,it;q=0.9,en;q=0.8",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": PRODUCT_URL,
}

# curl_cffi imita l'impronta TLS di Chrome: aiuta a non farsi bloccare da
# Cloudflare. Se non è installato si usa requests.
try:
    from curl_cffi import requests as http
    _KW = {"impersonate": "chrome"}
except ImportError:  # pragma: no cover
    import requests as http
    _KW = {}

SESSION = http.Session()


# ----------------------------------------------------------------------------
# Scraping
# ----------------------------------------------------------------------------
LI_RE = re.compile(r"<li\b([^>]*)>", re.S | re.I)
ATTR_RE = re.compile(r'([\w:-]+)\s*=\s*"([^"]*)"', re.S)


def fetch_step(url: str) -> str:
    """Scarica uno step del configuratore e restituisce l'HTML."""
    r = SESSION.get(url, headers=HEADERS, timeout=30, **_KW)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code} su {url[:120]}")
    text = r.text
    try:
        return "\n".join(json.loads(text)["steps"])
    except (ValueError, KeyError, TypeError):
        return text


def options(page_html: str):
    """Tutti gli <li> con data-option-value, come dict di attributi."""
    out = []
    for m in LI_RE.finditer(page_html):
        attrs = {k.lower(): html.unescape(v) for k, v in ATTR_RE.findall(m.group(1))}
        if "data-option-value" in attrs:
            out.append(attrs)
    return out


def find_option(page_html: str, value: str, need_url: bool = True):
    for a in options(page_html):
        if a.get("data-option-value") == value and (a.get("data-selection-url") or not need_url):
            return a
    return None


NAMES = {"R133_P03": "colore Glacier", "L": "telaio L",
         "AEROSHIELD": "cockpit AeroShield", "UNISIZE": "estensioni Adjustable",
         "L/XL": "cockpit L/XL"}


def is_disabled(opt: dict) -> bool:
    return "is-disabled" in opt.get("class", "").split()


def check():
    """Restituisce (disponibile, elenco delle parti esaurite).

    Disponibile solo se OGNI scelta del percorso (colore, taglia telaio,
    cockpit) è selezionabile, non solo l'ultima.
    """
    page = fetch_step(STEP_URL)
    missing = []
    for value in PATH:
        opt = find_option(page, value)
        if not opt:
            seen = sorted({a["data-option-value"] for a in options(page)})
            raise RuntimeError(f"opzione '{value}' non trovata (viste: {seen[:25]})")
        if is_disabled(opt):
            missing.append(NAMES.get(value, value))
        url = urllib.parse.urljoin(BASE, opt["data-selection-url"])
        time.sleep(1)  # gentile col server
        page = fetch_step(url)

    target = find_option(page, TARGET, need_url=False)
    if not target:
        raise RuntimeError(f"opzione cockpit '{TARGET}' non trovata")
    if is_disabled(target):
        missing.append(NAMES.get(TARGET, TARGET))
    return (not missing), missing


# ----------------------------------------------------------------------------
# Notifiche
# ----------------------------------------------------------------------------
def telegram(msg: str):
    if "INCOLLA" in TELEGRAM_TOKEN or "INCOLLA" in TELEGRAM_CHAT_ID:
        print("[telegram non configurato]", msg)
        return
    try:
        SESSION.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            data={"chat_id": TELEGRAM_CHAT_ID, "text": msg,
                  "disable_web_page_preview": "true"},
            timeout=20,
        )
    except Exception as e:  # noqa: BLE001
        print("Errore Telegram:", e)


def mac_notification(title: str, msg: str):
    if sys.platform != "darwin":
        return
    script = (f'display notification {json.dumps(msg)} '
              f'with title {json.dumps(title)} sound name "Glass"')
    subprocess.run(["osascript", "-e", script], check=False)


def notify(title: str, msg: str):
    telegram(f"{title}\n{msg}")
    mac_notification(title, msg)


# ----------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------
def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:  # noqa: BLE001
        return {"available": False, "errors": 0}


def main():
    if "--test" in sys.argv:
        notify("🧪 Test bot Canyon", f"Notifiche funzionanti.\n{LABEL}")
        return

    state = load_state()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        available, missing = check()
    except Exception as e:  # noqa: BLE001
        state["errors"] = state.get("errors", 0) + 1
        print(f"{now} ERRORE ({state['errors']}): {e}")
        if state["errors"] == ERROR_ALERT_AFTER:
            notify("⚠️ Bot Canyon in errore",
                   f"{state['errors']} controlli falliti di fila.\nUltimo errore: {e}")
        STATE_FILE.write_text(json.dumps(state))
        return

    state["errors"] = 0
    why = "" if available else " (esaurito: " + ", ".join(missing) + ")"
    print(f"{now} {'DISPONIBILE' if available else 'non disponibile'}{why}")

    if available and not state.get("available"):
        notify("🚴 Speedmax disponibile!",
               f"{LABEL} è di nuovo ordinabile.\n{PRODUCT_URL}")
    elif not available and state.get("available"):
        notify("Speedmax di nuovo esaurita",
               f"{LABEL} non è più disponibile{why}.")

    state["available"] = available
    STATE_FILE.write_text(json.dumps(state))


if __name__ == "__main__":
    main()
