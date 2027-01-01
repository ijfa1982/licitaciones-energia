"""Fase 0 del módulo CAE: cuántas ventas públicas de ahorros energéticos y cuántas obras con ahorro hubo en 2026.

Lee los archivos mensuales de la Plataforma de Contratación (PLACSP) —perfiles de la propia Plataforma
(sindicación 643) y plataformas autonómicas agregadas (sindicación 1044)— y guarda, por mes y fuente:
- ventas: registros que hablan de vender/ceder/subastar ahorros de energía o CAE;
- obras: adjudicaciones de 2026 de alumbrado, climatización, envolvente e iluminación interior.

Uso:
  python -m tools.fase0_cae escanear --fuente 643 --mes 202601 --salida out/
  python -m tools.fase0_cae resumir out/ --salida informe/
No es parte del servicio diario: es un estudio puntual (no publica nada en la web).
"""
from __future__ import annotations

import argparse
import glob
import io
import json
import os
import re
import sys
import time
import unicodedata
import urllib.request
import zipfile
from collections import Counter

from defusedxml.ElementTree import iterparse

from src.parser import _child, _children, _local, _text, parse_entry

FUENTES = {
    "643": "https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_643/licitacionesPerfilesContratanteCompleto3_{mes}.zip",
    "1044": "https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_1044/PlataformasAgregadasSinMenores_{mes}.zip",
}


def norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", t)


# --- Ventas de ahorros (CAE) -------------------------------------------------------------------------
_AHORRO = r"ahorros? (?:de energia|energetic|de consumo de energia)"
RE_VENTA = re.compile(
    r"certificados? de ahorro energetico|\bc\.?a\.?e\.?s?\b"
    rf"|{_AHORRO} final"
    rf"|(?:enajenaci|cesi|venta|vender|subasta|transmisi|transferencia|comercializaci|monetizaci|derechos?)\w*"
    rf"[^.;]{{0,80}}?{_AHORRO}"
    rf"|{_AHORRO}[^.;]{{0,60}}?(?:enajenaci|cesi|venta|subasta|transmisi|comercializaci)"
)
# «CAE» con otros significados
RE_CAE_OTRO = re.compile(r"coordinacion de actividades empresariales|\bcae\b[^.;]{0,40}(?:prevencion|riesgos laborales)"
                         r"|centro de atencion|campus|colegio|c\.a\.e\. de|consejo")
RE_CAE_ENERGIA = re.compile(r"ahorro|energ|mwh|kwh|eficiencia")


def es_venta(texto: str) -> tuple[bool, str]:
    t = norm(texto)
    m = RE_VENTA.search(t)
    if not m:
        return False, ""
    frag = m.group(0)
    if re.fullmatch(r"c\.?a\.?e\.?s?", frag.strip()):
        # «CAE» suelto: solo vale con contexto energético y sin los otros significados
        if RE_CAE_OTRO.search(t) or not RE_CAE_ENERGIA.search(t):
            return False, ""
    return True, frag


# --- Obras con ahorro ---------------------------------------------------------------------------------
CATEGORIAS = {
    "alumbrado": (("34928", "34993", "453161", "502321"), r"alumbrado (?:public|exterior|viario)|alumbrado\b"),
    "climatizacion": (("45331", "39717", "42512", "09323"),
                      r"climatiz|calefacci|aerotermi|bomba de calor|caldera|geotermi|aire acondicionado"),
    "envolvente": (("45321",), r"aislamiento termico|envolvente|rehabilitacion energetica|\bsate\b|fachada[^.;]{0,40}energ"),
    "iluminacion_interior": (("31520", "31527", "31500"), r"iluminacion interior|luminarias? led|iluminacion led|\bled\b"),
}
RE_EFICIENCIA = re.compile(r"\bled\b|eficien|ahorro|energ|renovaci|sustituci|mejora|rehabilitaci|moderniz")
RE_NO_OBRA = re.compile(r"navide|navidad|fiestas|extraordinari|ornamental|mantenimiento ordinario|suministro electric"
                        r"|energia electrica|combustible|gasoleo")


def categoria_obra(rec: dict, texto: str) -> str | None:
    t = norm(texto)
    if RE_NO_OBRA.search(t):
        return None
    cpvs = [c or "" for c in rec.get("cpv") or []]
    for nombre, (prefijos, patron) in CATEGORIAS.items():
        por_cpv = any(c.startswith(p) for c in cpvs for p in prefijos)
        por_texto = re.search(patron, t) is not None
        if (por_cpv or por_texto) and RE_EFICIENCIA.search(t):
            return nombre
    return None


def texto_entrada(entry) -> str:
    """Título, resumen y nombres de lotes: lo que la Plataforma da como texto libre."""
    partes = [_text(_child(entry, "title")) or "", _text(_child(entry, "summary")) or ""]
    cfs = _child(entry, "ContractFolderStatus")
    if cfs is not None:
        for lot in _children(cfs, "ProcurementProjectLot"):
            partes.append(_text(_child(_child(lot, "ProcurementProject"), "Name")) or "")
    return " | ".join(p for p in partes if p)


def descargar(url: str, destino: str, intentos: int = 5) -> bool:
    for i in range(intentos):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "arcaslab-estudio-cae/1.0"})
            with urllib.request.urlopen(req, timeout=600) as r, open(destino, "wb") as f:
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    f.write(b)
            return True
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return False
            time.sleep(30 * (i + 1))
        except Exception:  # noqa: BLE001
            time.sleep(30 * (i + 1))
    return False


def escanear(fuente: str, mes: str, salida: str) -> None:
    os.makedirs(salida, exist_ok=True)
    url = FUENTES[fuente].format(mes=mes)
    zpath = os.path.join(salida, f"{fuente}_{mes}.zip")
    t0 = time.time()
    ok = descargar(url, zpath)
    resultado = {"fuente": fuente, "mes": mes, "url": url, "descargado": ok, "entradas": 0,
                 "ventas": [], "obras": [], "tipos": Counter(), "segundos_descarga": round(time.time() - t0)}
    if ok:
        with zipfile.ZipFile(zpath) as z:
            for nombre in z.namelist():
                if not nombre.endswith(".atom"):
                    continue
                with z.open(nombre) as f:
                    datos = f.read()
                for ev, el in iterparse(io.BytesIO(datos), events=("end",)):
                    if _local(el.tag) != "entry":
                        continue
                    resultado["entradas"] += 1
                    rec = parse_entry(el)
                    texto = texto_entrada(el)
                    el.clear()
                    if not rec:
                        continue
                    resultado["tipos"][rec.get("tipoContrato") or "?"] += 1
                    base = {k: rec.get(k) for k in ("id", "expediente", "titulo", "estado", "organoContratacion",
                                                    "organoNif", "tipoContrato", "cpv", "presupuestoSinIva",
                                                    "valorEstimado", "importeAdjudicacion", "adjudicatario",
                                                    "comunidadAutonoma", "municipio", "codigoNuts", "fechaLimite",
                                                    "actualizado", "urlDetalle", "finContrato", "duracion")}
                    venta, frag = es_venta(texto)
                    if venta:
                        resultado["ventas"].append({**base, "texto": texto[:600], "coincidencia": frag})
                        continue
                    if rec.get("estado") in ("ADJ", "RES") and (rec.get("actualizado") or "").startswith("2026"):
                        cat = categoria_obra(rec, texto)
                        if cat:
                            resultado["obras"].append({**base, "categoria": cat})
        os.remove(zpath)
    resultado["tipos"] = dict(resultado["tipos"])
    resultado["segundos_total"] = round(time.time() - t0)
    with open(os.path.join(salida, f"{fuente}_{mes}.json"), "w", encoding="utf-8") as f:
        json.dump(resultado, f, ensure_ascii=False)
    print(f"{fuente} {mes}: descargado={ok} entradas={resultado['entradas']} ventas={len(resultado['ventas'])} "
          f"obras={len(resultado['obras'])} ({resultado['segundos_total']} s)")


CASOS = {
    "San Esteban del Valle (394/2026)": r"san esteban del valle|394/2026",
    "Zaragoza Vivienda (VIV 07-2026)": r"zaragoza vivienda|viv ?07-2026",
    "EMSV Getafe (68/2026)": r"getafe",
    "Parque Tecnológico de Euskadi (PTA2026006)": r"pta2026006|parque tecnologico",
    "Benitatxell (Elecnor)": r"benitatxell|benitachell|poble nou",
}


def _clave(r: dict) -> str:
    return f"{(r.get('organoNif') or r.get('organoContratacion') or '').upper()}|{(r.get('expediente') or r.get('id') or '').upper()}"


def resumir(entrada: str, salida: str) -> None:
    os.makedirs(salida, exist_ok=True)
    partes = [json.load(open(p, encoding="utf-8")) for p in sorted(glob.glob(os.path.join(entrada, "**", "*.json"), recursive=True))]
    ventas: dict = {}
    obras: dict = {}
    for p in partes:
        for r in p["ventas"]:
            r["fuente"] = p["fuente"]
            k = _clave(r)
            if k not in ventas or (r.get("actualizado") or "") > (ventas[k].get("actualizado") or ""):
                ventas[k] = r
        for r in p["obras"]:
            r["fuente"] = p["fuente"]
            k = _clave(r)
            if k not in obras or (r.get("actualizado") or "") > (obras[k].get("actualizado") or ""):
                obras[k] = r
    ventas_l = sorted(ventas.values(), key=lambda r: r.get("actualizado") or "")
    organos_venta = {(r.get("organoNif") or "").upper() for r in ventas_l if r.get("organoNif")}
    organos_venta |= {norm(r.get("organoContratacion") or "") for r in ventas_l}
    sin_venta = [r for r in obras.values()
                 if (r.get("organoNif") or "").upper() not in organos_venta
                 and norm(r.get("organoContratacion") or "") not in organos_venta]

    def encontrado(patron: str) -> list:
        return [r for r in ventas_l if re.search(patron, norm(" ".join(str(r.get(k) or "") for k in
                                                                   ("titulo", "organoContratacion", "expediente", "texto"))))]

    casos = {n: [{k: r.get(k) for k in ("expediente", "titulo", "organoContratacion", "estado", "fuente", "urlDetalle")}
                 for r in encontrado(p)] for n, p in CASOS.items()}
    # búsqueda de los casos también entre todo lo leído (por si el detector no los marcó como venta)
    informe = {
        "archivos": [{k: p[k] for k in ("fuente", "mes", "descargado", "entradas", "segundos_total")} for p in partes],
        "ventas_total": len(ventas_l),
        "ventas_por_estado": Counter(r.get("estado") for r in ventas_l),
        "ventas_por_tipo": Counter(r.get("tipoContrato") for r in ventas_l),
        "ventas_por_fuente": Counter(r["fuente"] for r in ventas_l),
        "ventas_por_coincidencia": Counter(r.get("coincidencia") for r in ventas_l).most_common(30),
        "obras_total": len(obras),
        "obras_por_categoria": Counter(r["categoria"] for r in obras.values()),
        "obras_por_tipo": Counter(r.get("tipoContrato") for r in obras.values()),
        "obras_sin_venta_localizada": len(sin_venta),
        "casos": casos,
    }
    with open(os.path.join(salida, "informe.json"), "w", encoding="utf-8") as f:
        json.dump(informe, f, ensure_ascii=False, indent=1, default=dict)
    with open(os.path.join(salida, "ventas.json"), "w", encoding="utf-8") as f:
        json.dump(ventas_l, f, ensure_ascii=False, indent=1)
    with open(os.path.join(salida, "obras_muestra.json"), "w", encoding="utf-8") as f:
        json.dump(sorted(sin_venta, key=lambda r: r.get("actualizado") or "", reverse=True)[:300], f, ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in informe.items() if k != "archivos"}, ensure_ascii=False, indent=1, default=dict))
    print("\n=== VENTAS (todas) ===")
    for r in ventas_l:
        imp = r.get("importeAdjudicacion") or r.get("presupuestoSinIva") or r.get("valorEstimado")
        print(f"V|{r.get('estado')}|{r.get('tipoContrato')}|{(r.get('actualizado') or '')[:10]}|{r.get('comunidadAutonoma') or ''}"
              f"|{(r.get('organoContratacion') or '')[:60]}|{r.get('expediente')}|{imp}|{r.get('adjudicatario') or ''}"
              f"|{(r.get('titulo') or '')[:160]}|<{r.get('coincidencia')}>")
    sin_tipo = Counter((r["categoria"], r.get("tipoContrato")) for r in sin_venta)
    print("\n=== OBRAS SIN VENTA LOCALIZADA por categoría y tipo ===")
    for (c, t), n in sorted(sin_tipo.items(), key=lambda x: -x[1]):
        print(f"C|{c}|{t}|{n}")
    # Criterio estricto: solo actuaciones (no estudios, dirección de obra, mantenimiento ni pantallas LED)
    fuera = re.compile(r"redacci|direccion facultativa|coordinacion de seguridad|asistencia tecnica|proyecto basico"
                       r"|pantalla|monitor|audiovisual|mantenimiento|conservacion|senda|sender|camino|contenedor"
                       r"|accesibilidad|urbanizaci|alquiler|extraccion de gases")
    accion = re.compile(r"renovaci|sustituci|mejora|rehabilitaci|reforma|eficien|\bled\b|aerotermi|bomba de calor|aislamiento")
    estrictas = [r for r in sin_venta if r.get("tipoContrato") in ("Obras", "Suministros")
                 and not fuera.search(norm(r.get("titulo") or "")) and accion.search(norm(r.get("titulo") or ""))]
    print(f"\n=== OBRAS ESTRICTAS: {len(estrictas)} ===")
    print(dict(Counter(r["categoria"] for r in estrictas)))
    import random
    random.seed(7)
    for r in random.sample(estrictas, min(40, len(estrictas))):
        print(f"E|{r['categoria']}|{r.get('tipoContrato')}|{(r.get('organoContratacion') or '')[:45]}"
              f"|{r.get('importeAdjudicacion') or r.get('presupuestoSinIva')}|{(r.get('titulo') or '')[:140]}")
    random.seed(2026)
    print("\n=== MUESTRA ALEATORIA DE 60 OBRAS ===")
    for r in random.sample(sin_venta, min(60, len(sin_venta))):
        imp = r.get("importeAdjudicacion") or r.get("presupuestoSinIva")
        print(f"O|{r['categoria']}|{r.get('tipoContrato')}|{(r.get('actualizado') or '')[:10]}|{(r.get('organoContratacion') or '')[:50]}"
              f"|{imp}|{r.get('cpv')[:3] if r.get('cpv') else ''}|{(r.get('titulo') or '')[:150]}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="orden", required=True)
    e = sub.add_parser("escanear")
    e.add_argument("--fuente", required=True, choices=FUENTES)
    e.add_argument("--mes", required=True)
    e.add_argument("--salida", default="out")
    r = sub.add_parser("resumir")
    r.add_argument("entrada")
    r.add_argument("--salida", default="informe")
    a = ap.parse_args()
    if a.orden == "escanear":
        escanear(a.fuente, a.mes, a.salida)
    else:
        resumir(a.entrada, a.salida)


if __name__ == "__main__":
    sys.exit(main())
