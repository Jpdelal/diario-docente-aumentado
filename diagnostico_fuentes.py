#!/usr/bin/env python3
"""Diagnóstico de fuentes: ejecuta solo la ingesta (Fase A) y reporta cada fuente.

No llama a Gemini, no genera archivos, no publica en Slack ni envía correos.
El reporte se imprime en consola y, en GitHub Actions, en el resumen del job.
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone

import main


def run() -> int:
    now_utc = datetime.now(timezone.utc)
    sources_cfg = json.loads(main.SOURCES_FILE.read_text(encoding="utf-8"))
    items, allowed_urls, failed, stats = main.ingest_sources(sources_cfg, now_utc)

    by_type = Counter(it.get("source_type", "?") for it in items)
    lines = [
        f"## Diagnóstico de fuentes · {now_utc.astimezone(main.LOCAL_TZ):%Y-%m-%d %H:%M} (hora Ecuador)",
        "",
        f"Ítems seleccionados para la edición: **{len(items)}** "
        f"(mínimo deseable: {main.MIN_ITEMS_TARGET}) · por tipo: "
        + (", ".join(f"{k}: {v}" for k, v in sorted(by_type.items())) or "ninguno"),
        "",
        "| Tipo | Fuente | Estado | Ítems | Detalle |",
        "|---|---|---|---|---|",
    ]
    for st in stats:
        estado = st["status"] if st["status"] != "OK" or st["items"] else "SIN NOVEDADES"
        note = str(st.get("note", "")).replace("|", "/")
        lines.append(f"| {st['type']} | {st['source']} | {estado} | {st['items']} | {note} |")

    lines += ["", "### Ítems seleccionados", ""]
    for it in items:
        lines.append(f"- [{it['source_type']}] {it['source_name']}: {it['title'][:90]}")

    report = "\n".join(lines)
    print(report)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(report + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(run())
