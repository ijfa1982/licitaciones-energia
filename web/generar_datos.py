"""Genera los datos de la web (licitaciones abiertas y adjudicaciones) a partir del feed oficial.

Se ejecuta a diario en GitHub Actions. Reutiliza el lector y los filtros del Actor de Apify, así que
la web y el Actor clasifican igual. Los datos del día anterior se descargan de la propia web publicada
para ir acumulando un histórico sin necesidad de base de datos.

Lee el feed una sola vez y reparte lo leído entre las webs de cada sector (web/verticales.py).

Uso:
    python -m web.generar_datos --salida web/build --privado web/privado
    (deja web/build/<vertical>/data/*.json y web/privado/<vertical>/*.json)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from src.catalogo import FEED_LICITACIONES
from src.catalogo import SECTORES
from src.filtros import Config, clasificar, dias_restantes
from src.main import MADRID, descargar, recorrer
from src.parser import parse_iso

DIAS_ADJUDICACIONES = 120   # histórico para el ranking de empresas
DIAS_AVISO_PLAZO = 3  # aviso por correo de las que cierran en 3 días
DIAS_PRIMERA_VEZ = 10       # cuánto se lee la primera vez, sin datos previos
TIEMPO_MAXIMO_LECTURA = 45 * 60  # segundos; si la Plataforma va lenta se para y publica lo leído
# La Plataforma tiene cortes de varios minutos: se reintenta durante ~20 min antes de rendirse.
ESPERAS_REINTENTO = (30, 60, 120, 240, 300)
CAMPOS_LICITACION = [
    "id", "expediente", "titulo", "estado", "organoContratacion", "comunidadAutonoma", "codigoNuts",
    "municipio", "tipoContrato", "procedimiento", "presupuestoSinIva", "valorEstimado", "fechaLimite",
    "horaLimite", "sectores", "relevancia", "urlDetalle", "actualizado", "cpv",
    "organoNif", "duracion", "numeroLotes", "documentos", "finContrato",
]


def _leer_json(url: str) -> Optional[dict]:
    try:
        if url.startswith("http"):
            with urllib.request.urlopen(url, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        with open(url, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001 - la primera ejecución no tiene datos previos
        return None


def _recortar(rec: dict) -> dict:
    return {k: rec.get(k) for k in CAMPOS_LICITACION}


def reclasificar(lista: list[dict], cfg: Optional[Config] = None) -> list[dict]:
    """Vuelve a clasificar con el filtro actual (y los sectores de la vertical), descartando lo que no encaja."""
    cfg = cfg or Config()
    salida = []
    for r in lista:
        sectores, _, relevancia = clasificar(r, cfg)
        if sectores:
            salida.append({**r, "sectores": [SECTORES[s]["nombre"] if s in SECTORES else s for s in sectores],
                           "relevancia": relevancia})
    return salida


def combinar(previos: dict, nuevos: list[dict], hoy, cfg: Optional[Config] = None) -> tuple[list[dict], list[dict], list[dict]]:
    """Mezcla los datos previos con lo leído hoy. Devuelve (abiertas, adjudicaciones, nuevas_hoy)."""
    abiertas = {r["id"]: r for r in reclasificar(previos.get("abiertas", []), cfg)}
    adjudicaciones = {r["id"]: r for r in reclasificar(previos.get("adjudicaciones", []), cfg)}
    nuevos = reclasificar(nuevos, cfg)
    conocidas = set(abiertas) | set(adjudicaciones)
    nuevas_hoy = []

    for rec in nuevos:
        clave = rec.get("id") or rec.get("expediente")
        if not clave:
            continue
        estado = rec.get("estado")
        if estado in ("ADJ", "RES"):
            abiertas.pop(clave, None)
            ganadores = rec.get("adjudicatarios") or []
            if not ganadores and rec.get("adjudicatario"):
                ganadores = [{"nombre": rec["adjudicatario"], "nif": rec.get("adjudicatarioNif"),
                              "importeSinIva": rec.get("importeAdjudicacion")}]
            d = _recortar(rec)
            d["adjudicatarios"] = [
                {"nombre": g.get("nombre"), "nif": g.get("nif"), "importe": g.get("importeSinIva"),
                 "lote": g.get("lote"), "ofertas": g.get("ofertas"), "fecha": g.get("fechaAdjudicacion")}
                for g in ganadores if g.get("nombre")
            ]
            if d["adjudicatarios"]:
                adjudicaciones[clave] = d
        elif estado in ("PUB", "PRE"):
            d = _recortar(rec)
            if clave not in conocidas:
                nuevas_hoy.append(d)
            abiertas[clave] = d
        else:  # EV (en evaluación), ANUL...: deja de estar abierta
            abiertas.pop(clave, None)

    def vigente(r):
        dias = dias_restantes(r.get("fechaLimite"), hoy)
        return dias is None or dias >= 0

    nuevas_hoy = [r for r in nuevas_hoy if vigente(r)]
    corte = (hoy - timedelta(days=DIAS_ADJUDICACIONES)).isoformat()
    abiertas_l = sorted((r for r in abiertas.values() if vigente(r)),
                        key=lambda r: (r.get("fechaLimite") or "9999", r.get("titulo") or ""))
    adj_l = sorted((r for r in adjudicaciones.values() if (r.get("actualizado") or "") >= corte),
                   key=lambda r: r.get("actualizado") or "", reverse=True)
    return abiertas_l, adj_l, nuevas_hoy


def _percentil(valores: list[float], q: float) -> Optional[float]:
    v = sorted(valores)
    if not v:
        return None
    i = (len(v) - 1) * q
    lo, hi = int(i), min(int(i) + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (i - lo), 4)


def _mediana(valores: list[float]) -> Optional[float]:
    v = sorted(valores)
    if not v:
        return None
    m = len(v) // 2
    return v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2


def baja(a: dict) -> Optional[float]:
    """Rebaja sobre el presupuesto (0,18 = 18 %) de una adjudicación de un solo ganador, o None si no es fiable."""
    gs = a.get("adjudicatarios") or []
    pres, imp = a.get("presupuestoSinIva"), (gs[0].get("importe") if len(gs) == 1 else None)
    if not pres or not imp or pres <= 0 or (a.get("numeroLotes") or 1) > 1:
        return None
    r = imp / pres
    # Adjudicado exactamente por el presupuesto suele ser un contrato a precios unitarios (suministros):
    # no dice nada de la rebaja, así que no cuenta.
    return round(1 - r, 4) if 0.1 <= r < 0.999 else None


def inteligencia(adjudicaciones: list[dict], abiertas: list[dict]) -> dict:
    """Histórico útil para preparar ofertas: rebaja mediana, ofertas recibidas y quién gana, por órgano y sector.

    Solo se publican los órganos que tienen alguna licitación abierta (lo que la web necesita).
    """
    def acumular(clave_de) -> dict:
        g: dict = {}
        for a in adjudicaciones:
            for k in clave_de(a):
                e = g.setdefault(k, {"n": 0, "bajas": [], "ofertas": [], "ganadores": {}})
                e["n"] += 1
                b = baja(a)
                if b is not None:
                    e["bajas"].append(b)
                for x in a.get("adjudicatarios") or []:
                    if x.get("ofertas"):
                        e["ofertas"].append(x["ofertas"])
                    nombre = x.get("nombre")
                    if nombre:
                        e["ganadores"][nombre] = e["ganadores"].get(nombre, 0) + 1
        salida = {}
        for k, e in g.items():
            salida[k] = {
                "n": e["n"],
                "baja": _mediana(e["bajas"]), "nBajas": len(e["bajas"]),
                # Mitad central de las rebajas ganadoras (con 4 o más datos): el rango para fijar el precio.
                "bajaP25": _percentil(e["bajas"], .25) if len(e["bajas"]) >= 4 else None,
                "bajaP75": _percentil(e["bajas"], .75) if len(e["bajas"]) >= 4 else None,
                "ofertas": _mediana(e["ofertas"]),
                "ganadores": sorted(e["ganadores"], key=e["ganadores"].get, reverse=True)[:3],
            }
        return salida

    organos_abiertos = {r.get("organoContratacion") for r in abiertas}
    por_organo = acumular(lambda a: [a["organoContratacion"]] if a.get("organoContratacion") in organos_abiertos else [])
    por_sector = acumular(lambda a: a.get("sectores") or [])
    for e in por_sector.values():
        e.pop("ganadores", None)  # el detalle por empresa del sector es del ranking de pago
    return {"organos": por_organo, "sectores": por_sector}


MESES_PREVISION = 24      # ventana de contratos que vencen y se volverán a licitar
MESES_ANTELACION = 3      # las Administraciones suelen licitar el relevo unos meses antes del fin
_UNIDADES = {"DAY": 1 / 30.44, "MON": 1, "ANN": 12}


def _sumar_meses(d: date, meses: float) -> date:
    total = d.year * 12 + (d.month - 1) + int(round(meses))
    return date(total // 12, total % 12 + 1, min(d.day, 28))


def fin_estimado(a: dict) -> tuple[Optional[date], str]:
    """Fin del contrato adjudicado: el publicado o, si no, fecha de adjudicación (o de publicación) + duración."""
    if a.get("finContrato"):
        try:
            return date.fromisoformat(a["finContrato"][:10]), "publicado"
        except ValueError:
            pass
    m = re.match(r"^\s*([\d.,]+)\s*(DAY|MON|ANN)\s*$", a.get("duracion") or "")
    if not m:
        return None, ""
    meses = float(m.group(1).replace(",", ".")) * _UNIDADES[m.group(2)]
    if not 1 <= meses <= 120:
        return None, ""
    fechas = [g.get("fecha") for g in a.get("adjudicatarios") or [] if g.get("fecha")]
    base = min(fechas) if fechas else (a.get("actualizado") or "")[:10]
    try:
        return _sumar_meses(date.fromisoformat(base[:10]), meses), "estimado"
    except ValueError:
        return None, ""


def previstas(adjudicaciones: list[dict], hoy: date) -> list[dict]:
    """Contratos adjudicados que vencen en los próximos MESES_PREVISION meses: se volverán a licitar."""
    limite = _sumar_meses(hoy, MESES_PREVISION)
    salida = []
    for a in adjudicaciones:
        fin, origen = fin_estimado(a)
        if not fin or not hoy <= fin <= limite:
            continue
        gs = a.get("adjudicatarios") or []
        salida.append({
            "id": a.get("id"), "titulo": a.get("titulo"), "organoContratacion": a.get("organoContratacion"),
            "comunidadAutonoma": a.get("comunidadAutonoma"), "codigoNuts": a.get("codigoNuts"),
            "sectores": a.get("sectores") or [], "presupuestoSinIva": a.get("presupuestoSinIva"),
            "importeAdjudicado": sum(g.get("importe") or 0 for g in gs) or None,
            "adjudicatarios": [g.get("nombre") for g in gs if g.get("nombre")][:3],
            "finContrato": fin.isoformat(), "finOrigen": origen,
            "relicitacion": _sumar_meses(fin, -MESES_ANTELACION).isoformat(), "urlDetalle": a.get("urlDetalle"),
        })
    salida.sort(key=lambda x: x["finContrato"])
    return salida


def ranking(adjudicaciones: list[dict]) -> list[dict]:
    """Empresas que más contratos de energía ganan (agrupadas por NIF o, si falta, por nombre)."""
    grupos: dict[str, dict] = {}
    for a in adjudicaciones:
        for g in a.get("adjudicatarios") or []:
            nif = (g.get("nif") or "").upper()
            clave = nif if len(nif) == 9 and "*" not in nif else (g.get("nombre") or "").upper()
            e = grupos.setdefault(clave, {"nombre": g.get("nombre"), "nif": nif if clave == nif else "",
                                          "contratos": 0, "importe": 0.0, "comunidades": {}, "sectores": {}})
            e["contratos"] += 1
            e["importe"] += g.get("importe") or 0
            ca = a.get("comunidadAutonoma") or "Sin comunidad"
            e["comunidades"][ca] = e["comunidades"].get(ca, 0) + 1
            for s in a.get("sectores") or []:
                e["sectores"][s] = e["sectores"].get(s, 0) + 1
    salida = []
    for e in grupos.values():
        e["comunidades"] = sorted(e["comunidades"], key=e["comunidades"].get, reverse=True)[:3]
        e["sectores"] = sorted(e["sectores"], key=e["sectores"].get, reverse=True)[:2]
        e["importe"] = round(e["importe"], 2)
        salida.append(e)
    salida.sort(key=lambda e: (-e["contratos"], -e["importe"]))
    return salida


async def leer_feed(desde_dias: int, ahora: datetime, log=print, sectores: Optional[list[str]] = None) -> list[dict]:
    cfg = Config(estados=["PUB", "PRE", "EV", "ADJ", "RES", "ANUL"], excluir_vencidas=False)
    if sectores:
        cfg.sectores = list(sectores)
    leidos: list[dict] = []

    async def guardar(lote):
        leidos.extend(lote)

    async def fetch(url):
        return await descargar(url, intentos=len(ESPERAS_REINTENTO) + 1, esperas=ESPERAS_REINTENTO)

    import time
    fin = time.monotonic() + TIEMPO_MAXIMO_LECTURA
    try:
        await recorrer([FEED_LICITACIONES], cfg, fetch=fetch, guardar=guardar, log=log,
                       max_paginas=150, dias_atras=desde_dias, max_resultados=100000, ahora=ahora,
                       segundos_restantes=lambda: fin - time.monotonic())
    except Exception as e:  # noqa: BLE001
        if not leidos:
            raise  # sin nada leído no se publica: la web se queda con los datos de ayer
        # Lo más reciente ya está leído; lo que falte lo recoge mañana el solape de días.
        log(f"AVISO: la Plataforma dejó de responder ({e}); se publica lo leído ({len(leidos)} registros)")
    return leidos


def guardar_vertical(salida: str, privado: str, ahora: datetime, previos: dict, nuevos: list[dict], hoy,
                     cfg: Config) -> dict:
    abiertas, adjudicaciones, nuevas_hoy = combinar(previos, nuevos, hoy, cfg)
    rank = ranking(adjudicaciones)
    intel = inteligencia(adjudicaciones, abiertas)
    # Copia con la línea de histórico de cada licitación para el correo de alerta (no va a la web).
    nuevas_hoy = [{**r, "historico": intel["organos"].get(r.get("organoContratacion"))} for r in nuevas_hoy]
    previas = previstas(adjudicaciones, hoy)
    # Adjudicaciones que no estaban ayer: para avisar a quien sigue a esa empresa.
    ids_previas = {a.get("id") for a in previos.get("adjudicaciones", [])}
    adjudicadas_hoy = [a for a in adjudicaciones if a.get("id") not in ids_previas] if ids_previas else []
    # Plazos a 3 y a 1 día, para avisar de las licitaciones que el suscriptor ha guardado con la estrella.
    plazos = [{"id": r.get("id"), "titulo": r.get("titulo"), "organoContratacion": r.get("organoContratacion"),
               "comunidadAutonoma": r.get("comunidadAutonoma"), "presupuestoSinIva": r.get("presupuestoSinIva"),
               "valorEstimado": r.get("valorEstimado"), "fechaLimite": r.get("fechaLimite"),
               "horaLimite": r.get("horaLimite"), "urlDetalle": r.get("urlDetalle"),
               "dias": dias_restantes(r.get("fechaLimite"), hoy)}
              for r in abiertas if dias_restantes(r.get("fechaLimite"), hoy) in (1, 3)]
    os.makedirs(salida, exist_ok=True)
    os.makedirs(privado, exist_ok=True)
    datos = {"actualizado": ahora.isoformat(timespec="seconds"), "abiertas": abiertas,
             "adjudicaciones": adjudicaciones}
    # Lo que carga la web: abiertas completas y solo el top 10 del ranking (el ranking completo es de pago).
    publico = {"actualizado": datos["actualizado"], "abiertas": abiertas,
               "ranking": rank[:10], "empresasRanking": len(rank), "adjudicacionesAnalizadas": len(adjudicaciones),
               "nuevasHoy": len(nuevas_hoy), "inteligencia": intel,
               # Muestra de contratos que vencen pronto (la lista completa y filtrada va en el correo de pago).
               "previstas": previas[:8], "previstasTotal": len(previas)}
    # Abiertas cuyo plazo acaba dentro de DIAS_AVISO_PLAZO días (no las nuevas de hoy: ya van en la alerta).
    ids_nuevas = {r.get("id") for r in nuevas_hoy}
    cierran = [{**r, "historico": intel["organos"].get(r.get("organoContratacion"))} for r in abiertas
               if r.get("id") not in ids_nuevas and dias_restantes(r.get("fechaLimite"), hoy) == DIAS_AVISO_PLAZO]
    # El histórico completo (con todas las adjudicaciones y NIF) ya no se publica: es la base del ranking de
    # pago. Se guarda en la carpeta privada y pasa de un día a otro en la caché de GitHub Actions.
    for carpeta, nombre, contenido in ((privado, ARCHIVO_HISTORIAL, datos), (salida, "web.json", publico),
                                       (privado, "nuevas_hoy.json", nuevas_hoy),
                                       (privado, "cierran_pronto.json", cierran),
                                       (privado, "ranking_completo.json", rank),
                                       (privado, "previstas.json", previas),
                                       (privado, "adjudicadas_hoy.json", adjudicadas_hoy),
                                       (privado, "plazos.json", plazos)):
        with open(os.path.join(carpeta, nombre), "w", encoding="utf-8") as f:
            json.dump(contenido, f, ensure_ascii=False, separators=(",", ":"))
    return {"abiertas": len(abiertas), "nuevas": len(nuevas_hoy), "adjudicaciones": len(adjudicaciones),
            "empresas": len(rank)}


ARCHIVO_HISTORIAL = "historial.json"


def cargar_previos(privado: str, clave: str, url_publica: str) -> dict:
    """Histórico del día anterior: el de la caché privada; si no está, el que se publicaba antes en la web."""
    ruta = os.path.join(privado, clave, ARCHIVO_HISTORIAL)
    if os.path.exists(ruta):
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    p = _leer_json(url_publica)
    if p:
        print(f"{clave}: histórico recuperado de la web publicada (primera vez sin caché)")
        return p
    print(f"AVISO {clave}: no hay histórico previo; se empieza con los últimos {DIAS_PRIMERA_VEZ} días")
    return {}


def main() -> None:
    from web.verticales import VERTICALES, url_vertical

    ap = argparse.ArgumentParser()
    ap.add_argument("--salida", default="web/build", help="carpeta con una subcarpeta por vertical")
    ap.add_argument("--privado", default="web/privado", help="carpeta que no se publica (alertas, CSV)")
    ap.add_argument("--sin-previos", action="store_true", help="no descargar los datos publicados ayer")
    args = ap.parse_args()

    ahora = datetime.now(timezone.utc)
    hoy = ahora.astimezone(MADRID).date()
    previos = {}
    dias = 2
    for clave in VERTICALES:
        p = None if args.sin_previos else cargar_previos(args.privado, clave, f"{url_vertical(clave)}/data/datos.json")
        previos[clave] = p or {}
        ultima = parse_iso(p.get("actualizado")) if p else None
        # Un día de solape por el retraso con el que la Plataforma publica el feed.
        dias = max(dias, min(DIAS_PRIMERA_VEZ, (ahora - ultima).days + 2) if ultima else DIAS_PRIMERA_VEZ)
    todos = list(dict.fromkeys(s for v in VERTICALES.values() for s in v["sectores"]))
    print(f"Leyendo el feed: {dias} días hacia atrás para {len(VERTICALES)} webs")
    nuevos = asyncio.run(leer_feed(dias, ahora, sectores=todos))

    for clave, v in VERTICALES.items():
        cfg = Config(sectores=list(v["sectores"]))
        r = guardar_vertical(os.path.join(args.salida, clave, "data"), os.path.join(args.privado, clave),
                             ahora, previos[clave], nuevos, hoy, cfg)
        print(f"{clave}: abiertas {r['abiertas']} · nuevas hoy {r['nuevas']} · adjudicaciones "
              f"{r['adjudicaciones']} · empresas en ranking {r['empresas']}")


if __name__ == "__main__":
    main()
