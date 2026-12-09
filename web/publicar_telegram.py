"""Publica en el canal de Telegram las licitaciones nuevas del día de la web de energía.

Lee web/privado/energia/nuevas_hoy.json (lo genera web.generar_datos) y publica una por mensaje,
las de mayor importe primero, hasta MAXIMO al día; si hay más, un último mensaje remite a la web.

Variables (secretos de GitHub): TELEGRAM_TOKEN (token del bot) y TELEGRAM_CANAL (p. ej. @licitacionesenergia).
Con --prueba no publica nada: muestra los mensajes por pantalla.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request

MAXIMO = 10
URL_WEB = os.environ.get("URL_WEB", "https://ijfa1982.github.io/licitaciones-energia")


def _euros(v) -> str:
    if v in (None, ""):
        return "importe no publicado"
    return f"{v:,.0f} € sin IVA".replace(",", ".")


def _importe(r: dict) -> float:
    return r.get("presupuestoSinIva") or r.get("valorEstimado") or 0


def _fecha(v) -> str:
    v = str(v or "")
    return f"{v[8:10]}/{v[5:7]}/{v[0:4]}" if len(v) >= 10 and v[4] == "-" and v[7] == "-" else (v or "sin fecha publicada")


TEMAS = [  # (palabras del título, hashtags)
    (("fotovolt", "solar", "autoconsumo"), "#energiasolar #placasfotovoltaicas #fotovoltaica #autoconsumo"),
    (("alumbrado", "iluminaci", "luminaria", "led"), "#alumbradopublico #iluminacion #LED"),
    (("climatiz", "calefacci", "aerotermia", "bomba de calor", "hvac"), "#climatizacion #calefaccion #aerotermia"),
    (("recarga", "vehículo eléctrico", "vehiculo electrico", "puntos de carga"),
     "#movilidadelectrica #puntosderecarga #vehiculoelectrico"),
    (("eficiencia", "ahorro energ", "auditor"), "#eficienciaenergetica #ahorroenergetico"),
    (("eléctric", "electric", "baja tensión", "media tensión", "subestaci"), "#electricidad #instalacioneselectricas"),
    (("bateri", "almacenamiento"), "#almacenamientoenergetico #baterias"),
    (("biomasa", "geotermi", "eólic", "eolic", "renovable"), "#renovables"),
]

SECTORES_TAGS = {  # nombre del sector (catalogo.py) -> hashtags
    "Fotovoltaica y autoconsumo": "#fotovoltaica #energiasolar #placasfotovoltaicas #autoconsumo",
    "Eficiencia energética": "#eficienciaenergetica #ahorroenergetico",
    "Alumbrado público e iluminación": "#alumbradopublico #iluminacion #LED",
    "Climatización, calefacción y bombas de calor": "#climatizacion #calefaccion #bombadecalor",
    "Suministro de electricidad y gas": "#suministroelectrico #electricidad #gas",
    "Instalaciones eléctricas, media y baja tensión": "#instalacioneselectricas #electricidad #mediatension",
    "Movilidad eléctrica y puntos de recarga": "#movilidadelectrica #puntosderecarga #vehiculoelectrico",
    "Almacenamiento y otras renovables": "#renovables #almacenamientoenergetico",
    "Ingeniería y consultoría energética": "#ingenieria #consultoriaenergetica",
    "Compra de vehículos eléctricos": "#vehiculoelectrico #movilidadelectrica",
}

COMUNIDAD_TAG = {
    "Galicia": "Galicia", "Principado de Asturias": "Asturias", "Cantabria": "Cantabria",
    "País Vasco": "PaisVasco", "Comunidad Foral de Navarra": "Navarra", "La Rioja": "LaRioja",
    "Aragón": "Aragon", "Comunidad de Madrid": "ComunidadDeMadrid", "Castilla y León": "CastillaYLeon",
    "Castilla-La Mancha": "CastillaLaMancha", "Extremadura": "Extremadura", "Cataluña": "Cataluna",
    "Comunitat Valenciana": "ComunidadValenciana", "Illes Balears": "Baleares", "Andalucía": "Andalucia",
    "Región de Murcia": "RegionDeMurcia", "Ceuta": "Ceuta", "Melilla": "Melilla", "Canarias": "Canarias",
}

PROVINCIAS = {  # NUTS3 -> provincia (o isla)
    "ES111": "ACoruna", "ES112": "Lugo", "ES113": "Ourense", "ES114": "Pontevedra", "ES120": "Asturias",
    "ES130": "Cantabria", "ES211": "Alava", "ES212": "Gipuzkoa", "ES213": "Bizkaia", "ES220": "Navarra",
    "ES230": "LaRioja", "ES241": "Huesca", "ES242": "Teruel", "ES243": "Zaragoza", "ES300": "Madrid",
    "ES411": "Avila", "ES412": "Burgos", "ES413": "Leon", "ES414": "Palencia", "ES415": "Salamanca",
    "ES416": "Segovia", "ES417": "Soria", "ES418": "Valladolid", "ES419": "Zamora", "ES421": "Albacete",
    "ES422": "CiudadReal", "ES423": "Cuenca", "ES424": "Guadalajara", "ES425": "Toledo", "ES431": "Badajoz",
    "ES432": "Caceres", "ES511": "Barcelona", "ES512": "Girona", "ES513": "Lleida", "ES514": "Tarragona",
    "ES521": "Alicante", "ES522": "Castellon", "ES523": "Valencia", "ES531": "Ibiza", "ES532": "Mallorca",
    "ES533": "Menorca", "ES611": "Almeria", "ES612": "Cadiz", "ES613": "Cordoba", "ES614": "Granada",
    "ES615": "Huelva", "ES616": "Jaen", "ES617": "Malaga", "ES618": "Sevilla", "ES620": "Murcia",
    "ES703": "ElHierro", "ES704": "Fuerteventura", "ES705": "GranCanaria", "ES706": "LaGomera",
    "ES707": "LaPalma", "ES708": "Lanzarote", "ES709": "Tenerife",
}

TIPO_TAG = {"Obras": "#obras", "Servicios": "#servicios", "Suministros": "#suministros"}
MAX_TAGS = 16


def _tag(texto: str) -> str:
    """'San Sebastián de los Reyes' -> 'SanSebastianDeLosReyes' (sin tildes ni signos, válido en Telegram)."""
    t = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return "".join(p[:1].upper() + p[1:].lower() for p in re.split(r"[^A-Za-z0-9]+", t) if p)


def hashtags(r: dict) -> str:
    t = (r.get("titulo") or "").lower()
    tags = ["#licitaciones", "#licitacionespublicas", "#contratacionpublica"]
    for s in r.get("sectores") or []:
        tags += SECTORES_TAGS.get(s, "").split()
    for claves, h in TEMAS:
        if any(c in t for c in claves):
            tags += h.split()
    if len(tags) == 3:
        tags += ["#energia", "#electricidad"]
    tags += TIPO_TAG.get(r.get("tipoContrato") or "", "").split()
    comunidad = COMUNIDAD_TAG.get(r.get("comunidadAutonoma") or "")
    provincia = PROVINCIAS.get((r.get("codigoNuts") or "")[:5])
    municipio = _tag(r.get("municipio") or "")
    for g in (comunidad, provincia, municipio):
        if g and len(g) > 2:
            tags.append("#" + g)
    vistos, salida = set(), []
    for x in tags:
        if x.lower() not in vistos:
            vistos.add(x.lower())
            salida.append(x)
    geo = [x for x in salida if x[1:] in (comunidad, provincia, municipio)]
    resto = [x for x in salida if x not in geo]
    return " ".join(resto[:MAX_TAGS - len(geo)] + geo)  # la ubicación nunca se recorta


def mensaje(r: dict) -> str:
    e = html.escape
    lineas = [f"⚡ <b>{e(r.get('titulo') or 'Licitación')}</b>"]
    organo = " · ".join(x for x in (r.get("organoContratacion"), r.get("comunidadAutonoma")) if x)
    if organo:
        lineas.append(f"🏛 {e(organo)}")
    lineas.append(f"💶 {_euros(r.get('presupuestoSinIva') or r.get('valorEstimado'))}")
    lineas.append(f"⏳ Plazo hasta {e(_fecha(r.get('fechaLimite')))}")
    if r.get("urlDetalle"):
        lineas.append(f'🔗 <a href="{e(r["urlDetalle"])}">Ver la licitación</a>')
    lineas.append(f"\n{hashtags(r)}")
    return "\n".join(lineas)


def resumen(restantes: int) -> str:
    return (f"➕ Hoy hay {restantes} licitaciones nuevas más. Consúltalas y filtra por sector y comunidad en "
            f'<a href="{URL_WEB}">Licitaciones de Energía</a> · Arcas Lab\n\n#licitaciones #energia #electricidad')


def enviar(token: str, canal: str, texto: str) -> None:
    datos = urllib.parse.urlencode({"chat_id": canal, "text": texto, "parse_mode": "HTML",
                                    "disable_web_page_preview": "true"}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=datos)
    with urllib.request.urlopen(req, timeout=30) as r:
        if not json.load(r).get("ok"):
            raise RuntimeError("Telegram rechazó el mensaje")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--privado", default="web/privado")
    ap.add_argument("--vertical", default="energia")
    ap.add_argument("--prueba", action="store_true")
    args = ap.parse_args()

    ruta = os.path.join(args.privado, args.vertical, "nuevas_hoy.json")
    if not os.path.exists(ruta):
        print(f"No existe {ruta}: nada que publicar")
        return
    with open(ruta, encoding="utf-8") as f:
        nuevas = sorted(json.load(f), key=_importe, reverse=True)
    if not nuevas:
        print("Hoy no hay licitaciones nuevas")
        return

    textos = [mensaje(r) for r in nuevas[:MAXIMO]]
    if len(nuevas) > MAXIMO:
        textos.append(resumen(len(nuevas) - MAXIMO))

    if args.prueba:
        print("\n\n".join(textos))
        return
    token, canal = os.environ.get("TELEGRAM_TOKEN"), os.environ.get("TELEGRAM_CANAL")
    if not token or not canal:
        sys.exit("Faltan TELEGRAM_TOKEN o TELEGRAM_CANAL")
    errores = 0
    for t in textos:
        try:
            enviar(token, canal, t)
        except Exception as ex:  # un mensaje fallido no debe parar el resto
            errores += 1
            print(f"Error al publicar: {ex}")
        time.sleep(3)  # margen frente al límite de mensajes por minuto de Telegram
    print(f"Publicados {len(textos) - errores} de {len(textos)} mensajes en {canal}")


if __name__ == "__main__":
    main()
