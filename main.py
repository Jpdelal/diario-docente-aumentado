#!/usr/bin/env python3
"""
Diario Docente Aumentado
Pipeline editorial automatizado (Fases A - E):
  A. Ingesta determinista (Telegram, RSS, Web, Gmail JSON) y deduplicación
  B. Curaduría y redacción mediante una única llamada a gemini-3.5-flash-lite
  C. Generación de diagramas SVG paramétricos (sin SVG generado por IA)
  D. Renderizado estático (index.html, ediciones/, hemeroteca.html, es/index.html, feed.xml)
  E. Publicación en Slack (Block Kit + Cápsula WhatsApp en texto plano)
"""

from __future__ import annotations

import calendar
import html
import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse
from xml.sax.saxutils import escape as xml_escape

import feedparser
import requests
from bs4 import BeautifulSoup
from google import genai
from google.genai import types
from jinja2 import Environment, FileSystemLoader, select_autoescape

try:
    from zoneinfo import ZoneInfo

    LOCAL_TZ = ZoneInfo(os.getenv("EDITION_TIMEZONE", "America/Guayaquil"))
except Exception:
    LOCAL_TZ = timezone(timedelta(hours=-5))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("diario_docente_aumentado")

ROOT_DIR = Path(__file__).resolve().parent
SOURCES_FILE = ROOT_DIR / "sources.json"
SEEN_URLS_FILE = ROOT_DIR / "seen_urls.json"
EDICIONES_DIR = ROOT_DIR / "ediciones"
ES_DIR = ROOT_DIR / "es"

SITE_URL = (
    os.getenv("SITE_URL", "https://jpdelal.github.io/diario-docente-aumentado/").rstrip(
        "/"
    )
    + "/"
)

# Comunidad El Docente Aumentado: el Diario se integra con el libro, el curso
# y el sitio del movimiento. Todos los enlaces salientes llevan UTM para medir
# en Mentinno Academy y en el sitio qué visitas e inscripciones llegan del Diario.
SITIO_MOVIMIENTO_URL = "https://docenteaumentado.delalcazarponce.com/"
CURSO_URL = "https://academy.mentinno.com/curso/el-docente-aumentado-como-ser-el-mejor-docente"
# Comunidad de participación. Si el enlace de invitación de Slack vence, se cambia solo aquí.
# TELEGRAM_COMUNIDAD_URL vacío oculta el enlace de Telegram en web y correo.
SLACK_COMUNIDAD_URL = os.getenv(
    "SLACK_COMUNIDAD_URL",
    "https://join.slack.com/t/inteligenciadocente/shared_invite/zt-4goww4mo1-VR3thS5RLNHQ66m8KEPEWw",
)
TELEGRAM_COMUNIDAD_URL = os.getenv("TELEGRAM_COMUNIDAD_URL", "https://t.me/ChatGPTedu")
DESTINOS_COMUNIDAD = {
    "curso": (CURSO_URL, ""),
    "libro": (SITIO_MOVIMIENTO_URL, "libro"),
    "comprar": (SITIO_MOVIMIENTO_URL, "comprar"),
    "movimiento": (SITIO_MOVIMIENTO_URL, "propuesta"),
    "comunidad-sitio": (SITIO_MOVIMIENTO_URL, "comunidad"),
}
ESTRATEGIAS_LIBRO = (
    "Mentor de lo humano",
    "Escepticismo experto",
    "Evaluaciones auténticas",
    "Sintaxis de la IA",
    "Equipos profesionales",
    "Docente aumentado",
)


def enlace_comunidad(destino: str, medio: str, contenido: str) -> str:
    """URL del libro, el curso o el movimiento con UTM (medio: web | email | hemeroteca)."""
    base, ancla = DESTINOS_COMUNIDAD[destino]
    # Desde la web del Diario, el sitio del movimiento comparte propiedad GA4: sin UTM,
    # porque sobrescribirían el origen real de la visita. Academy es otra propiedad.
    if medio != "email" and base == SITIO_MOVIMIENTO_URL:
        return base + (f"#{ancla}" if ancla else "")
    if medio != "email":
        contenido = f"{medio}-{contenido}"
        medio = "referral"
    query = urlencode(
        {
            "utm_source": "diario-docente-aumentado",
            "utm_medium": medio,
            "utm_campaign": "comunidad-docente-aumentado",
            "utm_content": contenido,
        }
    )
    return f"{base}?{query}" + (f"#{ancla}" if ancla else "")


def limpiar_fuente(nombre: str) -> str:
    """Los boletines de Substack firman 'Autor from Publicación': se muestra 'Autor, Publicación'."""
    nombre = re.sub(r"\s+from\s+", ", ", re.sub(r"\s+", " ", nombre).strip())
    return re.sub(r"^Telegram (?=[A-Za-z])", "Telegram @", nombre)


TILDES = {
    "analisis": "análisis", "critico": "crítico", "critica": "crítica", "didactico": "didáctico",
    "didactica": "didáctica", "ensenanza": "enseñanza", "ensenar": "enseñar", "guia": "guía",
    "guias": "guías", "pedagogico": "pedagógico", "pedagogica": "pedagógica", "pedagogicos": "pedagógicos",
    "pedagogicas": "pedagógicas", "academico": "académico", "academica": "académica", "practicas": "prácticas",
    "tecnologia": "tecnología", "tecnologias": "tecnologías", "metodologia": "metodología", "autentica": "auténtica",
    "unesco": "UNESCO", "ocde": "OCDE",
    "cientifica": "científica", "cientifico": "científico", "cientificas": "científicas", "cientificos": "científicos", "practico": "práctico", "practica": "práctica",
    "practicos": "prácticos", "monografico": "monográfico", "automatico": "automático", "automatica": "automática", "automaticos": "automáticos", "automaticas": "automáticas",
    "actua": "actúa", "limites": "límites", "calculo": "cálculo", "calculos": "cálculos", "metodo": "método", "metodos": "métodos",
    "basico": "básico", "basica": "básica", "rapido": "rápido", "rapida": "rápida", "tecnica": "técnica", "tecnicas": "técnicas",
    "tecnico": "técnico", "estadistica": "estadística", "politica": "política", "politicas": "políticas", "economia": "economía", "diagnostico": "diagnóstico",
    "logico": "lógico", "logicos": "lógicos", "logica": "lógica", "etico": "ético", "etica": "ética", "eticos": "éticos",
    "eticas": "éticas", "historico": "histórico", "area": "área", "areas": "áreas", "facil": "fácil", "dificil": "difícil",
    "util": "útil", "utiles": "útiles", "ademas": "además", "tambien": "también", "proposito": "propósito", "numero": "número",
    "rubrica": "rúbrica", "rubricas": "rúbricas", "modulo": "módulo", "modulos": "módulos", "hipotesis": "hipótesis", "sintesis": "síntesis",
    "exito": "éxito", "ultimo": "último", "ultima": "última", "ultimos": "últimos", "ultimas": "últimas", "minimo": "mínimo",
    "maximo": "máximo", "graficos": "gráficos", "grafico": "gráfico", "criticos": "críticos", "criticas": "críticas", "academicos": "académicos",
    "academicas": "académicas", "didacticas": "didácticas", "didacticos": "didácticos", "autenticas": "auténticas", "autentico": "auténtico", "autenticos": "auténticos",
    "energia": "energía", "despues": "después", "segun": "según", "asi": "así",
}


def corregir_tildes(texto: str) -> str:
    """Repara palabras que el modelo a veces escribe sin tilde ('educacion', 'ensenanza')."""
    def arreglar(m: re.Match[str]) -> str:
        palabra = m.group(0)
        nueva = TILDES.get(palabra.lower())
        if nueva is None:
            if palabra.endswith("cion"):
                return palabra[:-3] + "ión"
            # '-sion' con mayúscula a mitad de frase suele ser un nombre propio en inglés (Vision, Fusion).
            if re.search(r"[^s]sion$", palabra) and (palabra.islower() or m.start() == 0):
                return palabra[:-3] + "ión"
            return palabra
        return nueva[0].upper() + nueva[1:] if palabra[0].isupper() else nueva

    # No toca palabras con @, puntos o barras (usuarios, dominios y direcciones).
    return re.sub(r"(?<![\w@./-])[a-zA-Z]+(?![\w@/-]|\.\w)", arreglar, texto)


def _clave_estrategia(texto: str) -> str:
    import unicodedata

    plano = unicodedata.normalize("NFD", texto or "")
    plano = "".join(c for c in plano if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", plano.lower()).strip()


_ESTRATEGIAS_POR_CLAVE = {_clave_estrategia(e): e for e in ESTRATEGIAS_LIBRO}


def normalizar_estrategia(valor: Any) -> str:
    """Devuelve el nombre canónico de una de las seis estrategias del libro, o vacío."""
    return _ESTRATEGIAS_POR_CLAVE.get(_clave_estrategia(str(valor or "")), "")


USER_AGENT = "Mozilla/5.0 (compatible; DiarioDocenteAumentado/1.0)"
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
RSS_READER_USER_AGENT = "FeedFetcher-DiarioDocenteAumentado/1.0 (+https://jpdelal.github.io/diario-docente-aumentado/)"

REQUEST_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
    "Accept-Language": "es-419,es;q=0.9,en;q=0.8",
}
HTTP_TIMEOUT = 15
HTTP_SESSION = requests.Session()

TRACKING_QUERY_PARAMS = {
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "igshid",
    "ref",
    "ref_src",
}

NON_ARTICLE_URL_PATTERNS = (
    "unsubscribe",
    "optout",
    "opt-out",
    "manage-preferences",
    "preferences",
    "fonts.googleapis.com",
    "fonts.gstatic.com",
    "w3.org/",
    "schema.org/",
    "mail.google.com",
    "list-manage.com/unsubscribe",
)
NON_ARTICLE_EXTENSIONS = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
    ".ico",
    ".css",
    ".js",
    ".woff",
    ".woff2",
)

TELEGRAM_WINDOW_HOURS = 48
TELEGRAM_MAX_PER_CHANNEL = 10  # con el filtro de novedad, más margen para hallar piezas nuevas
TELEGRAM_MIN_TEXT_NO_LINK = 400
RSS_WINDOW_DAYS = 7
RSS_MAX_ENTRIES_PER_FEED = 3
MAX_TEXT_CHARS = 1400
MAX_ITEMS_FOR_LLM = 25
MIN_ITEMS_TARGET = 6
SEEN_RETENTION_DAYS = 180  # ningún enlace publicado vuelve a salir en 180 días

VALID_SVG_TYPES = ("tres_niveles", "circulo_central", "dos_nodos", "caja_dato")

SPANISH_WEEKDAYS = (
    "Lunes",
    "Martes",
    "Miércoles",
    "Jueves",
    "Viernes",
    "Sábado",
    "Domingo",
)
SPANISH_MONTHS = (
    "",
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)

# Paleta oficial para diagramas SVG paramétricos
def format_spanish_date(dt: datetime) -> str:
    weekday = SPANISH_WEEKDAYS[dt.weekday()]
    month = SPANISH_MONTHS[dt.month]
    return f"{weekday}, {dt.day} de {month} de {dt.year}"


def normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def truncate_text(text: str, max_chars: int = MAX_TEXT_CHARS) -> str:
    cleaned = normalize_whitespace(text)
    if len(cleaned) <= max_chars:
        return cleaned
    cut = cleaned[:max_chars].rsplit(" ", 1)[0].strip()
    return cut if cut else cleaned[:max_chars].strip()


def clean_html_to_text(raw_html: str) -> str:
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    return normalize_whitespace(soup.get_text(" ", strip=True))


def is_valid_http_url(url: str | None) -> bool:
    if not url or not isinstance(url, str):
        return False
    url = url.strip()
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def is_external_telegram_link(url: str) -> bool:
    if not is_valid_http_url(url):
        return False
    host = (urlparse(url).hostname or "").lower()
    return host not in ("t.me", "telegram.me", "telegram.dog")


def canonicalize_url(url: str) -> str:
    """Normaliza una URL para deduplicación sin alterar parámetros funcionales."""
    if not is_valid_http_url(url):
        return (url or "").strip()
    parsed = urlparse(url.strip())
    kept_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_QUERY_PARAMS
    ]
    clean_path = parsed.path.rstrip("/") or "/"
    return urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            clean_path,
            "",
            urlencode(kept_query, doseq=True),
            "",
        )
    )


def is_likely_article_url(url: str) -> bool:
    if not is_valid_http_url(url):
        return False
    low = url.lower()
    if any(pattern in low for pattern in NON_ARTICLE_URL_PATTERNS):
        return False
    path_low = (urlparse(url).path or "").lower()
    if any(path_low.endswith(ext) for ext in NON_ARTICLE_EXTENSIONS):
        return False
    return True


def _headers_for_profile(kind: str, profile: str) -> dict[str, str]:
    if kind == "rss":
        accept = "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.5"
    elif kind == "json":
        accept = "application/json, text/plain;q=0.8, */*;q=0.5"
    else:
        accept = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"

    if profile == "default":
        return {
            "User-Agent": USER_AGENT,
            "Accept": accept,
            "Accept-Language": "es-419,es;q=0.9,en;q=0.8",
        }
    if profile == "browser":
        headers = {
            "User-Agent": BROWSER_USER_AGENT,
            "Accept": accept,
            "Accept-Language": "en-US,en;q=0.9,es;q=0.8",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        }
        if kind != "json":
            headers["Upgrade-Insecure-Requests"] = "1"
        return headers
    return {
        "User-Agent": RSS_READER_USER_AGENT,
        "Accept": accept,
        "Accept-Language": "en-US,en;q=0.9,es;q=0.8",
    }


def fetch_http(url: str, kind: str = "html") -> requests.Response:
    """Realiza GET con reintento automático ante 403/406/429/5xx cambiando perfil de cabeceras."""
    profiles = ["default", "browser", "reader"] if kind == "rss" else ["default", "browser"]
    last_exc: Exception | None = None
    last_resp: requests.Response | None = None

    for attempt_idx, profile in enumerate(profiles):
        if attempt_idx > 0:
            time.sleep(1.2 * attempt_idx)
        try:
            resp = HTTP_SESSION.get(
                url,
                headers=_headers_for_profile(kind, profile),
                timeout=HTTP_TIMEOUT,
                allow_redirects=True,
            )
            last_resp = resp
            if resp.status_code < 400:
                return resp
            if resp.status_code in (403, 406, 429, 500, 502, 503, 504):
                logger.info(
                    "HTTP %d en %s (perfil=%s); intentando siguiente perfil.",
                    resp.status_code,
                    url,
                    profile,
                )
                continue
            resp.raise_for_status()
        except requests.RequestException as exc:
            last_exc = exc
            logger.info(
                "Error HTTP en %s (perfil=%s): %s", url, profile, exc
            )

    if last_resp is not None:
        last_resp.raise_for_status()
    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f"No se pudo descargar {url}")


def parse_iso_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


# =============================================================================
# FASE A: INGESTA Y PRE-FILTRADO DETERMINISTA (SIN IA)
# =============================================================================


def fetch_telegram_channel(
    channel: str, now_utc: datetime, diag: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    url = f"https://t.me/s/{channel}"
    resp = fetch_http(url, kind="html")

    soup = BeautifulSoup(resp.text, "html.parser")
    cutoff = now_utc - timedelta(hours=TELEGRAM_WINDOW_HOURS)
    items: list[dict[str, Any]] = []

    wraps = soup.select("div.tgme_widget_message_wrap")
    in_window = 0
    latest_dt: datetime | None = None

    for wrap in wraps:
        time_tag = wrap.select_one("time[datetime]")
        if not time_tag or not time_tag.get("datetime"):
            continue
        msg_dt = parse_iso_datetime(time_tag.get("datetime"))
        if not msg_dt:
            continue
        if latest_dt is None or msg_dt > latest_dt:
            latest_dt = msg_dt
        if msg_dt < cutoff:
            continue
        in_window += 1

        date_link = wrap.select_one("a.tgme_widget_message_date")
        msg_url = (
            date_link.get("href", "").strip()
            if date_link and date_link.get("href")
            else ""
        )

        text_parts: list[str] = []
        text_div = wrap.select_one("div.tgme_widget_message_text")
        if text_div:
            text_parts.append(normalize_whitespace(text_div.get_text(" ", strip=True)))

        preview_title = wrap.select_one("div.tgme_widget_message_link_preview_title")
        preview_desc = wrap.select_one("div.tgme_widget_message_link_preview_description")
        if preview_title:
            pt = normalize_whitespace(preview_title.get_text(" ", strip=True))
            if pt and pt not in " ".join(text_parts):
                text_parts.append(pt)
        if preview_desc:
            pd = normalize_whitespace(preview_desc.get_text(" ", strip=True))
            if pd and pd not in " ".join(text_parts):
                text_parts.append(pd)

        text = normalize_whitespace(" ".join(p for p in text_parts if p))
        if not text:
            continue

        external_links: list[str] = []
        link_anchors: list[Any] = []
        if text_div:
            link_anchors.extend(text_div.select("a[href]"))
        link_anchors.extend(
            wrap.select(
                "a.tgme_widget_message_link_preview[href], a.tgme_widget_message_inline_button[href]"
            )
        )
        for anchor in link_anchors:
            href = (anchor.get("href") or "").strip()
            if is_external_telegram_link(href) and href not in external_links:
                external_links.append(href)

        # Filtro determinista: al menos 1 enlace externo o > 120 caracteres
        if not external_links and len(text) <= 120:
            continue

        primary_url = external_links[0] if external_links else msg_url
        if not is_valid_http_url(primary_url):
            continue

        extra_urls = [u for u in ([msg_url] + external_links) if is_valid_http_url(u)]
        title_snippet = truncate_text(text, 110)

        items.append(
            {
                "source_type": "telegram",
                "source_name": f"Telegram @{channel}",
                "title": title_snippet,
                "url": primary_url,
                "extra_urls": list(dict.fromkeys(extra_urls)),
                "published_at": msg_dt.isoformat(),
                "content": truncate_text(text, MAX_TEXT_CHARS),
            }
        )

    latest_label = latest_dt.strftime("%Y-%m-%d %H:%M UTC") if latest_dt else "sin fecha"
    logger.info(
        "Telegram @%s: wraps=%d, en_%dh=%d, retenidos=%d, ultimo_post=%s",
        channel,
        len(wraps),
        TELEGRAM_WINDOW_HOURS,
        in_window,
        len(items),
        latest_label,
    )
    if diag is not None:
        diag["note"] = (
            f"wraps={len(wraps)}, en {TELEGRAM_WINDOW_HOURS}h={in_window}, "
            f"último={latest_label}"
        )

    items.sort(key=lambda x: x["published_at"], reverse=True)
    return items



def telegram_api_configured() -> bool:
    return all(
        (os.getenv(k) or "").strip()
        for k in ("TELEGRAM_API_ID", "TELEGRAM_API_HASH", "TELEGRAM_SESSION")
    )


def fetch_telegram_via_api(
    channels: list[str], now_utc: datetime
) -> dict[str, tuple[list[dict[str, Any]], str]]:
    """Lee canales y grupos (también privados o sin vista web) con la cuenta del editor.

    Usa la API oficial de Telegram (Telethon) con una sesión guardada como secret.
    Devuelve, por canal, (ítems, nota de diagnóstico). Solo lectura.
    """
    from telethon.sessions import StringSession
    from telethon.sync import TelegramClient
    from telethon.tl.types import MessageEntityTextUrl, MessageEntityUrl

    cutoff = now_utc - timedelta(hours=TELEGRAM_WINDOW_HOURS)
    results: dict[str, tuple[list[dict[str, Any]], str]] = {}

    client = TelegramClient(
        StringSession(os.environ["TELEGRAM_SESSION"].strip()),
        int(os.environ["TELEGRAM_API_ID"].strip()),
        os.environ["TELEGRAM_API_HASH"].strip(),
    )
    client.connect()
    try:
        if not client.is_user_authorized():
            raise RuntimeError("La sesión de Telegram no está autorizada; regenera TELEGRAM_SESSION.")
        if any(str(c).lstrip("-").isdigit() for c in channels):
            client.get_dialogs()  # carga en caché los grupos sin @usuario (id numérico)
        for channel in channels:
            items: list[dict[str, Any]] = []
            in_window = 0
            latest: datetime | None = None
            try:
                ref = int(channel) if str(channel).lstrip("-").isdigit() else channel
                entity = client.get_entity(ref)
                username = getattr(entity, "username", None) or channel
                for msg in client.iter_messages(entity, limit=150):
                    msg_dt = msg.date.astimezone(timezone.utc) if msg.date else None
                    if not msg_dt:
                        continue
                    latest = latest or msg_dt
                    if msg_dt < cutoff:
                        break
                    in_window += 1
                    text = normalize_whitespace(msg.message or "")
                    links: list[str] = []
                    for ent, inner in msg.get_entities_text() if msg.entities else []:
                        if isinstance(ent, MessageEntityTextUrl):
                            links.append(ent.url)
                        elif isinstance(ent, MessageEntityUrl):
                            links.append(inner)
                    webpage = getattr(getattr(msg, "media", None), "webpage", None)
                    wp_url = getattr(webpage, "url", None)
                    if wp_url:
                        links.append(wp_url)
                        extra = " ".join(
                            normalize_whitespace(str(getattr(webpage, k, "") or ""))
                            for k in ("title", "description")
                        )
                        if extra.strip() and extra.strip() not in text:
                            text = normalize_whitespace(f"{text} {extra}")
                    links = [
                        u.strip()
                        for u in dict.fromkeys(links)
                        if is_external_telegram_link(u.strip()) and is_likely_article_url(u.strip())
                    ]
                    # En grupos abundan preguntas y conversación: solo entran mensajes con enlace
                    # externo o aportes largos y sustantivos, y nunca respuestas sin enlace.
                    if not text:
                        continue
                    if not links and (len(text) < TELEGRAM_MIN_TEXT_NO_LINK or msg.reply_to):
                        continue
                    msg_url = f"https://t.me/{username}/{msg.id}"
                    primary = links[0] if links else msg_url
                    items.append(
                        {
                            "source_type": "telegram",
                            "source_name": f"Telegram @{username}",
                            "title": truncate_text(text, 110),
                            "url": primary,
                            "extra_urls": list(dict.fromkeys([msg_url] + links)),
                            "published_at": msg_dt.isoformat(),
                            "content": truncate_text(text, MAX_TEXT_CHARS),
                        }
                    )
                # Fuera lo ya publicado antes de recortar, para que el cupo quede para piezas nuevas.
                ya_publicadas = {canonicalize_url(u) for u in load_seen_urls()}
                items = [it for it in items if canonicalize_url(it["url"]) not in ya_publicadas]
                # Prioriza aportes con enlace y más contexto; limita el peso de cada grupo.
                items.sort(
                    key=lambda it: (len(it["extra_urls"]) > 1, len(it["content"])), reverse=True
                )
                kept = items[:TELEGRAM_MAX_PER_CHANNEL]
                label = latest.strftime("%Y-%m-%d %H:%M UTC") if latest else "sin mensajes"
                results[channel] = (
                    kept,
                    f"API: en {TELEGRAM_WINDOW_HOURS}h={in_window}, útiles={len(items)}, último={label}",
                )
            except Exception as exc:  # canal concreto inaccesible
                results[channel] = ([], f"API ERROR: {truncate_text(str(exc), 110)}")
    finally:
        client.disconnect()
    return results


def _fetch_substack_api_fallback(
    feed_url: str, name: str, now_utc: datetime
) -> list[dict[str, Any]]:
    parsed_url = urlparse(feed_url)
    host = (parsed_url.hostname or "").lower()
    if not host.endswith("substack.com"):
        return []

    api_url = f"https://{host}/api/v1/posts?limit=5"
    resp = fetch_http(api_url, kind="json")
    posts = resp.json()
    if not isinstance(posts, list):
        return []

    cutoff = now_utc - timedelta(days=RSS_WINDOW_DAYS)
    candidates: list[tuple[datetime, dict[str, Any]]] = []

    for post in posts:
        if not isinstance(post, dict):
            continue
        post_dt = parse_iso_datetime(str(post.get("post_date") or "")) or now_utc
        if post_dt < cutoff:
            continue
        link = str(post.get("canonical_url") or "").strip()
        if not is_valid_http_url(link):
            slug = str(post.get("slug") or "").strip()
            if slug:
                link = f"https://{host}/p/{slug}"
        if not is_valid_http_url(link):
            continue

        title = normalize_whitespace(str(post.get("title") or name))
        body_raw = str(
            post.get("truncated_body_text")
            or post.get("description")
            or post.get("subtitle")
            or ""
        )
        clean_body = truncate_text(clean_html_to_text(body_raw), MAX_TEXT_CHARS) or title

        candidates.append(
            (
                post_dt,
                {
                    "source_type": "rss",
                    "source_name": name,
                    "title": title,
                    "url": link,
                    "extra_urls": [link],
                    "published_at": post_dt.isoformat(),
                    "content": clean_body,
                },
            )
        )

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in candidates[:RSS_MAX_ENTRIES_PER_FEED]]


def fetch_rss_feed(
    feed_cfg: dict[str, str], now_utc: datetime, diag: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    name = feed_cfg["name"]
    feed_url = feed_cfg["url"]
    try:
        resp = fetch_http(feed_url, kind="rss")
    except requests.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else None
        if status_code == 403 and "substack.com" in feed_url.lower():
            logger.info(
                "RSS %s devolvió 403; probando API pública de Substack.", name
            )
            fallback_items = _fetch_substack_api_fallback(feed_url, name, now_utc)
            if fallback_items:
                if diag is not None:
                    diag["note"] = "recuperado vía API pública Substack"
                return fallback_items
        raise

    parsed = feedparser.parse(resp.content)
    cutoff = now_utc - timedelta(days=RSS_WINDOW_DAYS)
    candidates: list[tuple[datetime, dict[str, Any]]] = []

    for entry in parsed.entries:
        struct_time = (
            entry.get("published_parsed")
            or entry.get("updated_parsed")
            or entry.get("created_parsed")
        )
        if struct_time:
            entry_dt = datetime.fromtimestamp(
                calendar.timegm(struct_time), tz=timezone.utc
            )
            if entry_dt < cutoff:
                continue
        else:
            entry_dt = now_utc

        link = (entry.get("link") or "").strip()
        if not is_valid_http_url(link):
            continue

        title = normalize_whitespace(entry.get("title") or name)
        raw_content = ""
        if entry.get("content") and isinstance(entry["content"], list):
            raw_content = entry["content"][0].get("value", "")
        if not raw_content:
            raw_content = entry.get("summary") or entry.get("description") or ""

        clean_body = truncate_text(clean_html_to_text(raw_content), MAX_TEXT_CHARS)
        if not clean_body:
            clean_body = title

        candidates.append(
            (
                entry_dt,
                {
                    "source_type": "rss",
                    "source_name": name,
                    "title": title,
                    "url": link,
                    "extra_urls": [link],
                    "published_at": entry_dt.isoformat(),
                    "content": clean_body,
                },
            )
        )

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    retained = [item for _, item in candidates[:RSS_MAX_ENTRIES_PER_FEED]]
    if diag is not None:
        diag["note"] = f"entradas={len(parsed.entries)}, en {RSS_WINDOW_DAYS}d={len(candidates)}"
    return retained


def fetch_web_page(
    page_cfg: dict[str, str], now_utc: datetime, diag: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    name = page_cfg["name"]
    page_url = page_cfg["url"]
    resp = fetch_http(page_url, kind="html")

    soup = BeautifulSoup(resp.text, "html.parser")
    title = ""
    if soup.title and soup.title.string:
        title = normalize_whitespace(soup.title.string)
    h1 = soup.find("h1")
    if h1:
        h1_text = normalize_whitespace(h1.get_text(" ", strip=True))
        if h1_text:
            title = h1_text if not title else f"{h1_text} | {title}"
    if not title:
        title = name

    main_container = soup.find("main") or soup.find("article") or soup.body or soup
    for tag in main_container(["script", "style", "noscript", "svg", "nav", "footer"]):
        tag.decompose()

    paragraphs: list[str] = []
    for p in main_container.find_all("p"):
        p_text = normalize_whitespace(p.get_text(" ", strip=True))
        if len(p_text) >= 40:
            paragraphs.append(p_text)
        if sum(len(x) for x in paragraphs) >= MAX_TEXT_CHARS + 400:
            break

    notable_links: list[str] = []
    link_notes: list[str] = []
    for anchor in main_container.find_all("a", href=True):
        href = anchor["href"].strip()
        if href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        abs_url = urljoin(page_url, href)
        anchor_text = normalize_whitespace(anchor.get_text(" ", strip=True))
        if (
            is_valid_http_url(abs_url)
            and len(anchor_text) >= 12
            and abs_url not in notable_links
        ):
            notable_links.append(abs_url)
            link_notes.append(f"{anchor_text} ({abs_url})")
        if len(notable_links) >= 5:
            break

    combined_parts = paragraphs[:]
    if link_notes:
        combined_parts.append("Enlaces destacados: " + "; ".join(link_notes))

    content = truncate_text(" ".join(combined_parts), MAX_TEXT_CHARS)
    if not content:
        content = title

    extra_urls = list(dict.fromkeys([page_url] + notable_links))
    return [
        {
            "source_type": "web",
            "source_name": name,
            "title": truncate_text(title, 180),
            "url": page_url,
            "extra_urls": extra_urls,
            "published_at": now_utc.isoformat(),
            "content": content,
        }
    ]


def fetch_gmail_json(
    gmail_url: str, now_utc: datetime, diag: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    resp = fetch_http(gmail_url, kind="json")
    payload = resp.json()

    if isinstance(payload, list):
        raw_items = payload
    elif isinstance(payload, dict):
        raw_items = (
            payload.get("items")
            or payload.get("messages")
            or payload.get("articles")
            or payload.get("entries")
            or payload.get("emails")
            or payload.get("newsletters")
            or payload.get("results")
            or payload.get("posts")
            or payload.get("data")
            or []
        )
    else:
        raw_items = []

    items: list[dict[str, Any]] = []
    skipped_no_url = 0
    url_regex = re.compile(r"https?://[^\s<>\"'\)\]]+")

    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        title = normalize_whitespace(
            str(raw.get("title") or raw.get("titulo") or raw.get("subject") or "Boletín recibido")
        )
        source_name = normalize_whitespace(
            str(
                raw.get("source")
                or raw.get("fuente_nombre")
                or raw.get("sender")
                or raw.get("from")
                or "Boletín Gmail"
            )
        )
        raw_body = str(
            raw.get("content")
            or raw.get("resumen_raw")
            or raw.get("body")
            or raw.get("summary")
            or raw.get("snippet")
            or raw.get("text")
            or ""
        )
        clean_body = truncate_text(clean_html_to_text(raw_body), MAX_TEXT_CHARS)

        candidate_urls: list[str] = []
        for key in ("url_verificada", "url", "link", "permalink"):
            val = raw.get(key)
            if isinstance(val, str) and is_likely_article_url(val.strip()):
                candidate_urls.append(val.strip())

        for key in ("urls", "links"):
            vals = raw.get(key)
            if isinstance(vals, list):
                for u in vals:
                    if isinstance(u, str) and is_likely_article_url(u.strip()):
                        candidate_urls.append(u.strip())
                    elif isinstance(u, dict):
                        nested = str(u.get("url") or u.get("href") or u.get("link") or "").strip()
                        if is_likely_article_url(nested):
                            candidate_urls.append(nested)

        for found in url_regex.findall(raw_body):
            cleaned_u = found.rstrip(".,;:!?")
            if is_likely_article_url(cleaned_u):
                candidate_urls.append(cleaned_u)

        candidate_urls = list(dict.fromkeys(candidate_urls))
        if not candidate_urls:
            skipped_no_url += 1
            continue

        dt_val = (
            parse_iso_datetime(str(raw.get("date") or raw.get("published_at") or ""))
            or now_utc
        )

        items.append(
            {
                "source_type": "gmail",
                "source_name": source_name,
                "title": truncate_text(title, 180),
                "url": candidate_urls[0],
                "extra_urls": candidate_urls[:6],
                "published_at": dt_val.isoformat(),
                "content": clean_body or title,
            }
        )

    logger.info(
        "Gmail JSON: crudos=%d, sin_url=%d, retenidos=%d",
        len(raw_items),
        skipped_no_url,
        len(items),
    )
    if diag is not None:
        diag["note"] = f"crudos={len(raw_items)}, sin_url={skipped_no_url}"

    return items


def load_seen_urls() -> dict[str, str]:
    if not SEEN_URLS_FILE.exists():
        return {}
    try:
        data = json.loads(SEEN_URLS_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items() if is_valid_http_url(str(k))}
        if isinstance(data, list):
            today = datetime.now(LOCAL_TZ).date().isoformat()
            return {str(u): today for u in data if is_valid_http_url(str(u))}
    except Exception as exc:
        logger.warning("No se pudo leer seen_urls.json (%s); se inicia vacío.", exc)
    return {}


def save_seen_urls(
    existing: dict[str, str], newly_published_urls: list[str], today_iso: str
) -> None:
    cutoff_date = (datetime.fromisoformat(today_iso) - timedelta(days=SEEN_RETENTION_DAYS)).date()
    merged: dict[str, str] = {}

    for url, date_str in existing.items():
        if not is_valid_http_url(url):
            continue
        try:
            seen_date = datetime.fromisoformat(date_str[:10]).date()
            if seen_date >= cutoff_date:
                merged[url] = seen_date.isoformat()
        except ValueError:
            merged[url] = today_iso

    for url in newly_published_urls:
        if is_valid_http_url(url):
            merged[url] = today_iso

    SEEN_URLS_FILE.write_text(
        json.dumps(dict(sorted(merged.items())), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def select_diverse_pool(items: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Selecciona hasta `limit` ítems equilibrando variedad de fuentes y recencia."""
    by_source: dict[str, list[dict[str, Any]]] = {}
    for item in sorted(items, key=lambda x: x.get("published_at", ""), reverse=True):
        by_source.setdefault(item["source_name"], []).append(item)

    selected: list[dict[str, Any]] = []
    source_keys = list(by_source.keys())
    while len(selected) < limit and source_keys:
        next_keys: list[str] = []
        for key in source_keys:
            bucket = by_source[key]
            if bucket and len(selected) < limit:
                selected.append(bucket.pop(0))
            if bucket:
                next_keys.append(key)
        source_keys = next_keys
    return selected


ULTIMOS_DESCARTES: dict[str, int] = {}
ULTIMAS_FUENTES: list[dict[str, Any]] = []


def ingest_sources(
    sources_cfg: dict[str, Any], now_utc: datetime, estado: dict[str, Any] | None = None
) -> tuple[list[dict[str, Any]], set[str], list[str], list[dict[str, Any]]]:
    raw_items: list[dict[str, Any]] = []
    failed_sources: list[str] = []
    source_stats: list[dict[str, Any]] = []

    # 1. Telegram (API con la cuenta del editor si está configurada; si no, vista web pública)
    tg_channels = list(sources_cfg.get("telegram_channels", []))
    tg_api: dict[str, tuple[list[dict[str, Any]], str]] = {}
    if tg_channels and telegram_api_configured():
        try:
            tg_api = fetch_telegram_via_api(tg_channels, now_utc)
        except Exception as exc:
            msg = f"Telegram API: {exc}"
            logger.warning("Fallo en fuente -> %s (se usa la vista web)", msg)
            failed_sources.append(msg)
    for channel in tg_channels:
        diag: dict[str, Any] = {"source": f"Telegram @{channel}", "type": "Telegram", "status": "OK", "items": 0, "note": ""}
        if channel in tg_api:
            tg_items, note = tg_api[channel]
            diag["items"] = len(tg_items)
            diag["note"] = note
            if note.startswith("API ERROR"):
                diag["status"] = "ERROR"
                failed_sources.append(f"Telegram @{channel}: {note}")
            logger.info("Telegram @%s: %d ítems (%s).", channel, len(tg_items), note)
            raw_items.extend(tg_items)
            source_stats.append(diag)
            continue
        try:
            tg_items = fetch_telegram_channel(channel, now_utc, diag=diag)
            diag["items"] = len(tg_items)
            raw_items.extend(tg_items)
        except Exception as exc:
            msg = f"Telegram @{channel}: {exc}"
            logger.warning("Fallo en fuente -> %s", msg)
            failed_sources.append(msg)
            diag["status"] = "ERROR"
            diag["note"] = truncate_text(str(exc), 120)
        source_stats.append(diag)

    # 2. RSS
    for feed_cfg in sources_cfg.get("rss_feeds", []):
        diag = {"source": feed_cfg["name"], "type": "RSS", "status": "OK", "items": 0, "note": ""}
        try:
            rss_items = fetch_rss_feed(feed_cfg, now_utc, diag=diag)
            diag["items"] = len(rss_items)
            logger.info("RSS %s: %d ítems retenidos (%s).", feed_cfg["name"], len(rss_items), diag.get("note", ""))
            raw_items.extend(rss_items)
        except Exception as exc:
            msg = f"RSS {feed_cfg['name']}: {exc}"
            logger.warning("Fallo en fuente -> %s", msg)
            failed_sources.append(msg)
            diag["status"] = "ERROR"
            diag["note"] = truncate_text(str(exc), 120)
        source_stats.append(diag)

    # 3. Web pages
    for page_cfg in sources_cfg.get("web_pages", []):
        diag = {"source": page_cfg["name"], "type": "Web", "status": "OK", "items": 0, "note": ""}
        try:
            web_items = fetch_web_page(page_cfg, now_utc, diag=diag)
            diag["items"] = len(web_items)
            logger.info("Web %s: %d ítems retenidos.", page_cfg["name"], len(web_items))
            raw_items.extend(web_items)
        except Exception as exc:
            msg = f"Web {page_cfg['name']}: {exc}"
            logger.warning("Fallo en fuente -> %s", msg)
            failed_sources.append(msg)
            diag["status"] = "ERROR"
            diag["note"] = truncate_text(str(exc), 120)
        source_stats.append(diag)

    # 4. Gmail JSON opcional
    gmail_url = (os.getenv("GMAIL_FEED_JSON_URL") or "").strip()
    if gmail_url:
        diag = {"source": "Gmail JSON", "type": "Gmail", "status": "OK", "items": 0, "note": ""}
        try:
            gmail_items = fetch_gmail_json(gmail_url, now_utc, diag=diag)
            diag["items"] = len(gmail_items)
            raw_items.extend(gmail_items)
        except Exception as exc:
            msg = f"Gmail JSON: {exc}"
            logger.warning("Fallo en fuente -> %s", msg)
            failed_sources.append(msg)
            diag["status"] = "ERROR"
            diag["note"] = truncate_text(str(exc), 120)
        source_stats.append(diag)
    else:
        logger.info("Gmail JSON: GMAIL_FEED_JSON_URL no configurado; se omite.")
        source_stats.append(
            {"source": "Gmail JSON", "type": "Gmail", "status": "OMITIDO", "items": 0, "note": "GMAIL_FEED_JSON_URL no configurado"}
        )

    # Deduplicación interna por URL canónica (sin parámetros utm_*/tracking)
    unique_items: list[dict[str, Any]] = []
    seen_in_run: set[str] = set()
    for item in sorted(raw_items, key=lambda x: x.get("published_at", ""), reverse=True):
        canon = canonicalize_url(item["url"])
        if canon in seen_in_run:
            continue
        seen_in_run.add(canon)
        unique_items.append(item)

    # Novedad: sin relleno con piezas ya publicadas. Un día con pocas noticias da una edición
    # más corta (y el control de calidad retiene el correo si no llega al mínimo).
    global ULTIMOS_DESCARTES
    seen_history = load_seen_urls()
    seen_history_canon = {canonicalize_url(u) for u in seen_history}
    hoy_iso = now_utc.astimezone(LOCAL_TZ).date().isoformat()
    if estado is None:
        estado = cargar_estado()
    candidate_items, ULTIMOS_DESCARTES = filtrar_novedad(unique_items, seen_history_canon, hoy_iso, estado)

    selected_items = select_diverse_pool(candidate_items, MAX_ITEMS_FOR_LLM)

    # Contenido interno primero: una pieza del ecosistema Docente Aumentado por edición.
    interno, stats_internos = seleccionar_interno(now_utc, hoy_iso, seen_history_canon, estado)
    source_stats.extend(stats_internos)
    if interno:
        selected_items.append(interno)
        unique_items.append(interno)

    allowed_urls: set[str] = set()
    for item in unique_items:
        if is_valid_http_url(item.get("url")):
            allowed_urls.add(item["url"])
        for extra in item.get("extra_urls", []):
            if is_valid_http_url(extra):
                allowed_urls.add(extra)

    return selected_items, allowed_urls, failed_sources, source_stats


# =============================================================================
# FASE B: CURADURÍA CON GEMINI (ÚNICA LLAMADA) + VALIDACIÓN EN PYTHON
# =============================================================================



# =============================================================================
# FILTROS DE NOVEDAD, CONTENIDO INTERNO, ROTACIÓN DE PROMPTS Y CONTROL DE CALIDAD
# =============================================================================

HISTORIAL_TITULOS_DIAS = 60      # ventana para descartar noticias casi iguales
SIMILITUD_TITULO = 0.6           # Jaccard de palabras clave para considerar "la misma noticia"
PAGINA_FIJA_DIAS = 60            # una página fija solo vuelve si cambió y pasaron 60 días
INTERNO_REPETICION_DIAS = 45     # una pieza interna fija no se repite antes de 45 días
PROMPT_HISTORIAL = 30            # prompts recientes contra los que se compara
PROMPT_SIMILITUD_TITULO = 0.45
PROMPT_SIMILITUD_TEXTO = 0.5
BANCO_REPETICION_DIAS = 90
MIN_PIEZAS_EDICION = 4           # menos de esto: la edición se publica en la web pero no se envía
ESTADO_FILE = ROOT_DIR / "estado_diario.json"
INTERNOS_FILE = ROOT_DIR / "internos.json"
BANCO_PROMPTS_FILE = ROOT_DIR / "banco_prompts.json"
MARCA_RETENIDA = "retenida-control-calidad"

CATEGORIAS_PROMPT = (
    "Evaluación",
    "Planificación",
    "Retroalimentación",
    "Diseño de actividades",
    "Tutoría y acompañamiento",
    "Verificación y pensamiento crítico",
    "Productividad docente",
    "Inclusión y personalización",
)

_STOPWORDS = set(
    """
    para como sobre desde entre hacia hasta segun sin con contra cada esta este estos estas
    esos esas aquel todo toda todos todas otro otra otros otras mismo misma muy mas menos
    pero porque cuando donde quien cual cuales puede pueden debe deben hace hacen tiene tienen
    sera seran ser estan esta fue son han hay una unos unas del las los que por sus tus nuestro
    nuestra nuevo nueva nuevos nuevas inteligencia artificial docente docentes estudiantes
    educacion educativa educativo aula clase clases the and for with from that this your into
    about what how why when their will have been they them
    """.split()
)


def _sin_tildes(texto: str) -> str:
    import unicodedata

    return "".join(
        c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn"
    )


def palabras_clave(texto: str) -> set[str]:
    base = _sin_tildes((texto or "").lower())
    return {w for w in re.findall(r"[a-z0-9]{4,}", base) if w not in _STOPWORDS}


def similitud(a: str, b: str) -> float:
    pa, pb = palabras_clave(a), palabras_clave(b)
    if not pa or not pb:
        return 0.0
    return len(pa & pb) / len(pa | pb)


def es_modo_prueba() -> bool:
    return os.getenv("PRUEBA", "").strip().lower() in ("1", "true", "yes", "si")


def cargar_estado() -> dict[str, Any]:
    try:
        if ESTADO_FILE.exists():
            data = json.loads(ESTADO_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("paginas", {})
                data.setdefault("internos", {})
                return data
    except Exception as exc:
        logger.warning("No se pudo leer %s (%s); se inicia vacío.", ESTADO_FILE.name, exc)
    return {"paginas": {}, "internos": {}}


def guardar_estado(estado: dict[str, Any]) -> None:
    if es_modo_prueba():
        return
    ESTADO_FILE.write_text(json.dumps(estado, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _filas_registro() -> list[dict[str, Any]]:
    filas: list[dict[str, Any]] = []
    for path in sorted((ROOT_DIR / "registro").glob("????-??.jsonl")):
        for linea in path.read_text(encoding="utf-8").splitlines():
            linea = linea.strip()
            if not linea:
                continue
            try:
                filas.append(json.loads(linea))
            except json.JSONDecodeError:
                continue
    return filas


def titulos_publicados(hoy_iso: str, dias: int = HISTORIAL_TITULOS_DIAS) -> list[str]:
    """Títulos originales y editoriales publicados en los últimos `dias` (sin contar hoy)."""
    limite = (datetime.fromisoformat(hoy_iso) - timedelta(days=dias)).date().isoformat()
    titulos: list[str] = []
    try:
        for fila in _filas_registro():
            fecha = str(fila.get("fecha", ""))
            if fila.get("seleccionada") and limite <= fecha < hoy_iso:
                titulos.append(str(fila.get("titulo", "")))
        for ed in collect_archived_editions():
            if limite <= ed["fecha_iso"] < hoy_iso:
                titulos.append(ed["titulo"])
                titulos.extend(ed["titulos"])
    except Exception as exc:  # nunca debe frenar la edición
        logger.warning("No se pudieron leer los títulos publicados: %s", exc)
    return [t for t in titulos if t]


def _se_parece_a(titulo: str, historial: list[str], umbral: float = SIMILITUD_TITULO) -> str | None:
    for previo in historial:
        if similitud(titulo, previo) >= umbral:
            return previo
    return None


def filtrar_novedad(
    items: list[dict[str, Any]], seen_canon: set[str], hoy_iso: str, estado: dict[str, Any]
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Deja solo piezas nuevas: URL nunca publicada en 180 días, sin noticias casi iguales
    a lo ya publicado y páginas fijas solo si cambiaron y pasaron 60 días desde su última salida."""
    import hashlib

    descartes = {"url_publicada": 0, "titulo_parecido": 0, "pagina_sin_cambios": 0, "duplicado_del_dia": 0}
    historial = titulos_publicados(hoy_iso)
    limite_pagina = (datetime.fromisoformat(hoy_iso) - timedelta(days=PAGINA_FIJA_DIAS)).date().isoformat()
    nuevos: list[dict[str, Any]] = []
    titulos_de_hoy: list[str] = []

    for it in items:
        canon = canonicalize_url(it["url"])
        if it.get("source_type") == "web":
            huella = hashlib.sha256(normalize_whitespace(it.get("content", "")).encode("utf-8")).hexdigest()
            registro_pag = estado["paginas"].setdefault(canon, {})
            if canon in seen_canon and not registro_pag.get("publicada"):
                registro_pag["publicada"] = hoy_iso  # salió antes de este registro: cuenta como reciente
            if registro_pag.get("huella") and registro_pag["huella"] != huella:
                registro_pag["cambio_pendiente"] = True
            registro_pag["huella"] = huella
            if registro_pag.get("publicada"):
                cambio = bool(registro_pag.get("cambio_pendiente"))
                if not cambio or registro_pag["publicada"] >= limite_pagina:
                    descartes["pagina_sin_cambios"] += 1
                    continue
        elif canon in seen_canon:
            descartes["url_publicada"] += 1
            continue
        if _se_parece_a(it.get("title", ""), historial):
            descartes["titulo_parecido"] += 1
            continue
        if _se_parece_a(it.get("title", ""), titulos_de_hoy, 0.7):
            descartes["duplicado_del_dia"] += 1
            continue
        titulos_de_hoy.append(it.get("title", ""))
        nuevos.append(it)

    logger.info("Filtro de novedad: %d nuevos; descartes %s.", len(nuevos), descartes)
    return nuevos, descartes


def cargar_internos() -> dict[str, Any]:
    try:
        if INTERNOS_FILE.exists():
            return json.loads(INTERNOS_FILE.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("No se pudo leer %s: %s", INTERNOS_FILE.name, exc)
    return {}


def seleccionar_interno(
    now_utc: datetime, hoy_iso: str, seen_canon: set[str], estado: dict[str, Any]
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Una pieza del ecosistema por edición: primero lo nuevo de los canales propios
    (Mentinno Insights y otros), si no, la pieza fija menos usada que no salió en 45 días."""
    cfg = cargar_internos()
    stats: list[dict[str, Any]] = []
    historial = titulos_publicados(hoy_iso)

    for feed in cfg.get("feeds", []):
        diag: dict[str, Any] = {"source": feed["name"], "type": "Interno", "status": "OK", "items": 0, "note": ""}
        try:
            entradas = fetch_rss_feed(feed, now_utc, diag=diag)
        except Exception as exc:
            diag["status"] = "ERROR"
            diag["note"] = truncate_text(str(exc), 120)
            stats.append(diag)
            continue
        claves = [_sin_tildes(k.lower()) for k in feed.get("palabras", [])]
        utiles = []
        for e in entradas:
            texto = _sin_tildes(f"{e['title']} {e['content']}".lower())
            if claves and not any(k in texto for k in claves):
                continue
            if canonicalize_url(e["url"]) in seen_canon or _se_parece_a(e["title"], historial):
                continue
            utiles.append(e)
        diag["items"] = len(utiles)
        stats.append(diag)
        if utiles:
            elegido = dict(utiles[0])
            elegido.update({"source_type": "interno", "interno": True, "clave_interna": canonicalize_url(elegido["url"])})
            return elegido, stats

    limite = (datetime.fromisoformat(hoy_iso) - timedelta(days=INTERNO_REPETICION_DIAS)).date().isoformat()
    disponibles = [
        p for p in cfg.get("piezas", [])
        if str(estado["internos"].get(p["clave"], "")) < limite
    ]
    diag = {"source": "Piezas fijas del ecosistema", "type": "Interno", "status": "OK", "items": len(disponibles), "note": f"{len(cfg.get('piezas', []))} en total"}
    stats.append(diag)
    if not disponibles:
        return None, stats
    disponibles.sort(key=lambda p: str(estado["internos"].get(p["clave"], "")))
    p = disponibles[0]
    return (
        {
            "source_type": "interno",
            "source_name": p.get("fuente", "El Docente Aumentado"),
            "title": p["titulo"],
            "url": p["url"],
            "extra_urls": [p["url"]],
            "published_at": now_utc.isoformat(),
            "content": p["contenido"],
            "interno": True,
            "clave_interna": p["clave"],
        },
        stats,
    )


def categoria_del_dia(fecha_iso: str) -> str:
    return CATEGORIAS_PROMPT[datetime.fromisoformat(fecha_iso).toordinal() % len(CATEGORIAS_PROMPT)]


def estrategia_del_dia(fecha_iso: str) -> str:
    return ESTRATEGIAS_LIBRO[(datetime.fromisoformat(fecha_iso).toordinal() // 2) % len(ESTRATEGIAS_LIBRO)]


def prompts_historial(hoy_iso: str, maximo: int = PROMPT_HISTORIAL) -> list[dict[str, Any]]:
    try:
        return [
            ed["prompt"] for ed in collect_archived_editions()
            if ed["fecha_iso"] < hoy_iso and ed["prompt"].get("titulo")
        ][:maximo]
    except Exception as exc:
        logger.warning("No se pudo leer el historial de prompts: %s", exc)
        return []


def palabras_gastadas(prompts: list[dict[str, Any]], maximo: int = 8) -> list[str]:
    """Palabras que más se repiten en los títulos de los prompts recientes."""
    from collections import Counter

    conteo: Counter[str] = Counter()
    for p in prompts[:10]:
        conteo.update(palabras_clave(p.get("titulo", "")))
    return [w for w, n in conteo.most_common(maximo) if n >= 2]


def prompt_repetido(prompt: dict[str, Any], recientes: list[dict[str, Any]]) -> str | None:
    titulo = prompt.get("titulo", "")
    texto = prompt.get("instruccion", "")
    for previo in recientes:
        if _sin_tildes(titulo.lower().strip()) == _sin_tildes(str(previo.get("titulo", "")).lower().strip()):
            return previo.get("titulo", "")
        if similitud(titulo, previo.get("titulo", "")) >= PROMPT_SIMILITUD_TITULO:
            return previo.get("titulo", "")
        if similitud(texto, previo.get("instruccion", "")) >= PROMPT_SIMILITUD_TEXTO:
            return previo.get("titulo", "")
    return None


def regenerar_prompt(categoria: str, estrategia: str, recientes: list[dict[str, Any]], tema: str) -> dict[str, Any] | None:
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        return None
    lista = [f"{p.get('titulo')}: {p.get('instruccion', '')[:160]}" for p in recientes[:15]]
    pedido = f"""
Eres editor del "Diario Docente Aumentado". Escribe UN prompt del día nuevo para docentes.
Categoría obligatoria: "{categoria}". Estrategia del libro El Docente Aumentado que trabaja: "{estrategia}".
Tema de referencia de la edición: "{tema}".
Debe ser distinto en tema, tarea y formato a TODOS estos prompts recientes, y no puede usar sus palabras principales:
{json.dumps(lista, ensure_ascii=False)}
Palabras prohibidas en el título: {json.dumps(palabras_gastadas(recientes), ensure_ascii=False)}.
Reglas: título concreto en sentence case; instrucción lista para copiar de máximo 65 palabras, con [corchetes] para lo que el docente completa; español correcto con tildes; sin guiones largos ni emojis.
Devuelve solo JSON: {{"titulo": "...", "categoria": "{categoria}", "instruccion": "..."}}
""".strip()
    try:
        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=pedido,
            config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.9),
        )
        raw = (resp.text or "").strip()
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
        data = json.loads(raw)
        if isinstance(data, dict) and data.get("titulo") and data.get("instruccion"):
            return data
    except Exception as exc:
        logger.warning("No se pudo regenerar el prompt del día: %s", exc)
    return None


def prompt_del_banco(categoria: str, estrategia: str, recientes_todos: list[dict[str, Any]]) -> dict[str, Any] | None:
    try:
        banco = json.loads(BANCO_PROMPTS_FILE.read_text(encoding="utf-8")).get("prompts", [])
    except Exception as exc:
        logger.warning("No se pudo leer el banco de prompts: %s", exc)
        return None
    usados = {_sin_tildes(str(p.get("titulo", "")).lower().strip()) for p in recientes_todos}
    libres = [
        p for p in banco
        if _sin_tildes(p["titulo"].lower().strip()) not in usados and not prompt_repetido(p, recientes_todos[:PROMPT_HISTORIAL])
    ]
    if not libres:
        return None
    libres.sort(key=lambda p: (p.get("categoria") != categoria, p.get("estrategia") != estrategia))
    return dict(libres[0])


def asegurar_prompt_novedoso(edition: dict[str, Any], fecha_iso: str) -> None:
    """Valida en código lo que antes solo se pedía a Gemini: el prompt del día no repite los recientes."""
    categoria = categoria_del_dia(fecha_iso)
    estrategia = estrategia_del_dia(fecha_iso)
    recientes = prompts_historial(fecha_iso)
    prompt = edition["prompt_del_dia"]
    prompt["origen"] = "editor"
    parecido = prompt_repetido(prompt, recientes)
    if not parecido:
        return
    logger.warning("Prompt del día parecido a '%s'; se pide uno nuevo.", parecido)
    nuevo = regenerar_prompt(categoria, estrategia, recientes, edition["apertura"]["titulo"])
    if nuevo:
        candidato = {
            "titulo": corregir_tildes(normalize_whitespace(str(nuevo["titulo"])).replace("—", ":")),
            "categoria": categoria,
            "instruccion": corregir_tildes(_sanitize_max_words(str(nuevo["instruccion"]), 65)),
        }
        if not prompt_repetido(candidato, recientes):
            candidato["origen"] = "editor-reintento"
            edition["prompt_del_dia"] = candidato
            return
    banco = prompt_del_banco(categoria, estrategia, prompts_historial(fecha_iso, maximo=BANCO_REPETICION_DIAS))
    if banco:
        edition["prompt_del_dia"] = {
            "titulo": banco["titulo"],
            "categoria": banco.get("categoria", categoria),
            "instruccion": banco["instruccion"],
            "origen": "banco",
        }
        logger.info("Prompt del día tomado del banco: %s", banco["titulo"])
    else:
        prompt["origen"] = "editor-repetido"


def control_calidad(
    edition: dict[str, Any], items: list[dict[str, Any]], seen_canon: set[str], fecha_iso: str
) -> tuple[list[str], list[str]]:
    """Devuelve (problemas, avisos). Un problema retiene el envío por correo."""
    problemas: list[str] = []
    avisos: list[str] = []
    piezas = [edition["apertura"]] + edition["tarjetas"]
    internos = {canonicalize_url(it["url"]) for it in items if it.get("interno")}

    if len(piezas) < MIN_PIEZAS_EDICION:
        problemas.append(f"La edición tiene {len(piezas)} piezas y el mínimo es {MIN_PIEZAS_EDICION}.")
    historial = titulos_publicados(fecha_iso)
    for p in piezas:
        canon = canonicalize_url(p["url_verificada"])
        if canon in internos:
            continue
        if canon in seen_canon:
            problemas.append(f"Pieza ya publicada antes: {p['titulo']}.")
        previo = _se_parece_a(p["titulo"], historial, 0.7)
        if previo:
            problemas.append(f"Título casi igual a uno publicado: {p['titulo']} (antes: {previo}).")
    if edition["prompt_del_dia"].get("origen") == "editor-repetido":
        problemas.append(f"El prompt del día se parece a uno reciente: {edition['prompt_del_dia']['titulo']}.")
    if internos and not any(canonicalize_url(p["url_verificada"]) in internos for p in piezas):
        avisos.append("La pieza del ecosistema Docente Aumentado no quedó en la edición.")
    if not internos:
        avisos.append("Hoy no hubo pieza interna disponible (todas salieron en los últimos 45 días).")
    return problemas, avisos


def registrar_control_calidad(fecha_iso: str, problemas: list[str], avisos: list[str], edition: dict[str, Any], descartes: dict[str, int]) -> None:
    if es_modo_prueba():
        return
    try:
        destino = ROOT_DIR / "registro" / f"calidad-{fecha_iso[:7]}.jsonl"
        previos = destino.read_text(encoding="utf-8").splitlines() if destino.exists() else []
        previos = [l for l in previos if f'"fecha": "{fecha_iso}"' not in l]
        fila = {
            "fecha": fecha_iso,
            "aprobada": not problemas,
            "problemas": problemas,
            "avisos": avisos,
            "piezas": 1 + len(edition["tarjetas"]),
            "prompt": edition["prompt_del_dia"].get("titulo", ""),
            "prompt_categoria": edition["prompt_del_dia"].get("categoria", ""),
            "prompt_origen": edition["prompt_del_dia"].get("origen", ""),
            "descartes_novedad": descartes,
        }
        destino.write_text("\n".join(previos + [json.dumps(fila, ensure_ascii=False)]) + "\n", encoding="utf-8")
    except Exception as exc:
        logger.warning("No se pudo registrar el control de calidad: %s", exc)


def marcar_uso_interno(edition: dict[str, Any], items: list[dict[str, Any]], estado: dict[str, Any], fecha_iso: str) -> None:
    publicadas = {canonicalize_url(p["url_verificada"]) for p in [edition["apertura"]] + edition["tarjetas"]}
    for it in items:
        if it.get("interno") and canonicalize_url(it["url"]) in publicadas:
            estado["internos"][it["clave_interna"]] = fecha_iso
        if it.get("source_type") == "web" and canonicalize_url(it["url"]) in publicadas:
            pag = estado["paginas"].setdefault(canonicalize_url(it["url"]), {})
            pag["publicada"] = fecha_iso
            pag.pop("cambio_pendiente", None)


def prompts_recientes(maximo: int = 14) -> list[str]:
    """Títulos de los últimos prompts publicados, para que el editor no los repita."""
    try:
        return [
            f"{ed['prompt']['titulo']} ({ed['prompt'].get('categoria', '')})"
            for ed in collect_archived_editions()[:maximo]
            if ed["prompt"].get("titulo")
        ]
    except Exception as exc:  # nunca debe frenar la edición
        logger.warning("No se pudieron leer los prompts recientes: %s", exc)
        return []


def aperturas_recientes(maximo: int = 5) -> list[str]:
    """Secciones de las últimas aperturas, de la más reciente a la más antigua."""
    try:
        return [ed["secciones"][0] for ed in collect_archived_editions()[:maximo] if ed["secciones"]]
    except Exception as exc:  # nunca debe frenar la edición
        logger.warning("No se pudieron leer las aperturas recientes: %s", exc)
        return []


def build_llm_prompt(
    items: list[dict[str, Any]], fecha_legible: str, target_cards: int
) -> str:
    compact_items = []
    for idx, item in enumerate(items, start=1):
        compact_items.append(
            {
                "item_id": idx,
                "fuente": item["source_name"],
                "tipo": item["source_type"],
                "fecha": item["published_at"][:10],
                "titulo_original": item["title"],
                "url": item["url"],
                "extra_urls": item.get("extra_urls", [])[:3],
                "extracto": item["content"],
                **({"prioridad": "interna"} if item.get("interno") else {}),
            }
        )

    fecha_hoy = datetime.now(LOCAL_TZ).date().isoformat()
    categoria_hoy = categoria_del_dia(fecha_hoy)
    estrategia_hoy = estrategia_del_dia(fecha_hoy)
    schema_instructions = f"""
Eres el Editor Jefe de "Diario Docente Aumentado", una publicación diaria en español para docentes universitarios y escolares en Iberoamérica.
Tu criterio editorial prioriza: criterio humano sobre automatización ciega, evaluación auténtica, pensamiento crítico y aplicabilidad real en el aula.
El diario existe para crear valor, impulsar el cambio en la enseñanza y sostener la motivación docente y profesional: prefiere piezas que un docente pueda usar esta semana, que muestren calidad y validación (evidencia, verificación, rigor) y que den continuidad a su desarrollo profesional.

Fecha de la edición de hoy: "{fecha_legible}"
Enlace oficial del diario: "{SITE_URL}"

Debes seleccionar y redactar la edición de hoy usando EXCLUSIVAMENTE los ítems verificados en el listado JSON de entrada.
No inventes hechos, cifras, fuentes ni URLs. Cada `url_verificada` DEBE copiarse textualmente de `url` o `extra_urls` del ítem correspondiente.

Devuelve ÚNICAMENTE un objeto JSON válido con esta estructura exacta:
{{
  "fecha_legible": "{fecha_legible}",
  "apertura": {{
    "item_id": 1,
    "titulo": "Titular editorial concreto en español (sentence case, sin signos de pregunta innecesarios ni guiones largos)",
    "seccion": "Didáctica | Evaluación | Estrategia docente | Investigación | Tecnología | Política educativa (ver regla 12)",
    "nivel": "Escolar | Universitario | Transversal",
    "estrategia": "Una de las seis estrategias del libro El Docente Aumentado (ver regla 10) o cadena vacía",
    "resumen": "Resumen de entre 35 y 45 palabras, oración completa y clara, que NUNCA termine en puntos suspensivos (...).",
    "en_el_aula": "Acción práctica concreta para aplicar en clase en máximo 18 palabras, dirigida al docente de tú (ej. Pide a tus estudiantes...).",
    "fuente_nombre": "Nombre claro de la fuente original",
    "url_verificada": "URL exacta tomada del ítem de entrada",
    "svg_tipo": "tres_niveles | circulo_central | dos_nodos | caja_dato",
    "svg_labels": ["Etiqueta uno", "Etiqueta dos", "Etiqueta tres"]
  }},
  "tarjetas": [
    {{
      "item_id": 2,
      "titulo": "...",
      "seccion": "...",
      "nivel": "Escolar | Universitario | Transversal",
      "estrategia": "...",
      "resumen": "...",
      "en_el_aula": "...",
      "fuente_nombre": "...",
      "url_verificada": "...",
      "svg_tipo": "tres_niveles | circulo_central | dos_nodos | caja_dato",
      "svg_labels": ["Etiqueta uno", "Etiqueta dos", "Etiqueta tres"]
    }}
  ],
  "prompt_del_dia": {{
    "titulo": "Título concreto del prompt para uso docente",
    "categoria": "{categoria_hoy}",
    "instruccion": "Prompt listo para copiar y usar por un docente, máximo 65 palabras."
  }},
  "slack_resumen": [
    "Viñeta ejecutiva 1 en español",
    "Viñeta ejecutiva 2 en español",
    "Viñeta ejecutiva 3 en español",
    "Viñeta ejecutiva 4 en español"
  ],
  "whatsapp_capsula": "Texto listo para WhatsApp de máximo 120 palabras con *negritas* de WhatsApp, 3 puntos numerados, un resumen breve del Prompt del día y el enlace {SITE_URL}"
}}

REGLAS OBLIGATORIAS:
1. `tarjetas` debe contener exactamente {target_cards} objetos de fuentes distintas entre sí y distintas a `apertura` siempre que haya suficientes ítems.
2. Cada `resumen` (en `apertura` y en cada tarjeta) debe tener entre 35 y 45 palabras, ser una oración o párrafo completo con punto final, y JAMÁS terminar en `...` o `…`.
3. Cada `en_el_aula` debe tener máximo 18 palabras.
4. `svg_tipo` debe ser estrictamente uno de: "tres_niveles", "circulo_central", "dos_nodos", "caja_dato". Varía los tipos entre apertura y tarjetas.
5. `svg_labels` debe tener EXACTAMENTE 3 strings y cada string debe tener MÁXIMO 3 palabras (conceptos clave de la pieza, en español).
6. `prompt_del_dia.instruccion` debe tener máximo 65 palabras.
7. `slack_resumen` debe ser una lista de exactamente 4 strings en español.
8. `whatsapp_capsula` debe tener máximo 120 palabras, incluir *negritas*, 3 puntos numerados (1., 2., 3.), mención al Prompt del día y el enlace {SITE_URL}.
9. Evita guiones largos (—), clichés vacíos y emojis en títulos o resúmenes del diario.
10. `estrategia` conecta cada pieza con el libro "El Docente Aumentado". Escribe el nombre EXACTO de la estrategia con la que la pieza ayuda a trabajar en clase, o "" si ninguna encaja con claridad. No fuerces la conexión. Opciones:
   - "Mentor de lo humano": conversación, retroalimentación y acompañamiento que la IA no reemplaza.
   - "Escepticismo experto": contrastar, cuestionar y corregir lo que produce la IA; verificación y límites.
   - "Evaluaciones auténticas": tareas donde el estudiante explica decisiones, aplica criterios y defiende su trabajo.
   - "Sintaxis de la IA": instrucciones claras a la IA con contexto, objetivos, restricciones y criterios de calidad.
   - "Equipos profesionales": coordinar personas y herramientas de IA con roles y puntos de revisión.
   - "Docente aumentado": integrar lo anterior en una rutina docente propia y medir su efecto.

11. `prompt_del_dia` de hoy es OBLIGATORIAMENTE de la categoría "{categoria_hoy}" y trabaja la estrategia del libro "{estrategia_hoy}". Debe ser distinto en tema, tarea y formato a estos prompts recientes, sin reutilizar sus títulos ni su estructura: {json.dumps(prompts_recientes(PROMPT_HISTORIAL), ensure_ascii=False)}. No uses en el título estas palabras gastadas: {json.dumps(palabras_gastadas(prompts_historial(fecha_hoy)), ensure_ascii=False)}.
12. `seccion` describe el contenido real de la pieza, no su importancia. Usa una de estas:
   - "Didáctica": métodos, actividades y recursos para enseñar.
   - "Evaluación": exámenes, rúbricas, integridad académica y retroalimentación.
   - "Estrategia docente": rol, planificación, tiempo y desarrollo profesional del profesor.
   - "Investigación": estudios, datos y hallazgos.
   - "Tecnología": lanzamientos y funciones de modelos o herramientas.
   - "Política educativa": SOLO normas, marcos, gobiernos, ministerios u organismos.
13. Alterna el tema de la apertura. Secciones de las últimas aperturas, de la más reciente a la más antigua: {json.dumps(aperturas_recientes(), ensure_ascii=False)}. Elige una apertura de una sección distinta a las dos más recientes, con preferencia por la que aplica mejor en clase, salvo que la única noticia realmente relevante del día sea de esa sección. No cambies la etiqueta para cumplir esta regla: cambia la pieza.
14. Escribe en español correcto, con todas las tildes y eñes, también en los títulos.
15. Si un ítem trae "prioridad": "interna", úsalo en UNA de las tarjetas (no en la apertura): es la pieza del ecosistema El Docente Aumentado (libro, curso, comunidad o Mentinno Insights). Redáctala como recurso útil para el docente, con una acción concreta para el aula, sin tono publicitario y sin inventar datos que no estén en su extracto.
16. Nunca repitas una noticia ya publicada: si dos ítems cuentan lo mismo, usa solo uno.
17. Descarta ítems que no sirvan a un docente en su práctica: tutoriales de programación o configuración técnica, avisos comerciales y noticias de empresas sin aplicación en el aula. Es mejor una edición más corta que una pieza de relleno.

ÍTEMS VERIFICADOS DE ENTRADA:
{json.dumps(compact_items, ensure_ascii=False, indent=2)}
""".strip()
    return schema_instructions


def call_gemini_editor(
    items: list[dict[str, Any]], fecha_legible: str
) -> dict[str, Any]:
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError(
            "La variable de entorno GEMINI_API_KEY no está configurada."
        )

    target_cards = 5 if len(items) >= 6 else 3
    prompt = build_llm_prompt(items, fecha_legible, target_cards)

    client = genai.Client(api_key=api_key)
    backoffs = (0, 3, 8)
    last_exc: Exception | None = None

    for attempt, wait_s in enumerate(backoffs, start=1):
        if wait_s:
            logger.warning(
                "Reintentando llamada a Gemini (intento %d/%d) en %ds...",
                attempt,
                len(backoffs),
                wait_s,
            )
            time.sleep(wait_s)
        try:
            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.3,
                ),
            )
            raw_text = (response.text or "").strip()
            if raw_text.startswith("```"):
                raw_text = re.sub(r"^```(?:json)?\s*", "", raw_text)
                raw_text = re.sub(r"\s*```$", "", raw_text)

            data = json.loads(raw_text)
            if not isinstance(data, dict):
                raise ValueError("La respuesta de Gemini no es un objeto JSON válido.")
            return data
        except Exception as exc:
            last_exc = exc
            err_msg = str(exc).upper()
            if any(code in err_msg for code in ("API_KEY_INVALID", "PERMISSION_DENIED", "401", "403")):
                raise
            logger.warning("Error en intento %d de Gemini: %s", attempt, exc)

    assert last_exc is not None
    raise last_exc


def _sanitize_summary(text: str) -> str:
    cleaned = normalize_whitespace(text)
    cleaned = re.sub(r"(?:\.{2,}|…)+\s*$", "", cleaned).strip()
    cleaned = cleaned.replace("—", ":")
    if cleaned and cleaned[-1] not in ".!?":
        cleaned += "."
    return cleaned


def _sanitize_max_words(text: str, max_words: int) -> str:
    cleaned = normalize_whitespace(text).replace("—", ":")
    cleaned = re.sub(r"(?:\.{2,}|…)+\s*$", "", cleaned).strip()
    words = cleaned.split()
    if len(words) > max_words:
        cleaned = " ".join(words[:max_words]).rstrip(",;:")
        if cleaned and cleaned[-1] not in ".!?":
            cleaned += "."
    return cleaned


def _sanitize_svg_labels(labels: Any, fallback_title: str) -> list[str]:
    result: list[str] = []
    if isinstance(labels, list):
        for raw in labels:
            clean = normalize_whitespace(str(raw)).replace("—", "")
            words = clean.split()[:3]
            if words:
                result.append(" ".join(words))
            if len(result) == 3:
                break

    fallback_words = [
        w.strip(".,;:()\"'¡!¿?")
        for w in normalize_whitespace(fallback_title).split()
        if len(w.strip(".,;:()\"'¡!¿?")) > 2
    ]
    defaults = [
        " ".join(fallback_words[:2]) if fallback_words else "Criterio docente",
        "Práctica en aula",
        "Evaluación auténtica",
    ]
    while len(result) < 3:
        result.append(defaults[len(result)])
    return result[:3]


def _resolve_verified_url(
    piece: dict[str, Any],
    items: list[dict[str, Any]],
    allowed_urls: set[str],
) -> str | None:
    candidate = normalize_whitespace(str(piece.get("url_verificada") or ""))
    if candidate in allowed_urls:
        return candidate

    # 1. Buscar por item_id si el modelo lo devolvió
    item_id = piece.get("item_id")
    if isinstance(item_id, int) and 1 <= item_id <= len(items):
        real_url = items[item_id - 1]["url"]
        if real_url in allowed_urls:
            return real_url

    # 2. Buscar por coincidencia de nombre de fuente y palabras del título
    fuente = normalize_whitespace(str(piece.get("fuente_nombre") or "")).lower()
    titulo = normalize_whitespace(str(piece.get("titulo") or "")).lower()
    title_tokens = {w for w in re.findall(r"[a-záéíóúñ0-9]{4,}", titulo)}

    best_url: str | None = None
    best_score = 0
    for item in items:
        score = 0
        src = item["source_name"].lower()
        if fuente and (fuente in src or src in fuente):
            score += 3
        item_tokens = {
            w
            for w in re.findall(
                r"[a-záéíóúñ0-9]{4,}",
                f"{item['title']} {item['content'][:300]}".lower(),
            )
        }
        score += len(title_tokens & item_tokens)
        if score > best_score and item["url"] in allowed_urls:
            best_score = score
            best_url = item["url"]

    return best_url if best_score >= 2 else None


def validate_and_normalize_edition(
    raw_edition: dict[str, Any],
    items: list[dict[str, Any]],
    allowed_urls: set[str],
    fecha_legible: str,
) -> dict[str, Any]:
    def normalize_piece(
        piece: dict[str, Any], fallback_svg_idx: int, require_fallback: bool
    ) -> dict[str, Any] | None:
        if not isinstance(piece, dict):
            return None

        verified_url = _resolve_verified_url(piece, items, allowed_urls)
        if not verified_url:
            if require_fallback and items:
                verified_url = items[0]["url"]
            else:
                logger.warning(
                    "Tarjeta descartada por URL no verificada: %s",
                    piece.get("titulo", "(sin título)"),
                )
                return None

        titulo = normalize_whitespace(str(piece.get("titulo") or "Nota destacada")).replace(
            "—", ":"
        )
        seccion = normalize_whitespace(str(piece.get("seccion") or "Pedagogía"))
        nivel = normalize_whitespace(str(piece.get("nivel") or "Transversal"))
        estrategia = normalizar_estrategia(piece.get("estrategia"))
        titulo = corregir_tildes(titulo)
        resumen = corregir_tildes(_sanitize_summary(str(piece.get("resumen") or "")))
        en_el_aula = corregir_tildes(_sanitize_max_words(str(piece.get("en_el_aula") or ""), 18))
        fuente_nombre = limpiar_fuente(str(piece.get("fuente_nombre") or "Fuente verificada"))

        svg_tipo = str(piece.get("svg_tipo") or "").strip()
        if svg_tipo not in VALID_SVG_TYPES:
            svg_tipo = VALID_SVG_TYPES[fallback_svg_idx % len(VALID_SVG_TYPES)]

        svg_labels = _sanitize_svg_labels(piece.get("svg_labels"), titulo)

        return {
            "titulo": titulo,
            "seccion": seccion,
            "nivel": nivel,
            "estrategia": estrategia,
            "resumen": resumen,
            "en_el_aula": en_el_aula,
            "fuente_nombre": fuente_nombre,
            "url_verificada": verified_url,
            "svg_tipo": svg_tipo,
            "svg_labels": svg_labels,
        }

    apertura = normalize_piece(
        raw_edition.get("apertura", {}), fallback_svg_idx=0, require_fallback=True
    )
    if not apertura:
        raise RuntimeError("No se pudo construir una apertura válida para la edición.")

    tarjetas: list[dict[str, Any]] = []
    used_canon_urls: set[str] = {canonicalize_url(apertura["url_verificada"])}
    raw_tarjetas = raw_edition.get("tarjetas") or []
    if isinstance(raw_tarjetas, list):
        for idx, raw_card in enumerate(raw_tarjetas, start=1):
            card = normalize_piece(
                raw_card, fallback_svg_idx=idx, require_fallback=False
            )
            if card:
                canon = canonicalize_url(card["url_verificada"])
                if canon in used_canon_urls:
                    logger.info(
                        "Tarjeta omitida por URL duplicada en la misma edición: %s",
                        card["titulo"],
                    )
                    continue
                used_canon_urls.add(canon)
                tarjetas.append(card)
            if len(tarjetas) >= 5:
                break

    raw_prompt = raw_edition.get("prompt_del_dia") or {}
    if not isinstance(raw_prompt, dict):
        raw_prompt = {}
    prompt_del_dia = {
        "titulo": corregir_tildes(normalize_whitespace(
            str(raw_prompt.get("titulo") or "Diseño de evaluación con criterio humano")
        ).replace("—", ":")),
        "categoria": normalize_whitespace(
            str(raw_prompt.get("categoria") or "Evaluación")
        ),
        "instruccion": corregir_tildes(_sanitize_max_words(
            str(
                raw_prompt.get("instruccion")
                or "Actúa como diseñador instruccional. Propón una rúbrica de tres criterios para evaluar el razonamiento propio de los estudiantes frente a una tarea asistida con IA."
            ),
            65,
        )),
    }

    raw_slack = raw_edition.get("slack_resumen") or []
    if isinstance(raw_slack, str):
        slack_resumen = [
            normalize_whitespace(line.lstrip("-•* "))
            for line in raw_slack.splitlines()
            if line.strip()
        ]
    elif isinstance(raw_slack, list):
        slack_resumen = [
            normalize_whitespace(str(b)).lstrip("-•* ").replace("—", ":")
            for b in raw_slack
            if str(b).strip()
        ]
    else:
        slack_resumen = []
    if not slack_resumen:
        slack_resumen = [apertura["titulo"]]
    slack_resumen = slack_resumen[:4]

    whatsapp_capsula = str(raw_edition.get("whatsapp_capsula") or "").strip()
    if not whatsapp_capsula:
        whatsapp_capsula = (
            f"*Diario Docente Aumentado*\n"
            f"1. {apertura['titulo']}\n"
            f"2. Prompt del día: {prompt_del_dia['titulo']}\n"
            f"Lee la edición completa en {SITE_URL}"
        )
    elif SITE_URL.rstrip("/") not in whatsapp_capsula:
        whatsapp_capsula = f"{whatsapp_capsula}\n\n{SITE_URL}"

    return {
        "fecha_legible": normalize_whitespace(
            str(raw_edition.get("fecha_legible") or fecha_legible)
        ),
        "apertura": apertura,
        "tarjetas": tarjetas,
        "prompt_del_dia": prompt_del_dia,
        "slack_resumen": slack_resumen,
        "whatsapp_capsula": whatsapp_capsula,
    }


# =============================================================================
# FASE D: GENERACIÓN DE ARCHIVOS HTML, HEMEROTECA, /es/ Y feed.xml
# =============================================================================


ICONOS_SECCION = (
    ("evaluac", "evaluacion"),
    ("estrategia", "estrategia"),
    ("politica", "politica"),
    ("didactica", "foco"),
    ("investigac", "investigacion"),
    ("tecnolog", "laptop"),
    ("herramienta", "laptop"),
    ("comunidad", "personas"),
)


def icono_seccion(seccion: str) -> str:
    clave = _clave_estrategia(seccion)
    return next((icono for raiz, icono in ICONOS_SECCION if raiz in clave), "libro")


def build_jinja_env() -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(ROOT_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    env.globals["enlace_comunidad"] = enlace_comunidad
    env.globals["icono_seccion"] = icono_seccion
    env.globals["sitio_movimiento_url"] = SITIO_MOVIMIENTO_URL
    env.globals["slack_url"] = SLACK_COMUNIDAD_URL
    env.globals["telegram_url"] = TELEGRAM_COMUNIDAD_URL
    return env


def collect_archived_editions() -> list[dict[str, Any]]:
    EDICIONES_DIR.mkdir(parents=True, exist_ok=True)
    editions: list[dict[str, Any]] = []

    for html_file in sorted(EDICIONES_DIR.glob("*.html"), reverse=True):
        date_iso = html_file.stem
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_iso):
            continue  # ignora versiones de correo y otros archivos auxiliares
        try:
            soup = BeautifulSoup(html_file.read_text(encoding="utf-8"), "html.parser")

            def meta_val(name: str, default: str = "") -> str:
                tag = soup.find("meta", attrs={"name": name})
                if tag and tag.get("content"):
                    return normalize_whitespace(tag["content"])
                return default

            headline = meta_val("edition-headline")
            if not headline and soup.find("h1"):
                headline = normalize_whitespace(soup.find("h1").get_text(" ", strip=True))

            # Datos completos de la edición (lecturas, fuentes y prompt) incrustados en la página.
            datos: dict[str, Any] = {}
            bloque = soup.find("script", id="edicion-datos")
            if bloque and bloque.string:
                datos = json.loads(bloque.string)
            tarjetas = datos.get("tarjetas") or []
            piezas = ([datos["apertura"]] if datos.get("apertura") else []) + tarjetas
            prompt = datos.get("prompt_del_dia") or {}
            seccion = meta_val("edition-section", "Edición diaria")

            editions.append(
                {
                    "fecha_iso": date_iso,
                    "fecha_legible": meta_val("edition-date-legible", date_iso),
                    "mes_corto": SPANISH_MONTHS[int(date_iso[5:7])][:3],
                    "numero": numero_edicion(date_iso),
                    "titulo": headline or f"Edición del {date_iso}",
                    "resumen": meta_val("edition-summary", ""),
                    "piezas": meta_val("edition-count", ""),
                    "secciones": list(dict.fromkeys([seccion] + [p["seccion"] for p in piezas])),
                    "titulos": [t["titulo"] for t in tarjetas],
                    "prompt": prompt,
                    "buscar": " ".join(
                        [date_iso, prompt.get("titulo", "")]
                        + [f"{p['titulo']} {p['fuente_nombre']} {p['seccion']} {p['nivel']}" for p in piezas]
                    ),
                    "href": f"ediciones/{html_file.name}",
                }
            )
        except Exception as exc:
            logger.warning("No se pudo indexar %s en hemeroteca: %s", html_file.name, exc)

    return editions


def write_hemeroteca(env: Environment, year: int) -> None:
    ediciones = collect_archived_editions()
    conteo: dict[str, int] = {}
    for ed in ediciones:
        for s in ed["secciones"]:
            conteo[s] = conteo.get(s, 0) + 1
    prompts = [{**ed["prompt"], "numero": ed["numero"]} for ed in ediciones if ed["prompt"].get("instruccion")]
    html_out = env.get_template("hemeroteca_template.html").render(
        site_url=SITE_URL,
        ediciones=ediciones,
        total_ediciones=len(ediciones),
        total_lecturas=sum(int(ed["piezas"] or 0) for ed in ediciones),
        total_prompts=len(prompts),
        secciones=sorted(conteo, key=lambda s: -conteo[s])[:6],
        prompts=prompts[:30],
        year=year,
    )
    (ROOT_DIR / "hemeroteca.html").write_text(html_out, encoding="utf-8")


def write_es_redirect() -> None:
    ES_DIR.mkdir(parents=True, exist_ok=True)
    redirect_html = """<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Redirigiendo | Diario Docente Aumentado</title>
  <meta http-equiv="refresh" content="0; url=../index.html">
  <script>window.location.replace("../index.html");</script>
</head>
<body>
  <p>Redirigiendo a <a href="../index.html">Diario Docente Aumentado</a>...</p>
</body>
</html>
"""
    (ES_DIR / "index.html").write_text(redirect_html, encoding="utf-8")


EMAIL_SEND_HOUR_LOCAL = int(os.getenv("EMAIL_SEND_HOUR_LOCAL", "7"))
DOPPLER_API_BASE = "https://restapi.fromdoppler.com"
DOPPLER_STATE_FILE = ROOT_DIR / "doppler_envios.json"


def _first_sentence(text: str, max_chars: int = 120) -> str:
    clean = normalize_whitespace(text)
    match = re.match(r"(.+?[.!?])(\s|$)", clean)
    sentence = match.group(1) if match else clean
    if len(sentence) > max_chars:
        sentence = sentence[: max_chars - 1].rsplit(" ", 1)[0] + "…"
    return sentence


def _truncate_subject(text: str, max_chars: int = 78) -> str:
    clean = normalize_whitespace(text)
    if len(clean) <= max_chars:
        return clean
    return clean[: max_chars - 1].rsplit(" ", 1)[0] + "…"


def numero_edicion(fecha_iso: str) -> int:
    """N.º de edición = ediciones publicadas antes de esta fecha + 1. Sin estado: regenerar no lo altera."""
    previas = [
        p for p in EDICIONES_DIR.glob("????-??-??.html") if p.stem < fecha_iso
    ]
    return len(previas) + 1


def registrar_edicion(fecha_iso: str, numero: int, items: list[dict[str, Any]], edition: dict[str, Any]) -> None:
    """Registro editorial: candidatas y publicadas, en JSONL mensual (registro/AAAA-MM.jsonl)."""
    try:
        bloques: dict[str, str] = {}
        ap = edition.get("apertura") or {}
        if ap.get("url_verificada"):
            bloques[canonicalize_url(ap["url_verificada"])] = "apertura"
        for i, t in enumerate(edition.get("tarjetas") or [], 1):
            if t.get("url_verificada"):
                bloques[canonicalize_url(t["url_verificada"])] = f"tarjeta {i}"
        edition_url = f"{SITE_URL}ediciones/{fecha_iso}.html"
        filas = []
        vistos = set()
        for it in items:
            url = canonicalize_url(str(it.get("url") or ""))
            if not url or url in vistos:
                continue
            vistos.add(url)
            filas.append({
                "id": f"docente:{fecha_iso}:{url}",
                "diario": "Diario del Docente Aumentado",
                "edicion": "general",
                "numero": numero,
                "fecha": fecha_iso,
                "fuente": it.get("source_name", ""),
                "tipo_fuente": it.get("source_type", ""),
                "titulo": normalize_whitespace(str(it.get("title", "")))[:300],
                "url": url,
                "publicado_en_fuente": str(it.get("published_at", ""))[:19],
                "seleccionada": url in bloques,
                "bloque": bloques.get(url, ""),
                "url_edicion": edition_url,
            })
        destino = ROOT_DIR / "registro" / f"{fecha_iso[:7]}.jsonl"
        destino.parent.mkdir(exist_ok=True)
        previos = destino.read_text(encoding="utf-8").splitlines() if destino.exists() else []
        previos = [l for l in previos if f'"docente:{fecha_iso}:' not in l]
        destino.write_text("\n".join(previos + [json.dumps(f, ensure_ascii=False) for f in filas]) + "\n", encoding="utf-8")
        logger.info("Registro editorial: %d filas en %s.", len(filas), destino.name)
    except Exception as exc:  # el registro nunca debe frenar la edición
        logger.warning("No se pudo escribir el registro editorial: %s", exc)


def registrar_salud_fuentes(fecha_iso: str, source_stats: list[dict[str, Any]], items: list[dict[str, Any]], published_urls: list[str]) -> None:
    """Salud de fuentes por día: estado, ítems hallados, al editor y publicados (registro/salud-AAAA-MM.jsonl)."""
    try:
        publicadas = {canonicalize_url(u) for u in published_urls if u}
        al_editor: dict[str, int] = {}
        pub: dict[str, int] = {}
        for it in items:
            f = str(it.get("source_name", ""))
            al_editor[f] = al_editor.get(f, 0) + 1
            if canonicalize_url(str(it.get("url") or "")) in publicadas:
                pub[f] = pub.get(f, 0) + 1
        filas = []
        for st in source_stats:
            f = str(st.get("source", ""))
            filas.append({
                "id": f"salud:docente:{fecha_iso}:{f}", "fecha": fecha_iso, "diario": "Diario del Docente Aumentado",
                "fuente": f, "tipo": st.get("type", ""), "estado": st.get("status", ""),
                "items": int(st.get("items", 0) or 0), "al_editor": al_editor.get(f, 0), "publicadas": pub.get(f, 0),
                "fallo": 1 if str(st.get("status", "")).upper() == "ERROR" else 0,
                "nota": str(st.get("note", ""))[:160],
            })
        destino = ROOT_DIR / "registro" / f"salud-{fecha_iso[:7]}.jsonl"
        destino.parent.mkdir(exist_ok=True)
        previos = destino.read_text(encoding="utf-8").splitlines() if destino.exists() else []
        previos = [l for l in previos if f'"salud:docente:{fecha_iso}:' not in l]
        destino.write_text("\n".join(previos + [json.dumps(f, ensure_ascii=False) for f in filas]) + "\n", encoding="utf-8")
    except Exception as exc:
        logger.warning("No se pudo registrar la salud de fuentes: %s", exc)


def build_email_context(edition: dict[str, Any], fecha_iso: str) -> dict[str, Any]:
    from urllib.parse import quote

    apertura = edition["apertura"]
    tarjetas = edition["tarjetas"]
    prompt_dia = edition["prompt_del_dia"]
    edition_url = f"{SITE_URL}ediciones/{fecha_iso}.html"

    words = sum(
        len(f"{p['titulo']} {p['resumen']} {p['en_el_aula']}".split())
        for p in [apertura] + tarjetas
    ) + len(prompt_dia["instruccion"].split())
    share_text = (
        f"Diario Docente Aumentado: {apertura['titulo']}. {edition_url}"
    )
    return {
        "site_url": SITE_URL,
        "edition_url": edition_url,
        "fecha_iso": fecha_iso,
        "fecha_legible": edition["fecha_legible"],
        "apertura": apertura,
        "tarjetas": tarjetas,
        "prompt_del_dia": prompt_dia,
        "total_piezas": 1 + len(tarjetas),
        "minutos_lectura": max(2, round(words / 200)),
        "preheader": _first_sentence(apertura["resumen"], 90),
        "numero": numero_edicion(fecha_iso),
        "subject": _truncate_subject(f"N.º {numero_edicion(fecha_iso)} | {apertura['titulo']}"),
        "whatsapp_share_url": "https://wa.me/?text=" + quote(share_text),
        "linkedin_share_url": "https://www.linkedin.com/sharing/share-offsite/?url="
        + quote(edition_url, safe=""),
    }


def render_email_html(edition: dict[str, Any], fecha_iso: str) -> tuple[str, dict[str, Any]]:
    ctx = build_email_context(edition, fecha_iso)
    html_out = build_jinja_env().get_template("email_template.html").render(**ctx)
    return html_out, ctx


def write_rss_feed(
    edition: dict[str, Any], fecha_iso: str, now_local: datetime, email_html: str
) -> None:
    """Un solo ítem por edición: Doppler y los lectores RSS ven una novedad diaria,
    con la edición completa en content:encoded y un resumen limpio en description."""
    pub_date = format_datetime(now_local)
    apertura = edition["apertura"]
    tarjetas = edition["tarjetas"]
    prompt_dia = edition["prompt_del_dia"]
    edition_link = f"{SITE_URL}ediciones/{fecha_iso}.html"

    teaser_parts = [apertura["resumen"]]
    if tarjetas:
        teaser_parts.append(
            "También hoy: " + "; ".join(card["titulo"] for card in tarjetas) + "."
        )
    teaser_parts.append(f"Prompt del día: {prompt_dia['titulo']}.")
    edition_desc = " ".join(teaser_parts)
    edition_title = f"{apertura['titulo']} | Edición {edition['fecha_legible']}"

    safe_html = email_html.replace("]]>", "]]]]><![CDATA[>")
    categories = sorted({apertura["seccion"]} | {c["seccion"] for c in tarjetas})

    item_lines = [
        "    <item>",
        f"      <title>{xml_escape(edition_title)}</title>",
        f"      <link>{xml_escape(edition_link)}</link>",
        f'      <guid isPermaLink="false">edicion-{xml_escape(fecha_iso)}</guid>',
        f"      <pubDate>{xml_escape(pub_date)}</pubDate>",
        *[f"      <category>{xml_escape(cat)}</category>" for cat in categories],
        f"      <description>{xml_escape(edition_desc)}</description>",
        f"      <content:encoded><![CDATA[{safe_html}]]></content:encoded>",
        "    </item>",
    ]

    rss_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/">
  <channel>
    <title>Diario Docente Aumentado</title>
    <link>{xml_escape(SITE_URL)}</link>
    <description>IA, pedagogía y futuros de la educación para docentes universitarios y escolares en Iberoamérica.</description>
    <language>es</language>
    <ttl>720</ttl>
    <lastBuildDate>{xml_escape(pub_date)}</lastBuildDate>
    <atom:link href="{xml_escape(SITE_URL + 'feed.xml')}" rel="self" type="application/rss+xml" />
{chr(10).join(item_lines)}
  </channel>
</rss>
"""
    (ROOT_DIR / "feed.xml").write_text(rss_xml, encoding="utf-8")


# =============================================================================
# FASE F: ENVÍO DEL BOLETÍN POR API DE DOPPLER (OPCIONAL)
# =============================================================================


def _doppler_request(
    method: str, path: str, api_key: str, **kwargs: Any
) -> requests.Response:
    """Llamada a la API de Doppler con reintentos ante 429, 5xx y fallos de red."""
    headers = kwargs.pop("headers", {})
    headers["Authorization"] = f"token {api_key}"
    last_error = ""
    for attempt, wait in enumerate((0, 4, 12, 30)):
        if wait:
            time.sleep(wait)
        try:
            resp = requests.request(
                method, f"{DOPPLER_API_BASE}{path}", headers=headers, timeout=40, **kwargs
            )
        except requests.RequestException as exc:
            last_error = f"red: {exc}"
            logger.warning("Doppler %s %s intento %d falló (%s).", method, path, attempt + 1, last_error)
            continue
        if resp.status_code in (429, 500, 502, 503, 504):
            last_error = f"{resp.status_code}: {resp.text[:200]}"
            logger.warning("Doppler %s %s intento %d devolvió %s.", method, path, attempt + 1, last_error)
            continue
        if resp.status_code >= 400:
            raise RuntimeError(
                f"Doppler {method} {path} -> {resp.status_code}: {resp.text[:800]}"
            )
        return resp
    raise RuntimeError(f"Doppler {method} {path} sin respuesta válida tras reintentos ({last_error})")


def _doppler_find_list_id(account_path: str, api_key: str, list_name: str) -> int:
    page = 1
    while page <= 20:
        data = _doppler_request(
            "GET",
            f"{account_path}/lists",
            api_key,
            params={"page": page, "per_page": 200},
        ).json()
        for item in data.get("items", []):
            if normalize_whitespace(str(item.get("name", ""))).lower() == list_name.lower():
                return int(item.get("listId") or item.get("id"))
        if page >= int(data.get("pagesCount") or 1):
            break
        page += 1
    raise RuntimeError(f"No existe en Doppler una lista llamada '{list_name}'.")


def _doppler_lista_interna(account_path: str, api_key: str) -> int:
    """Lista privada de un solo contacto (el editor) para pruebas y reportes.
    El correo viene del secreto REPORTE_EMAIL: nunca se escribe en el repositorio, que es público."""
    nombre = os.getenv("DOPPLER_LISTA_INTERNA", "Interno Diario Docente (solo editor)")
    correo = os.getenv("REPORTE_EMAIL", "").strip()
    if not correo:
        raise RuntimeError("Falta el secreto REPORTE_EMAIL con el correo del editor.")
    try:
        list_id = _doppler_find_list_id(account_path, api_key, nombre)
    except RuntimeError:
        list_id = 0
        for cuerpo in ({"name": nombre}, {"list": {"name": nombre}}):
            try:
                creada = _doppler_request("POST", f"{account_path}/lists", api_key, json=cuerpo).json()
                list_id = int(creada.get("createdResourceId") or 0)
                if list_id:
                    break
            except RuntimeError as exc:
                logger.warning("Crear lista interna con %s falló: %s", list(cuerpo), str(exc)[:200])
        if not list_id:
            list_id = _doppler_find_list_id(account_path, api_key, nombre)
    for cuerpo in ({"email": correo, "fields": []}, {"subscriber": {"email": correo, "fields": []}}):
        try:
            _doppler_request("POST", f"{account_path}/lists/{list_id}/subscribers", api_key, json=cuerpo)
            break
        except RuntimeError as exc:
            texto = str(exc).lower()
            if "already" in texto or "exist" in texto or "ya " in texto:
                break
            logger.warning("Agregar el contacto a la lista interna falló: %s", str(exc)[:200])
    return list_id


def send_doppler_campaign(
    edition_ctx: dict[str, Any],
    email_html: str,
    fecha_iso: str,
    now_local: datetime,
    list_id: int | None = None,
    guardar: bool = True,
    nombre: str | None = None,
) -> str | None:
    """Crea y programa la campaña del día con el contenido completo.
    Solo actúa si existen DOPPLER_API_KEY y DOPPLER_ACCOUNT; es idempotente por fecha."""
    from urllib.parse import quote

    api_key = os.getenv("DOPPLER_API_KEY", "").strip()
    account = os.getenv("DOPPLER_ACCOUNT", "").strip()
    if not api_key or not account:
        logger.info("Envío por API de Doppler desactivado (faltan DOPPLER_API_KEY o DOPPLER_ACCOUNT).")
        return None

    state: dict[str, Any] = {}
    if DOPPLER_STATE_FILE.exists():
        try:
            state = json.loads(DOPPLER_STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            state = {}
    if guardar and fecha_iso in state:
        logger.info("La campaña de %s ya fue creada en Doppler (%s).", fecha_iso, state[fecha_iso])
        return None

    account_path = f"/accounts/{quote(account, safe='@')}"
    list_name = os.getenv("DOPPLER_LIST_NAME", "Comunidad Docentes Aumentados")
    from_email = os.getenv("DOPPLER_FROM_EMAIL", "docenteaumentado@delalcazarponce.com")
    from_name = os.getenv("DOPPLER_FROM_NAME", "Docente Aumentado")
    reply_to = os.getenv("DOPPLER_REPLY_TO", from_email)

    if list_id is None:
        list_id = _doppler_find_list_id(account_path, api_key, list_name)

    created = _doppler_request(
        "POST",
        f"{account_path}/campaigns",
        api_key,
        json={
            "name": nombre or f"Diario Docente Aumentado {fecha_iso}",
            "fromName": from_name,
            "fromEmail": from_email,
            "replyTo": reply_to,
            "subject": _truncate_subject(edition_ctx["subject"], 95),
            "preheader": _truncate_subject(edition_ctx["preheader"], 90),
        },
    ).json()
    campaign_id = str(created.get("createdResourceId") or "").strip()
    if not campaign_id:
        raise RuntimeError(f"Doppler no devolvió el id de campaña: {created}")
    campaign_path = f"{account_path}/campaigns/{campaign_id}"

    _doppler_request(
        "PUT",
        f"{campaign_path}/content",
        api_key,
        data=email_html.encode("utf-8"),
        headers={"Content-Type": "text/html; charset=utf-8"},
    )
    _doppler_request(
        "PUT", f"{campaign_path}/recipients", api_key, json={"lists": [{"id": list_id}]}
    )

    send_at_local = now_local.replace(
        hour=EMAIL_SEND_HOUR_LOCAL, minute=0, second=0, microsecond=0
    )
    if now_local < send_at_local - timedelta(minutes=10):
        shipping = {
            "type": "scheduled",
            "scheduledDate": send_at_local.astimezone(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%S.000Z"
            ),
        }
    else:
        shipping = {"type": "immediate"}
    _doppler_request("POST", f"{campaign_path}/shippings", api_key, json=shipping)

    if guardar:
        state[fecha_iso] = campaign_id
        keep = sorted(state)[-800:]  # el reporte mensual compara meses: se guarda el historial
        DOPPLER_STATE_FILE.write_text(
            json.dumps({k: state[k] for k in keep}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    logger.info("Campaña Doppler %s creada y enviada como %s.", campaign_id, shipping["type"])
    return campaign_id


def generate_site_files(
    edition: dict[str, Any], fecha_iso: str, now_local: datetime
) -> tuple[str, dict[str, Any]]:
    datos_edicion = {
        "fecha_legible": edition["fecha_legible"],
        "numero": numero_edicion(fecha_iso),
        **{k: edition[k] for k in ("apertura", "tarjetas", "prompt_del_dia", "whatsapp_capsula")},
    }

    env = build_jinja_env()
    page_template = env.get_template("template.html")

    common_ctx = {
        "site_url": SITE_URL,
        "fecha_iso": fecha_iso,
        "fecha_legible": edition["fecha_legible"],
        "numero": numero_edicion(fecha_iso),
        "apertura": edition["apertura"],
        "tarjetas": edition["tarjetas"],
        "prompt_del_dia": edition["prompt_del_dia"],
        "whatsapp_capsula": edition["whatsapp_capsula"],
        "year": now_local.year,
        "datos_edicion": datos_edicion,
    }

    # 1. Portada raíz: index.html
    index_html = page_template.render(
        **common_ctx,
        asset_prefix="",
        is_archive_page=False,
    )
    (ROOT_DIR / "index.html").write_text(index_html, encoding="utf-8")

    # 2. Copia diaria: ediciones/YYYY-MM-DD.html
    EDICIONES_DIR.mkdir(parents=True, exist_ok=True)
    archive_html = page_template.render(
        **common_ctx,
        asset_prefix="../",
        is_archive_page=True,
    )
    (EDICIONES_DIR / f"{fecha_iso}.html").write_text(archive_html, encoding="utf-8")

    # 3. Hemeroteca: hemeroteca.html
    write_hemeroteca(env, now_local.year)

    # 4. Redirección /es/index.html
    write_es_redirect()

    # 5. Versión correo (también publicada como página web)
    email_html, email_ctx = render_email_html(edition, fecha_iso)
    (EDICIONES_DIR / f"{fecha_iso}-correo.html").write_text(email_html, encoding="utf-8")

    # 6. Reemplazo de feed.xml raíz (RSS 2.0, un ítem por edición)
    write_rss_feed(edition, fecha_iso, now_local, email_html)
    return email_html, email_ctx


# =============================================================================
# FASE E: PUBLICACIÓN EN SLACK (BLOCK KIT + CÁPSULA WHATSAPP)
# =============================================================================


def publish_to_slack(
    edition: dict[str, Any], failed_sources: list[str]
) -> None:
    webhook_url = (os.getenv("SLACK_WEBHOOK_URL") or "").strip()
    if not webhook_url:
        logger.info("SLACK_WEBHOOK_URL no configurado; se omite envío a Slack.")
        return

    apertura = edition["apertura"]
    prompt_dia = edition["prompt_del_dia"]
    bullets_md = "\n".join(f"• {item}" for item in edition["slack_resumen"])

    blocks: list[dict[str, Any]] = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": truncate_text(apertura["titulo"], 145),
                "emoji": True,
            },
        },
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"*{edition['fecha_legible']}*  |  {apertura['seccion']} · {apertura['nivel']}",
                }
            ],
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"*Resumen ejecutivo del día*\n{bullets_md}",
            },
        },
        {"type": "divider"},
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"*Prompt del día ({prompt_dia['categoria']}): {prompt_dia['titulo']}*\n"
                    f">{prompt_dia['instruccion']}"
                ),
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"<{SITE_URL}|Leer edición completa>  ·  "
                    f"<{SITE_URL}feed.xml|Feed RSS (feed.xml)>  ·  "
                    f"<{SITE_URL}hemeroteca.html|Hemeroteca>"
                ),
            },
        },
    ]

    if failed_sources:
        sample = "; ".join(failed_sources[:4])
        if len(failed_sources) > 4:
            sample += f" (+{len(failed_sources) - 4} más)"
        blocks.append(
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": f"_Aviso de fuentes con error ({len(failed_sources)}): {truncate_text(sample, 240)}_",
                    }
                ],
            }
        )

    # Mensaje 1: Block Kit
    try:
        r1 = requests.post(
            webhook_url,
            json={
                "text": f"Diario Docente Aumentado | {apertura['titulo']}",
                "blocks": blocks,
            },
            timeout=HTTP_TIMEOUT,
        )
        r1.raise_for_status()
        logger.info("Mensaje 1 (Block Kit) enviado a Slack.")
    except Exception as exc:
        logger.error("Error enviando Mensaje 1 a Slack: %s", exc)

    # Mensaje 2: Cápsula WhatsApp en texto plano
    try:
        r2 = requests.post(
            webhook_url,
            json={
                "text": (
                    "📱 CÁPSULA WHATSAPP (Copiar y reenviar):\n\n"
                    f"{edition['whatsapp_capsula']}"
                )
            },
            timeout=HTTP_TIMEOUT,
        )
        r2.raise_for_status()
        logger.info("Mensaje 2 (Cápsula WhatsApp) enviado a Slack.")
    except Exception as exc:
        logger.error("Error enviando Mensaje 2 a Slack: %s", exc)


def write_github_step_summary(
    fecha_iso: str,
    edition: dict[str, Any],
    source_stats: list[dict[str, Any]],
    failed_sources: list[str],
) -> None:
    summary_path = (os.getenv("GITHUB_STEP_SUMMARY") or "").strip()
    if not summary_path:
        return

    lines = [
        f"## Diario Docente Aumentado ({fecha_iso})",
        "",
        f"- **Apertura:** {edition['apertura']['titulo']}",
        f"- **Tarjetas publicadas:** {len(edition['tarjetas'])}",
        f"- **Fuentes con error:** {len(failed_sources)}",
        f"- **Portada:** {SITE_URL}",
        "",
        "### Salud de fuentes",
        "",
        "| Fuente | Tipo | Estado | Ítems | Detalle |",
        "|---|---|---|---:|---|",
    ]
    for st in source_stats:
        src = str(st.get("source", "")).replace("|", "/")
        typ = str(st.get("type", ""))
        status = str(st.get("status", ""))
        cnt = int(st.get("items", 0))
        note = str(st.get("note", "")).replace("|", "/")
        lines.append(f"| {src} | {typ} | {status} | {cnt} | {note} |")

    try:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    except Exception as exc:
        logger.warning("No se pudo escribir GITHUB_STEP_SUMMARY: %s", exc)


# =============================================================================
# ORQUESTACIÓN PRINCIPAL
# =============================================================================


def _doppler_already_sent(fecha_iso: str) -> bool:
    if not DOPPLER_STATE_FILE.exists():
        return False
    try:
        return fecha_iso in json.loads(DOPPLER_STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return False


def _doppler_configured() -> bool:
    return bool(os.getenv("DOPPLER_API_KEY", "").strip() and os.getenv("DOPPLER_ACCOUNT", "").strip())


def recover_doppler_send(fecha_iso: str, now_local: datetime) -> int:
    """La edición del día ya existe pero su campaña no: envía solo la campaña."""
    from bs4 import BeautifulSoup

    email_path = EDICIONES_DIR / f"{fecha_iso}-correo.html"
    if not email_path.exists():
        logger.error("Modo recuperación: falta %s.", email_path.name)
        return 1
    email_html = email_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(email_html, "html.parser")
    titulo = soup.title.get_text(strip=True).split(" | ")[0] if soup.title else "Diario Docente Aumentado"
    pre = soup.find("div", style=re.compile("display:none"))
    ctx = {
        "subject": _truncate_subject(f"N.º {numero_edicion(fecha_iso)} | {titulo}"),
        "preheader": pre.get_text(strip=True) if pre else "",
    }
    try:
        campaign_id = send_doppler_campaign(ctx, email_html, fecha_iso, now_local)
    except Exception as exc:
        logger.error("Modo recuperación: la campaña de Doppler falló: %s", exc)
        _alert_slack(f"El boletín de {fecha_iso} NO se pudo enviar por Doppler: {exc}")
        return 1
    logger.info("Modo recuperación: campaña %s de %s enviada.", campaign_id, fecha_iso)
    _alert_slack(f"Recuperación: el boletín de {fecha_iso} se envió por Doppler (campaña {campaign_id}).")
    return 0


def _alert_slack(text: str) -> None:
    url = os.getenv("SLACK_WEBHOOK_URL", "").strip()
    if not url:
        return
    try:
        requests.post(url, json={"text": text}, timeout=20)
    except Exception as exc:
        logger.warning("No se pudo enviar la alerta a Slack: %s", exc)


def enviar_prueba(
    edition: dict[str, Any],
    email_html: str,
    email_ctx: dict[str, Any],
    fecha_iso: str,
    now_local: datetime,
    problemas: list[str],
    avisos: list[str],
) -> int:
    """Prueba: la edición real de hoy, con el resultado del control de calidad arriba,
    enviada solo a la lista interna del editor. No toca historial, web publicada ni Slack."""
    from urllib.parse import quote

    prompt = edition["prompt_del_dia"]
    filas = "".join(f"<li>{html.escape(x)}</li>" for x in problemas) or "<li>Sin problemas: se enviaría a la comunidad.</li>"
    filas_avisos = "".join(f"<li>{html.escape(x)}</li>" for x in avisos)
    descartes = ", ".join(f"{k.replace('_', ' ')}: {v}" for k, v in ULTIMOS_DESCARTES.items())
    banner = (
        '<div style="background:#fff6d6;border:2px solid #e0b100;padding:16px;margin:12px;font-family:Arial,sans-serif;font-size:14px;color:#222">'
        "<b>Prueba del Diario con los filtros nuevos (no se envió a la comunidad)</b>"
        f"<p>Control de calidad: {'retendría el envío' if problemas else 'aprobada'}.</p><ul>{filas}</ul>"
        + (f"<p>Avisos:</p><ul>{filas_avisos}</ul>" if filas_avisos else "")
        + f"<p>Prompt del día: {html.escape(prompt['titulo'])} ({html.escape(prompt.get('categoria', ''))}, origen: {html.escape(prompt.get('origen', ''))}). "
        f"Categoría asignada hoy: {html.escape(categoria_del_dia(fecha_iso))}; estrategia: {html.escape(estrategia_del_dia(fecha_iso))}.</p>"
        f"<p>Piezas descartadas por el filtro de novedad: {html.escape(descartes)}.</p></div>"
    )
    cuerpo = re.sub(r"(<body[^>]*>)", lambda m: m.group(1) + banner, email_html, count=1)
    if cuerpo == email_html:
        cuerpo = banner + email_html
    api_key = os.getenv("DOPPLER_API_KEY", "").strip()
    account = os.getenv("DOPPLER_ACCOUNT", "").strip()
    if not api_key or not account:
        logger.error("Prueba: faltan DOPPLER_API_KEY o DOPPLER_ACCOUNT.")
        return 1
    campaign_id = None
    if not os.getenv("REPORTE_EMAIL", "").strip():
        logger.warning("Prueba: falta el secreto REPORTE_EMAIL; se genera la edición sin enviar el correo.")
    else:
        list_id = _doppler_lista_interna(f"/accounts/{quote(account, safe='@')}", api_key)
        ctx = dict(email_ctx)
        ctx["subject"] = "[Prueba] " + _truncate_subject(email_ctx["subject"], 80)
        campaign_id = send_doppler_campaign(
            ctx,
            cuerpo,
            fecha_iso,
            now_local.replace(hour=23, minute=59),  # fuerza envío inmediato
            list_id=list_id,
            guardar=False,
            nombre=f"Prueba Diario {fecha_iso} {now_local:%H%M%S}",
        )
    (ROOT_DIR / "prueba_resultado.json").write_text(
        json.dumps(
            {
                "fecha": fecha_iso,
                "correo_enviado": bool(campaign_id),
                "problemas": problemas,
                "avisos": avisos,
                "apertura": edition["apertura"]["titulo"],
                "tarjetas": [t["titulo"] for t in edition["tarjetas"]],
                "fuentes": [p["fuente_nombre"] for p in [edition["apertura"]] + edition["tarjetas"]],
                "prompt": prompt,
                "descartes": ULTIMOS_DESCARTES,
                "salud_fuentes": [
                    {k: st.get(k) for k in ("source", "type", "status", "items", "note")} for st in ULTIMAS_FUENTES
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    logger.info("Prueba terminada; correo enviado a la lista interna: %s.", bool(campaign_id))
    return 0


def main() -> int:
    now_utc = datetime.now(timezone.utc)
    now_local = now_utc.astimezone(LOCAL_TZ)
    fecha_iso = now_local.date().isoformat()
    fecha_legible = format_spanish_date(now_local)

    logger.info(
        "Iniciando edición %s (%s) -> %s", fecha_iso, fecha_legible, SITE_URL
    )

    # Idempotencia: el workflow corre varias veces cada mañana como respaldo.
    forzar = os.getenv("FORZAR_REGENERACION", "").strip().lower() in ("1", "true", "yes", "si")
    prueba = es_modo_prueba()
    if prueba:
        logger.info("MODO PRUEBA: no se guarda historial, no se publica en Slack y el correo va solo a la lista interna.")
    edition_file = EDICIONES_DIR / f"{fecha_iso}.html"
    if os.getenv("ENVIAR_RETENIDA", "").strip().lower() in ("1", "true", "yes", "si") and not prueba:
        estado_envios = json.loads(DOPPLER_STATE_FILE.read_text(encoding="utf-8")) if DOPPLER_STATE_FILE.exists() else {}
        if estado_envios.get(fecha_iso) == MARCA_RETENIDA:
            estado_envios.pop(fecha_iso)
            DOPPLER_STATE_FILE.write_text(json.dumps(estado_envios, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            logger.info("Envío manual de la edición retenida de %s.", fecha_iso)
            return recover_doppler_send(fecha_iso, now_local)
    if edition_file.exists() and not forzar and not prueba:
        if _doppler_configured() and not _doppler_already_sent(fecha_iso):
            logger.info("La edición %s ya existe; falta su campaña: modo recuperación.", fecha_iso)
            return recover_doppler_send(fecha_iso, now_local)
        logger.info("La edición %s ya está publicada y enviada; nada que hacer.", fecha_iso)
        return 0

    if not SOURCES_FILE.exists():
        logger.error("No se encontró %s", SOURCES_FILE)
        return 1

    sources_cfg = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))

    # FASE A
    estado = cargar_estado()
    seen_antes = {canonicalize_url(u) for u in load_seen_urls()}
    items, allowed_urls, failed_sources, source_stats = ingest_sources(
        sources_cfg, now_utc, estado
    )
    global ULTIMAS_FUENTES
    ULTIMAS_FUENTES = source_stats
    logger.info(
        "Fase A completada: %d ítems seleccionados, %d URLs permitidas, %d fuentes con error.",
        len(items),
        len(allowed_urls),
        len(failed_sources),
    )

    if not items:
        logger.error("No se obtuvieron ítems de ninguna fuente. Se aborta la edición.")
        return 1

    # FASE B
    raw_edition = call_gemini_editor(items, fecha_legible)
    edition = validate_and_normalize_edition(
        raw_edition, items, allowed_urls, fecha_legible
    )
    asegurar_prompt_novedoso(edition, fecha_iso)
    problemas, avisos = control_calidad(edition, items, seen_antes, fecha_iso)
    logger.info("Control de calidad: %d problemas, %d avisos.", len(problemas), len(avisos))
    logger.info(
        "Fase B completada: apertura='%s', tarjetas=%d.",
        edition["apertura"]["titulo"],
        len(edition["tarjetas"]),
    )

    # FASES C y D
    email_html, email_ctx = generate_site_files(edition, fecha_iso, now_local)
    published_urls = [edition["apertura"]["url_verificada"]] + [
        card["url_verificada"] for card in edition["tarjetas"]
    ]

    if prueba:
        return enviar_prueba(edition, email_html, email_ctx, fecha_iso, now_local, problemas, avisos)

    save_seen_urls(load_seen_urls(), published_urls, fecha_iso)
    registrar_edicion(fecha_iso, numero_edicion(fecha_iso), items, edition)
    registrar_salud_fuentes(fecha_iso, source_stats, items, published_urls)
    marcar_uso_interno(edition, items, estado, fecha_iso)
    guardar_estado(estado)
    registrar_control_calidad(fecha_iso, problemas, avisos, edition, ULTIMOS_DESCARTES)
    logger.info(
        "Fases C y D completadas: index.html, ediciones/%s.html, hemeroteca.html, es/index.html, feed.xml y seen_urls.json actualizados.",
        fecha_iso,
    )

    # FASE F (antes de Slack para que un fallo de Slack no bloquee el boletín)
    if problemas:
        estado_envios = json.loads(DOPPLER_STATE_FILE.read_text(encoding="utf-8")) if DOPPLER_STATE_FILE.exists() else {}
        estado_envios[fecha_iso] = MARCA_RETENIDA  # evita que el respaldo de las 05:47 la envíe
        DOPPLER_STATE_FILE.write_text(json.dumps(dict(sorted(estado_envios.items())), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        _alert_slack(
            f"Control de calidad: el boletín de {fecha_iso} NO se envió por correo. "
            + " ".join(problemas)
            + f" La edición quedó en la web: {SITE_URL}ediciones/{fecha_iso}.html. "
            "Para enviarla igual, ejecuta la edición diaria con la opción 'Enviar la edición retenida'."
        )
    else:
        try:
            send_doppler_campaign(email_ctx, email_html, fecha_iso, now_local)
        except Exception as exc:
            logger.error("No se pudo crear la campaña en Doppler: %s", exc)
            failed_sources.append(f"Doppler API: {exc}")

    # FASE E
    publish_to_slack(edition, failed_sources)
    write_github_step_summary(fecha_iso, edition, source_stats, failed_sources)
    logger.info("Pipeline completado con éxito.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
