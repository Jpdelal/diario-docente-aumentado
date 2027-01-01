#!/usr/bin/env python3
"""Reporte quincenal (y cierre mensual) de suscriptores y boletines del Diario Docente Aumentado.

El día 16 reporta del 1 al 15 del mes; el día 1 reporta del 16 al fin del mes anterior y
agrega el cierre del mes completo. Con REPORTE_MES=AAAA-MM reporta ese mes completo.
Lee en Doppler los resultados de cada campaña del periodo (ids en doppler_envios.json) y el
total de suscriptores de la lista de la comunidad, arma un resumen en HTML y lo envía
solo al editor, por la lista interna de un contacto (correo en el secreto REPORTE_EMAIL).

El repositorio es público: este script no imprime cifras en los registros ni guarda el
reporte en el repositorio. Solo informa si se envió.
Uso: python reporte_doppler.py  (quincena según la fecha) o REPORTE_MES=AAAA-MM (mes completo)
"""

from __future__ import annotations

import html
import json
import os
import re
import sys
from datetime import datetime, timedelta
from urllib.parse import quote

import main

DIAS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


def mes_objetivo() -> str:
    pedido = os.getenv("REPORTE_MES", "").strip()
    if re.fullmatch(r"\d{4}-\d{2}", pedido):
        return pedido
    hoy = datetime.now(main.LOCAL_TZ).date().replace(day=1)
    return (hoy - timedelta(days=1)).strftime("%Y-%m")


def mes_anterior(mes: str) -> str:
    d = datetime.strptime(mes + "-01", "%Y-%m-%d").date()
    return (d - timedelta(days=1)).strftime("%Y-%m")


def nombre_mes(mes: str) -> str:
    anio, m = mes.split("-")
    return f"{main.SPANISH_MONTHS[int(m)]} de {anio}"


def titulo_edicion(fecha: str) -> str:
    pagina = main.EDICIONES_DIR / f"{fecha}.html"
    if pagina.exists():
        m = re.search(r'id="edicion-datos"[^>]*>(.*?)</script>', pagina.read_text(encoding="utf-8"), re.S)
        if m:
            try:
                return json.loads(m.group(1))["apertura"]["titulo"]
            except Exception:
                pass
    return f"Edición del {fecha}"


def entero(d: dict, *claves: str) -> int:
    for c in claves:
        v = d.get(c)
        if isinstance(v, (int, float)):
            return int(v)
    return 0


def resultados_mes(mes: str, envios: dict, account_path: str, api_key: str) -> list[dict]:
    return resultados_rango(f"{mes}-01", f"{mes}-31", envios, account_path, api_key)


def resultados_rango(inicio: str, fin: str, envios: dict, account_path: str, api_key: str) -> list[dict]:
    filas = []
    for fecha, cid in sorted(envios.items()):
        if not (inicio <= fecha <= fin) or not str(cid).isdigit():
            continue
        try:
            r = main._doppler_request("GET", f"{account_path}/campaigns/{cid}/results-summary", api_key).json()
        except Exception as exc:
            main.logger.warning("Sin resultados para una campaña del %s (%s).", fecha, type(exc).__name__)
            continue
        entregados = entero(r, "successFullDeliveries", "successfulDeliveries") or entero(r, "totalShipped")
        filas.append({
            "fecha": fecha,
            "titulo": titulo_edicion(fecha),
            "destinatarios": entero(r, "totalRecipients"),
            "entregados": entregados,
            "aperturas": entero(r, "uniqueOpens"),
            "clics": entero(r, "uniqueClicks"),
            "clics_totales": entero(r, "totalClicks"),
            "bajas": entero(r, "totalUnsubscribers"),
            "rebotes_duros": entero(r, "totalHardBounces"),
            "rebotes_suaves": entero(r, "totalSoftBounces"),
        })
    return filas


def pct(a: int, b: int) -> float:
    return (100.0 * a / b) if b else 0.0


def resumen(filas: list[dict]) -> dict:
    ent = sum(f["entregados"] for f in filas)
    ape = sum(f["aperturas"] for f in filas)
    cli = sum(f["clics"] for f in filas)
    return {
        "envios": len(filas),
        "destinatarios_inicio": filas[0]["destinatarios"] if filas else 0,
        "destinatarios_fin": filas[-1]["destinatarios"] if filas else 0,
        "entregados": ent,
        "aperturas": ape,
        "clics": cli,
        "bajas": sum(f["bajas"] for f in filas),
        "rebotes_duros": sum(f["rebotes_duros"] for f in filas),
        "rebotes_suaves": sum(f["rebotes_suaves"] for f in filas),
        "tasa_entrega": pct(ent, sum(f["destinatarios"] for f in filas)),
        "tasa_apertura": pct(ape, ent),
        "tasa_clic": pct(cli, ent),
        "clic_sobre_apertura": pct(cli, ape),
    }


def suscriptores_lista(account_path: str, api_key: str) -> int | None:
    nombre = os.getenv("DOPPLER_LIST_NAME", "Comunidad Docentes Aumentados").lower()
    try:
        data = main._doppler_request("GET", f"{account_path}/lists", api_key, params={"page": 1, "per_page": 200}).json()
        for item in data.get("items", []):
            if main.normalize_whitespace(str(item.get("name", ""))).lower() == nombre:
                return entero(item, "subscribersCount", "amountSubscribers", "subscribers")
    except Exception as exc:
        main.logger.warning("No se pudo leer el total de la lista (%s).", type(exc).__name__)
    return None


def fmt(n: float, dec: int = 0) -> str:
    texto = f"{n:,.{dec}f}"
    return texto.replace(",", "X").replace(".", ",").replace("X", ".")


def variacion(actual: float, previo: float, puntos: bool = False) -> str:
    if not previo:
        return ""
    if puntos:
        d = actual - previo
        return f" ({'+' if d >= 0 else ''}{fmt(d, 1)} pp frente al mes anterior)"
    d = pct(actual - previo, previo)
    return f" ({'+' if d >= 0 else ''}{fmt(d, 1)} % frente al mes anterior)"


def recomendaciones(filas: list[dict], res: dict, prev: dict) -> list[str]:
    recs = []
    if filas:
        por_dia: dict[int, list[float]] = {}
        for f in filas:
            dia = datetime.strptime(f["fecha"], "%Y-%m-%d").weekday()
            por_dia.setdefault(dia, []).append(pct(f["aperturas"], f["entregados"]))
        medias = {d: sum(v) / len(v) for d, v in por_dia.items() if v}
        if len(medias) >= 3:
            mejor = max(medias, key=medias.get)
            peor = min(medias, key=medias.get)
            recs.append(
                f"El {DIAS[mejor]} tuvo la mejor apertura promedio ({fmt(medias[mejor], 1)} %) y el {DIAS[peor]} la más baja "
                f"({fmt(medias[peor], 1)} %). Conviene dejar las piezas de mayor valor para los días fuertes."
            )
    if prev.get("tasa_apertura") and res["tasa_apertura"] < prev["tasa_apertura"] - 2:
        recs.append("La apertura bajó más de 2 puntos: vale revisar asuntos y preencabezados de las ediciones con menos aperturas.")
    if res["tasa_entrega"] and res["tasa_entrega"] < 97:
        recs.append("La entrega está bajo 97 %: conviene limpiar los rebotes duros de la lista.")
    if res["entregados"] and pct(res["bajas"], res["entregados"]) > 0.3:
        recs.append("Las bajas superan el 0,3 % de lo entregado: revisa si la frecuencia diaria encaja con la comunidad.")
    if not recs:
        recs.append("Sin alertas este mes: las métricas se mantienen estables.")
    return recs


def periodo_quincenal(hoy) -> tuple[str, str, str, str, str, str | None]:
    """(inicio, fin, inicio_prev, fin_prev, etiqueta, mes_cerrado)."""
    if hoy.day >= 16:
        inicio = hoy.replace(day=1)
        fin = hoy.replace(day=15)
        fin_prev = inicio - timedelta(days=1)
        inicio_prev = fin_prev.replace(day=16)
        mes_cerrado = None
    else:
        fin = hoy.replace(day=1) - timedelta(days=1)
        inicio = fin.replace(day=16)
        inicio_prev = fin.replace(day=1)
        fin_prev = fin.replace(day=15)
        mes_cerrado = fin.strftime("%Y-%m")
    mes_txt = main.SPANISH_MONTHS[inicio.month]
    etiqueta = f"del {inicio.day} al {fin.day} de {mes_txt} de {inicio.year}"
    return inicio.isoformat(), fin.isoformat(), inicio_prev.isoformat(), fin_prev.isoformat(), etiqueta, mes_cerrado


def bloque_cierre(mes: str, res_mes: dict) -> str:
    filas = [
        ("Boletines enviados", fmt(res_mes["envios"])),
        ("Destinatarios del primer y último envío", f"{fmt(res_mes['destinatarios_inicio'])} y {fmt(res_mes['destinatarios_fin'])}"),
        ("Bajas", fmt(res_mes["bajas"])),
        ("Apertura única", f"{fmt(res_mes['tasa_apertura'], 1)} %"),
        ("Clic único sobre entregados", f"{fmt(res_mes['tasa_clic'], 2)} %"),
    ]
    celdas = "".join(
        f"<tr><td style='padding:6px 8px;border-bottom:1px solid #e5e7eb'>{k}</td><td style='padding:6px 8px;border-bottom:1px solid #e5e7eb;text-align:right'><b>{v}</b></td></tr>"
        for k, v in filas
    )
    return f"<h3>Cierre de {nombre_mes(mes)}</h3><table style='border-collapse:collapse;width:100%;font-size:14px'>{celdas}</table>"


def construir_html(mes: str, filas: list[dict], res: dict, prev: dict, total_lista: int | None, titulo_periodo: str | None = None, extra: str = "", tipo: str = "mensual") -> str:
    neto = res["destinatarios_fin"] - res["destinatarios_inicio"]
    altas = max(neto + res["bajas"] + res["rebotes_duros"], 0)
    # Los rankings ignoran envíos muy chicos (por ejemplo, las primeras pruebas con 2 destinatarios).
    minimo = max(10, int(0.2 * max((f["entregados"] for f in filas), default=0)))
    comparables = [f for f in filas if f["entregados"] >= minimo] or filas
    top_ape = sorted(comparables, key=lambda f: pct(f["aperturas"], f["entregados"]), reverse=True)[:5]
    top_cli = sorted(comparables, key=lambda f: pct(f["clics"], f["entregados"]), reverse=True)[:5]
    bajos = sorted(comparables, key=lambda f: pct(f["aperturas"], f["entregados"]))[:3]

    def tabla(lista, metrica):
        filas_html = "".join(
            f"<tr><td style='padding:4px 8px'>{f['fecha']}</td><td style='padding:4px 8px'>{html.escape(f['titulo'])}</td>"
            f"<td style='padding:4px 8px;text-align:right'>{fmt(pct(f[metrica], f['entregados']), 1)} %</td></tr>"
            for f in lista
        )
        return f"<table style='border-collapse:collapse;font-size:13px;width:100%'>{filas_html}</table>"

    estilo = "font-family:Arial,sans-serif;color:#1f2937;max-width:680px;margin:0 auto;padding:16px"
    datos = [
        ("Suscriptores en la lista hoy", fmt(total_lista) if total_lista is not None else "sin dato"),
        ("Destinatarios del primer y último envío", f"{fmt(res['destinatarios_inicio'])} y {fmt(res['destinatarios_fin'])} (neto {'+' if neto >= 0 else ''}{fmt(neto)})"),
        ("Altas estimadas", fmt(altas)),
        ("Bajas", fmt(res["bajas"])),
        ("Rebotes duros y suaves", f"{fmt(res['rebotes_duros'])} y {fmt(res['rebotes_suaves'])}"),
        ("Boletines enviados", fmt(res["envios"])),
        ("Tasa de entrega", f"{fmt(res['tasa_entrega'], 1)} %"),
        ("Apertura única", f"{fmt(res['tasa_apertura'], 1)} %" + variacion(res["tasa_apertura"], prev.get("tasa_apertura", 0), True).replace("mes anterior", "periodo anterior")),
        ("Clic único sobre entregados", f"{fmt(res['tasa_clic'], 2)} %" + variacion(res["tasa_clic"], prev.get("tasa_clic", 0), True).replace("mes anterior", "periodo anterior")),
        ("Clics sobre aperturas", f"{fmt(res['clic_sobre_apertura'], 1)} %"),
    ]
    filas_datos = "".join(
        f"<tr><td style='padding:6px 8px;border-bottom:1px solid #e5e7eb'>{k}</td><td style='padding:6px 8px;border-bottom:1px solid #e5e7eb;text-align:right'><b>{v}</b></td></tr>"
        for k, v in datos
    )
    recs = "".join(f"<li>{html.escape(r)}</li>" for r in recomendaciones(filas, res, prev))
    return f"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8"><title>Reporte {tipo} del Diario, {titulo_periodo or nombre_mes(mes)}</title></head>
<body><div style="{estilo}">
<h2 style="margin:0 0 4px">Reporte {tipo} del Diario Docente Aumentado</h2>
<p style="margin:0 0 16px;color:#6b7280">{(titulo_periodo or nombre_mes(mes)).capitalize()} · datos de Doppler · enviado solo al editor</p>
<table style="border-collapse:collapse;width:100%;font-size:14px">{filas_datos}</table>
<h3>Ediciones con mejor apertura</h3>{tabla(top_ape, 'aperturas')}
<h3>Ediciones con más clics</h3>{tabla(top_cli, 'clics')}
<h3>Ediciones con menor apertura</h3>{tabla(bajos, 'aperturas')}
<h3>Lectura del periodo</h3><ul>{recs}</ul>
{extra}
<p style="font-size:12px;color:#6b7280">Las altas se estiman con la diferencia de destinatarios entre el primer y el último envío, más bajas y rebotes duros. Los clics y aperturas son únicos por campaña.</p>
</div></body></html>"""


def run() -> int:
    api_key = os.getenv("DOPPLER_API_KEY", "").strip()
    account = os.getenv("DOPPLER_ACCOUNT", "").strip()
    if not api_key or not account:
        print("Faltan DOPPLER_API_KEY o DOPPLER_ACCOUNT.")
        return 1
    account_path = f"/accounts/{quote(account, safe='@')}"
    envios = json.loads(main.DOPPLER_STATE_FILE.read_text(encoding="utf-8")) if main.DOPPLER_STATE_FILE.exists() else {}
    ahora = datetime.now(main.LOCAL_TZ)
    total_lista = suscriptores_lista(account_path, api_key)
    if os.getenv("REPORTE_MES", "").strip():
        mes = mes_objetivo()
        filas = resultados_mes(mes, envios, account_path, api_key)
        if not filas:
            print(f"No hay campañas con resultados para {mes}.")
            return 1
        res = resumen(filas)
        prev_filas = resultados_mes(mes_anterior(mes), envios, account_path, api_key)
        prev = resumen(prev_filas) if prev_filas else {}
        cuerpo = construir_html(mes, filas, res, prev, total_lista)
        asunto = f"Reporte mensual del Diario Docente Aumentado, {nombre_mes(mes)}"
        clave = mes
    else:
        inicio, fin, inicio_prev, fin_prev, etiqueta, mes_cerrado = periodo_quincenal(ahora.date())
        filas = resultados_rango(inicio, fin, envios, account_path, api_key)
        if not filas:
            print("No hay campañas con resultados en la quincena.")
            return 1
        res = resumen(filas)
        prev_filas = resultados_rango(inicio_prev, fin_prev, envios, account_path, api_key)
        prev = resumen(prev_filas) if prev_filas else {}
        extra = ""
        if mes_cerrado:
            filas_mes = resultados_mes(mes_cerrado, envios, account_path, api_key)
            if filas_mes:
                extra = bloque_cierre(mes_cerrado, resumen(filas_mes))
        mes = inicio[:7]
        cuerpo = construir_html(mes, filas, res, prev, total_lista, etiqueta, extra, "quincenal")
        asunto = f"Reporte quincenal del Diario Docente Aumentado, {etiqueta}"
        clave = f"{inicio}_{fin}"
    list_id = main._doppler_lista_interna(account_path, api_key)
    ctx = {
        "subject": asunto,
        "preheader": "Suscriptores, aperturas, clics y mejores ediciones del periodo",
    }
    campana = main.send_doppler_campaign(
        ctx, cuerpo, f"reporte-{clave}", ahora.replace(hour=23, minute=59),
        list_id=list_id, guardar=False, nombre=f"Reporte Diario {clave} {ahora:%H%M%S}",
    )
    print(f"Reporte {clave} enviado a la lista interna." if campana else "No se creó la campaña del reporte.")
    estado = os.getenv("REPORTE_ESTADO_ARCHIVO", "").strip()
    if estado:
        with open(estado, "w", encoding="utf-8") as fh:
            json.dump({"periodo": clave, "enviado": bool(campana), "campanas_leidas": len(filas)}, fh)
    return 0 if campana else 1


if __name__ == "__main__":
    sys.exit(run())
