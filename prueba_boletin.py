#!/usr/bin/env python3
"""Envío de prueba del boletín ya publicado, sin regenerar la edición ni publicar en Slack.

Toma ediciones/<fecha>-correo.html (por defecto, la más reciente) y crea en Doppler una
campaña marcada como PRUEBA, con envío inmediato a la lista indicada.
"""

from __future__ import annotations

import os
import re
import sys
from datetime import datetime

from bs4 import BeautifulSoup

import main


def latest_email_file(fecha: str | None):
    if fecha:
        path = main.EDICIONES_DIR / f"{fecha}-correo.html"
        if not path.exists():
            raise SystemExit(f"No existe {path.name}.")
        return path
    files = sorted(main.EDICIONES_DIR.glob("*-correo.html"))
    if not files:
        raise SystemExit("No hay versiones de correo publicadas todavía.")
    return files[-1]


def run() -> int:
    path = latest_email_file(os.getenv("FECHA_PRUEBA", "").strip() or None)
    fecha_iso = path.name.replace("-correo.html", "")
    email_html = path.read_text(encoding="utf-8")
    soup = BeautifulSoup(email_html, "html.parser")

    titulo = soup.title.get_text(strip=True).split(" | ")[0] if soup.title else "Edición de prueba"
    pre = soup.find("div", style=re.compile("display:none"))
    ctx = {
        "subject": "[PRUEBA] " + main._truncate_subject(titulo, 68),
        "preheader": pre.get_text(strip=True) if pre else "",
    }

    os.environ["DOPPLER_LIST_NAME"] = os.getenv("LISTA_PRUEBA", "").strip() or os.getenv(
        "DOPPLER_LIST_NAME", "Comunidad Docentes Aumentados"
    )
    # Estado aislado: una prueba nunca bloquea ni consume el envío diario real.
    main.DOPPLER_STATE_FILE = main.ROOT_DIR / ".doppler_prueba.json"
    now_local = datetime.now(main.LOCAL_TZ)
    campaign_id = main.send_doppler_campaign(
        ctx,
        email_html,
        f"{fecha_iso}-prueba-{now_local.strftime('%H%M%S')}",
        now_local.replace(hour=23, minute=59),  # fuerza envío inmediato
    )
    if not campaign_id:
        print("No se creó la campaña: revisa DOPPLER_API_KEY y DOPPLER_ACCOUNT.")
        return 1
    print(f"Campaña de prueba {campaign_id} enviada a '{os.environ['DOPPLER_LIST_NAME']}'.")
    return 0


if __name__ == "__main__":
    sys.exit(run())
