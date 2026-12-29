"""Envía por email las licitaciones nuevas del día a cada suscriptor de pago, según sus filtros.

Los suscriptores se guardan en el secreto SUSCRIPTORES de GitHub (nunca en el repositorio), como JSON:
[
  {"email": "cliente@empresa.es", "nombre": "Instalaciones Pérez", "plan": "pro",
   "sectores": ["Fotovoltaica y autoconsumo"], "comunidades": ["Comunidad de Madrid"],
   "presupuestoMinimo": 20000, "palabras": ["colegio"]}
]
"plan" es "pro" o "empresa". "vertical" es la web a la que se suscribió ("energia", por defecto, o
"comunicacion"; ver web/verticales.py). Los suscriptores "empresa" reciben además, los lunes, el ranking completo
de empresas adjudicatarias en CSV. Una lista vacía o un filtro ausente significa "todo".

Con STRIPE_KEY, además, se leen solos los clientes de Stripe: cada suscripción activa o en prueba con
metadatos proyecto=licitaciones y sus alertas (alerta1…alerta5, que el cliente guarda en gracias.html a través
de arcaslab.es/api/licitaciones/alerta). Quien cancela deja de recibir avisos sin hacer nada más.

Variables: SMTP_HOST, SMTP_PORT (465), SMTP_USER, SMTP_PASS, REMITENTE, STRIPE_KEY (opcional).
Lee web/privado/<vertical>/nuevas_hoy.json y ranking_completo.json.
Con --prueba no envía nada: escribe los correos en web/privado/correos/.
"""
from __future__ import annotations

import argparse
import csv
import html
import io
import re
import sys
import json
import os
import smtplib
import ssl
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage

from src.filtros import normalizar


def _euros(v) -> str:
    if v in (None, ""):
        return "sin importe publicado"
    return f"{v:,.0f} €".replace(",", ".")


def filtrar(licitaciones: list[dict], s: dict) -> list[dict]:
    sectores = set(s.get("sectores") or [])
    comunidades = set(s.get("comunidades") or [])
    minimo = s.get("presupuestoMinimo")
    palabras = [normalizar(p) for p in s.get("palabras") or [] if p.strip()]
    salida = []
    for r in licitaciones:
        if sectores and not sectores.intersection(r.get("sectores") or []):
            continue
        if comunidades and r.get("comunidadAutonoma") not in comunidades:
            continue
        importe = r.get("presupuestoSinIva") or r.get("valorEstimado")
        if minimo and (importe is None or importe < minimo):
            continue
        if palabras and not any(p in normalizar(r.get("titulo") or "") for p in palabras):
            continue
        salida.append(r)
    return salida


PORTAL_CLIENTES = "https://billing.stripe.com/p/login/eVq14n0SwcAa859bPB0VO00"
VIVAS = {"active", "trialing", "past_due"}


def _stripe_get(clave: str, ruta: str, params: dict) -> dict:
    url = "https://api.stripe.com/v1/" + ruta + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {clave}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def suscripciones_stripe(clave: str) -> list[dict]:
    """Todas las suscripciones de la cuenta (paginando). Se filtran después por estado y metadatos."""
    salida, params = [], {"status": "all", "limit": 100}
    while True:
        d = _stripe_get(clave, "subscriptions", params)
        salida += d.get("data", [])
        if not d.get("has_more"):
            return salida
        params["starting_after"] = d["data"][-1]["id"]


def asegurar_tokens(clave: str, subs: list[dict]) -> None:
    """Da un enlace privado (token) a las suscripciones de Licitaciones que aún no lo tienen, por ejemplo
    si el cliente cerró la página de gracias sin configurar su alerta. Así puede recibir el recordatorio."""
    import secrets
    for sub in subs:
        m = sub.get("metadata") or {}
        if m.get("proyecto") == "licitaciones" and sub.get("status") in VIVAS and not m.get("token"):
            t = secrets.token_urlsafe(18)
            datos = {"metadata[token]": t}
            if not m.get("email"):
                cliente = _stripe_get(clave, f"customers/{sub['customer']}", {}) if sub.get("customer") else {}
                if cliente.get("email"):
                    datos["metadata[email]"] = cliente["email"]
            req = urllib.request.Request(f"https://api.stripe.com/v1/subscriptions/{sub['id']}",
                                         data=urllib.parse.urlencode(datos).encode(), method="POST",
                                         headers={"Authorization": f"Bearer {clave}"})
            with urllib.request.urlopen(req, timeout=30) as r:
                sub["metadata"] = json.load(r).get("metadata") or {}


def url_gestion(url_web: str, sub_id: str, token: str) -> str:
    return f"{url_web}/gracias.html?" + urllib.parse.urlencode({"s": sub_id, "t": token})


def suscriptores_de_stripe(subs: list[dict], url_vertical, hoy: date | None = None) -> tuple[list[dict], list[dict]]:
    """Convierte las suscripciones en suscriptores (uno por alerta) y en recordatorios para quien aún no la ha
    configurado (se avisa el día 1 y el día 3 después de contratar)."""
    hoy = hoy or date.today()
    suscriptores, recordatorios = [], []
    for sub in subs:
        m = sub.get("metadata") or {}
        if m.get("proyecto") != "licitaciones" or sub.get("status") not in VIVAS or not m.get("token"):
            continue
        vertical = m.get("vertical") or "energia"
        gestion = url_gestion(url_vertical(vertical), sub["id"], m["token"])
        alertas = []
        for i in range(1, 6):
            try:
                if m.get(f"alerta{i}"):
                    alertas.append(json.loads(m[f"alerta{i}"]))
            except ValueError:
                print(f"Alerta {i} mal guardada en {sub['id']}", file=sys.stderr)
        if not m.get("email"):
            continue
        if not alertas:
            dias = (hoy - datetime.fromtimestamp(sub.get("created", 0), timezone.utc).date()).days
            if dias in (1, 3):
                recordatorios.append({"email": m["email"], "vertical": vertical, "gestion": gestion})
            continue
        seguir = [x for x in (m.get("seguir") or "").split("|") if x]
        guardadas = [x for x in (m.get("guardadas") or "").split("|") if x]
        for i, a in enumerate(alertas):
            suscriptores.append({"email": m["email"], "nombre": "", "plan": m.get("plan") or "pro", "vertical": vertical,
                                 "sectores": a.get("sectores") or [], "comunidades": a.get("comunidades") or [],
                                 "presupuestoMinimo": a.get("minimo") or None, "palabras": a.get("palabras") or [],
                                 "gestion": gestion,
                                 # Empresas seguidas y guardadas son de la suscripción: van solo con su primera alerta.
                                 "seguir": seguir if i == 0 else [], "guardadas": guardadas if i == 0 else []})
    return suscriptores, recordatorios


def pie_html(url_web: str, gestion: str | None) -> str:
    if gestion:
        return (f'<p style="color:#4a5563;font-size:13px">Puedes ver todas las abiertas en <a href="{url_web}">{url_web}</a>.<br>'
                f'<a href="{html.escape(gestion)}" style="color:#4a5563">Cambiar mi alerta</a> · '
                f'<a href="{PORTAL_CLIENTES}" style="color:#4a5563">Facturas o baja</a></p>')
    return (f'<p style="color:#4a5563;font-size:13px">Puedes ver todas las abiertas en <a href="{url_web}">{url_web}</a>. '
            f'Para cambiar tus filtros o darte de baja, responde a este correo.</p>')


def recordatorio_html(gestion: str) -> str:
    return ('<div style="font-family:Arial,sans-serif;color:#1b2430;max-width:640px">'
            '<p>Hola:</p><p>Tu suscripción está activa, pero aún no nos has dicho qué licitaciones quieres recibir.</p>'
            f'<p><a href="{html.escape(gestion)}" style="display:inline-block;background:#2456a6;color:#fff;padding:12px 18px;'
            'border-radius:8px;text-decoration:none;font-weight:600">Configurar mi alerta</a></p>'
            '<p style="color:#4a5563;font-size:13px">Es un minuto: sectores, comunidades, importe mínimo y palabras clave. '
            'A la mañana siguiente recibirás las nuevas.</p></div>')


def historico_html(h: dict | None) -> str:
    """Una línea con lo que suele pasar en ese órgano: rebaja mediana, ofertas y quién gana."""
    if not h or not h.get("n"):
        return ""
    partes = []
    if h.get("baja") is not None and h.get("nBajas", 0) >= 2:
        partes.append(f"rebaja mediana {h['baja'] * 100:.0f} %".replace(".", ","))
    if h.get("ofertas"):
        partes.append(f"{h['ofertas']:g} ofertas de mediana".replace(".", ","))
    if h.get("ganadores"):
        partes.append(("la ganó " if h["n"] == 1 else "suele ganar ") + html.escape(h["ganadores"][0].rstrip(".")))
    if not partes:
        return ""
    cuando = "en su última adjudicación" if h["n"] == 1 else f'en sus {h["n"]} adjudicaciones recientes'
    return f'<br><span style="color:#6b5a00;font-size:13px">Este órgano, {cuando}: {", ".join(partes)}.</span>'


def _cola_id(r: dict) -> str:
    """Número final del id de la Plataforma (lo que guarda la web al marcar la estrella)."""
    return str(r.get("id") or "").rstrip("/").rsplit("/", 1)[-1]


def de_seguidas(adjudicadas: list[dict], seguir: list[str]) -> list[dict]:
    """Adjudicaciones nuevas ganadas por alguna empresa seguida (por NIF exacto o nombre contenido)."""
    claves = [normalizar(x).upper() for x in seguir if x.strip()]
    salida = []
    for a in adjudicadas:
        for g in a.get("adjudicatarios") or []:
            nif = (g.get("nif") or "").upper().replace("-", "")
            nombre = normalizar(g.get("nombre") or "").upper()
            if any(c == nif or (len(c) >= 4 and c in nombre) for c in claves):
                salida.append({**a, "ganador": g})
                break
    return salida


def _filas_ganadas(lista: list[dict], url_web: str) -> str:
    filas = []
    for a in lista:
        g = a["ganador"]
        filas.append(
            f'<tr><td style="padding:10px 0;border-bottom:1px solid #d9dee5">'
            f'<b>{html.escape(g.get("nombre") or "")}</b> ha ganado '
            f'<a href="{html.escape(a.get("urlDetalle") or url_web)}" style="color:#2456a6">{html.escape(a.get("titulo") or "")}</a><br>'
            f'<span style="color:#4a5563">{html.escape(a.get("organoContratacion") or "")} · '
            f'{_euros(g.get("importe"))} (presupuesto {_euros(a.get("presupuestoSinIva"))})</span></td></tr>')
    return f'<table style="width:100%;border-collapse:collapse">{"".join(filas)}</table>'


def _filas_previstas(lista: list[dict], url_web: str) -> str:
    filas = []
    for p in lista:
        filas.append(
            f'<tr><td style="padding:10px 0;border-bottom:1px solid #d9dee5">'
            f'<a href="{html.escape(p.get("urlDetalle") or url_web)}" style="color:#2456a6;font-weight:600">'
            f'{html.escape(p.get("titulo") or "")}</a><br>'
            f'<span style="color:#4a5563">{html.escape(p.get("organoContratacion") or "")} · '
            f'{html.escape(p.get("comunidadAutonoma") or "")} · hoy lo tiene {html.escape(", ".join(p.get("adjudicatarios") or []) or "—")}</span><br>'
            f'<span>Vence {"el " if p.get("finOrigen") == "publicado" else "hacia el "}{p.get("finContrato")}: '
            f'nueva licitación probable desde {p.get("relicitacion")[:7]}</span></td></tr>')
    return f'<table style="width:100%;border-collapse:collapse">{"".join(filas)}</table>'


def _filas(lista: list[dict], url_web: str) -> str:
    filas = []
    for r in lista:
        plazo = r.get("fechaLimite") or "sin fecha"
        filas.append(
            f'<tr><td style="padding:10px 0;border-bottom:1px solid #d9dee5">'
            f'<a href="{html.escape(r.get("urlDetalle") or url_web)}" style="color:#2456a6;font-weight:600">'
            f'{html.escape(r.get("titulo") or "")}</a><br>'
            f'<span style="color:#4a5563">{html.escape(r.get("organoContratacion") or "")} · '
            f'{html.escape(r.get("comunidadAutonoma") or "")}</span><br>'
            f'<span>{_euros(r.get("presupuestoSinIva") or r.get("valorEstimado"))} · plazo hasta {plazo}</span>'
            f'{historico_html(r.get("historico"))}'
            f'</td></tr>'
        )
    return f'<table style="width:100%;border-collapse:collapse">{"".join(filas)}</table>'


def cuerpo_html(nombre: str, lista: list[dict], url_web: str, gestion: str | None = None,
                cierran: list[dict] | None = None, guardadas: list[dict] | None = None,
                ganadas: list[dict] | None = None, previstas: list[dict] | None = None) -> str:
    cierran = cierran or []
    partes = [f'<div style="font-family:Arial,sans-serif;color:#1b2430;max-width:640px">',
              f'<p>Hola{(" " + html.escape(nombre)) if nombre else ""}:</p>']
    if lista:
        partes.append(f'<p>Hoy hay <b>{len(lista)}</b> {"licitación nueva que encaja" if len(lista) == 1 else "licitaciones nuevas que encajan"} con tu alerta.</p>')
        partes.append(_filas(lista, url_web))
    if cierran:
        partes.append(f'<p style="margin-top:22px"><b>⏳ {"Cierra" if len(cierran) == 1 else "Cierran"} en 3 días</b> '
                      f'({len(cierran)} de tu alerta): última oportunidad para presentar oferta.</p>')
        partes.append(_filas(cierran, url_web))
    if guardadas:
        partes.append(f'<p style="margin-top:22px"><b>★ Tus guardadas</b>: plazo a punto de acabar.</p>')
        partes.append(_filas(guardadas, url_web))
    if ganadas:
        partes.append(f'<p style="margin-top:22px"><b>👁 Empresas que sigues</b>: {len(ganadas)} '
                      f'{"adjudicación nueva" if len(ganadas) == 1 else "adjudicaciones nuevas"}.</p>')
        partes.append(_filas_ganadas(ganadas, url_web))
    if previstas:
        partes.append(f'<p style="margin-top:22px"><b>🔁 Se volverán a licitar</b>: contratos de tu alerta que vencen en los '
                      f'próximos 6 meses. Prepárate antes de que salgan.</p>')
        partes.append(_filas_previstas(previstas, url_web))
    partes.append(f'{pie_html(url_web, gestion)}</div>')
    return "".join(partes)


def asunto(tema: str, n: int, n_cierran: int) -> str:
    if n:
        base = f"{n} licitación {tema} nueva para ti" if n == 1 else f"{n} licitaciones {tema} nuevas para ti"
        return base + (f" y {n_cierran} que cierra{'' if n_cierran == 1 else 'n'} en 3 días" if n_cierran else "")
    if n_cierran:
        return (f"Cierra en 3 días: 1 licitación {tema} de tu alerta" if n_cierran == 1
                else f"Cierran en 3 días: {n_cierran} licitaciones {tema} de tu alerta")
    return "Ranking semanal de empresas adjudicatarias"


def ranking_csv(ranking: list[dict]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Empresa", "NIF", "Contratos ganados", "Importe adjudicado (€)", "Comunidades", "Sectores"])
    for e in ranking:
        w.writerow([e["nombre"], e["nif"], e["contratos"], str(e["importe"]).replace(".", ","),
                    ", ".join(e["comunidades"]), ", ".join(e["sectores"])])
    return ("﻿" + buf.getvalue()).encode("utf-8")


def ranking_xlsx(ranking: list[dict]) -> bytes | None:
    """Ranking en Excel (.xlsx) con formato: cabecera fija, filtros e importes en euros. None sin openpyxl."""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
    except ImportError:
        return None
    wb = Workbook()
    ws = wb.active
    ws.title = "Ranking"
    cab = ["Puesto", "Empresa", "NIF", "Contratos ganados", "Importe adjudicado (€ sin IVA)", "Comunidades", "Sectores"]
    ws.append(cab)
    for i, e in enumerate(ranking, 1):
        ws.append([i, e["nombre"], e["nif"] or None, e["contratos"], e["importe"] or 0,
                   ", ".join(e["comunidades"]), ", ".join(e["sectores"])])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="22272D")
        c.alignment = Alignment(vertical="center", wrap_text=True)
    for fila in ws.iter_rows(min_row=2, min_col=5, max_col=5):
        fila[0].number_format = '#,##0 "€"'
    for col, ancho in zip("ABCDEFG", (8, 48, 13, 12, 18, 40, 44)):
        ws.column_dimensions[col].width = ancho
    ws.row_dimensions[1].height = 32
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--privado", default="web/privado")
    ap.add_argument("--prueba", action="store_true")
    args = ap.parse_args()

    from web.verticales import VERTICALES, url_vertical

    suscriptores = json.loads(os.environ.get("SUSCRIPTORES") or "[]")
    recordatorios = []
    if os.environ.get("STRIPE_KEY"):
        clave_stripe = os.environ["STRIPE_KEY"].strip()
        subs = suscripciones_stripe(clave_stripe)
        asegurar_tokens(clave_stripe, subs)
        de_stripe, recordatorios = suscriptores_de_stripe(subs, url_vertical)
        print(f"Stripe: {len(de_stripe)} alertas y {len(recordatorios)} recordatorios.")
        suscriptores += de_stripe
    if not suscriptores and not recordatorios:
        print("Sin suscriptores: no se envía nada.")
        return

    datos = {}
    for clave in VERTICALES:
        carpeta = os.path.join(args.privado, clave)
        if os.path.exists(os.path.join(carpeta, "nuevas_hoy.json")):
            with open(os.path.join(carpeta, "nuevas_hoy.json"), encoding="utf-8") as f:
                nuevas = json.load(f)
            with open(os.path.join(carpeta, "ranking_completo.json"), encoding="utf-8") as f:
                ranking_v = json.load(f)
            def opcional(nombre: str) -> list:
                ruta = os.path.join(carpeta, nombre)
                if not os.path.exists(ruta):
                    return []
                with open(ruta, encoding="utf-8") as f:
                    return json.load(f)
            datos[clave] = (nuevas, ranking_v, opcional("cierran_pronto.json"), opcional("plazos.json"),
                            opcional("adjudicadas_hoy.json"), opcional("previstas.json"))
    remitente_base = os.environ.get("REMITENTE") or os.environ.get("SMTP_USER", "")
    es_lunes = date.today().weekday() == 0

    mensajes = []
    for s in suscriptores:
        clave = s.get("vertical") or "energia"
        if clave not in datos:
            print(f"Suscriptor con vertical desconocida o sin datos: {clave}", file=sys.stderr)
            continue
        nuevas, ranking, cierran_v, plazos_v, adjudicadas_v, previstas_v = datos[clave]
        url_web = url_vertical(clave)
        tema = VERTICALES[clave]["config"]["tema"]
        # Mismo buzón, con el nombre de la web a la que está suscrito.
        remitente = re.sub(r"^[^<]*<", f'{VERTICALES[clave]["config"]["nombre"]} <', remitente_base) \
            if "<" in remitente_base else remitente_base
        lista = filtrar(nuevas, s)
        cierran = filtrar(cierran_v, s)
        mias = set(s.get("guardadas") or [])
        ya = {r.get("id") for r in lista + cierran}
        guardadas = [r for r in plazos_v if _cola_id(r) in mias and r.get("id") not in ya]
        ganadas = de_seguidas(adjudicadas_v, s.get("seguir") or [])
        hasta = (date.today() + timedelta(days=183)).isoformat()
        previstas = [p for p in filtrar(previstas_v, s) if p.get("finContrato", "") <= hasta][:15] if es_lunes else []
        adjuntar = s.get("plan") == "empresa" and es_lunes
        if not lista and not cierran and not guardadas and not ganadas and not previstas and not adjuntar:
            continue
        m = EmailMessage()
        m["From"] = remitente
        m["To"] = s["email"]
        m["Subject"] = asunto(tema, len(lista), len(cierran)) if (lista or cierran) else (
            f"Tus guardadas: {len(guardadas)} cierra{'' if len(guardadas) == 1 else 'n'} pronto" if guardadas
            else f"Empresas que sigues: {len(ganadas)} adjudicaci{'ón' if len(ganadas) == 1 else 'ones'} nueva{'' if len(ganadas) == 1 else 's'}"
            if ganadas else f"Resumen semanal de licitaciones {tema}")
        m.set_content(m["Subject"] + ". Abre el correo en HTML para verlas.")
        m.add_alternative(cuerpo_html(s.get("nombre", ""), lista, url_web, s.get("gestion"), cierran,
                                      guardadas, ganadas, previstas), subtype="html")
        if adjuntar:
            xlsx = ranking_xlsx(ranking)
            if xlsx:
                m.add_attachment(xlsx, maintype="application",
                                 subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                 filename=f"ranking-adjudicatarios-{date.today().isoformat()}.xlsx")
            else:
                m.add_attachment(ranking_csv(ranking), maintype="text", subtype="csv",
                                 filename=f"ranking-adjudicatarios-{date.today().isoformat()}.csv")
        mensajes.append(m)

    for r in recordatorios:
        nombre_web = VERTICALES.get(r["vertical"], VERTICALES["energia"])["config"]["nombre"]
        m = EmailMessage()
        m["From"] = re.sub(r"^[^<]*<", f"{nombre_web} <", remitente_base) if "<" in remitente_base else remitente_base
        m["To"] = r["email"]
        m["Subject"] = "Configura tu alerta de licitaciones"
        m.set_content("Configura tu alerta: " + r["gestion"])
        m.add_alternative(recordatorio_html(r["gestion"]), subtype="html")
        mensajes.append(m)

    if args.prueba:
        carpeta = os.path.join(args.privado, "correos")
        os.makedirs(carpeta, exist_ok=True)
        for i, m in enumerate(mensajes):
            with open(os.path.join(carpeta, f"{i:03d}.eml"), "wb") as f:
                f.write(bytes(m))
        print(f"Modo prueba: {len(mensajes)} correos escritos en {carpeta}")
        return

    contexto = ssl.create_default_context()
    with smtplib.SMTP_SSL(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "465")), context=contexto) as srv:
        usuario, clave = os.environ["SMTP_USER"].strip(), os.environ["SMTP_PASS"].strip()
        if not (usuario.isascii() and clave.isascii()):
            raise SystemExit("SMTP_USER o SMTP_PASS tiene caracteres no válidos (tildes, ª, º...): "
                             "vuelve a pegarlos copiándolos del CSV de SES.")
        srv.login(usuario, clave)
        for m in mensajes:
            srv.send_message(m)
    print(f"Enviados {len(mensajes)} correos ({len(suscriptores)} alertas, {len(recordatorios)} recordatorios).")


if __name__ == "__main__":
    main()
