"""Páginas estáticas para buscadores: una por provincia, por sector y por empresa adjudicataria, más un
directorio, sitemap.xml y robots.txt.

Se generan cada día con los mismos datos que la web (web/build/<vertical>/data/datos.json) y se escriben
dentro de web/dist, después de web.construir. Son HTML sin JavaScript: se indexan bien y cargan al instante.
Cada una enlaza al buscador ya filtrado y a los planes de alerta.
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
import unicodedata
from datetime import date, datetime

from web.generar_datos import baja, ranking
from web.verticales import URL_BASE, VERTICALES

MAX_EMPRESAS = 100        # fichas de empresa por web (las que más contratos ganan)
MAX_FILAS = 60            # licitaciones listadas por página de provincia o sector
_PROV = None


def provincias_nuts() -> dict:
    """Lee el mapa NUTS-3 -> provincia de web/site/provincias.js (una sola fuente para web y páginas)."""
    global _PROV
    if _PROV is None:
        js = open(os.path.join(os.path.dirname(__file__), "site", "provincias.js"), encoding="utf-8").read()
        bloque = js.split("window.PROVINCIAS", 1)[1].split("};", 1)[0]
        _PROV = dict(re.findall(r'(ES\w{3}):\s*"([^"]+)"', bloque))
    return _PROV


def provincia(r: dict) -> str:
    return provincias_nuts().get((r.get("codigoNuts") or "")[:5], "")


def slug(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:80] or "sin-nombre"


def euros(v) -> str:
    return f"{v:,.0f} €".replace(",", ".") if v else "—"


def fecha_larga(iso: str | None) -> str:
    if not iso:
        return "sin fecha"
    meses = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
    d = date.fromisoformat(iso[:10])
    return f"{d.day} de {meses[d.month - 1]}"


e = html.escape


def plantilla(v: dict, titulo: str, descripcion: str, canonica: str, cuerpo: str, profundidad: int) -> str:
    raiz = "../" * profundidad
    tema_css = f'<link rel="stylesheet" href="{raiz}tema-comunicacion.css">' if v["ruta"] == "comunicacion" else ""
    nombre = v["config"].get("nombre") or "Licitaciones Energía"
    return f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(titulo)}</title>
<meta name="description" content="{e(descripcion)}">
<link rel="canonical" href="{e(canonica)}">
<meta property="og:title" content="{e(titulo)}">
<meta property="og:description" content="{e(descripcion)}">
<meta property="og:type" content="website">
<link rel="icon" href="{raiz}img/icono-192.png">
<link rel="stylesheet" href="{raiz}fuentes.css">
<link rel="stylesheet" href="{raiz}estilos.css">{tema_css}
<script defer src="https://static.cloudflareinsights.com/beacon.min.js" data-cf-beacon='{{"token": "53bf2b165aab45559cebba9239cb7f59"}}'></script>
</head>
<body class="pagina-seo">
<header class="barra">
  <a class="marca" href="{raiz}"><img src="{raiz}img/icono-192.png" alt="" width="28" height="28"><span>{e(nombre)}</span></a>
  <nav aria-label="Secciones"><a href="{raiz}#lista">Buscador</a><a href="{raiz}directorio.html">Directorio</a><a href="{raiz}#precios">Precios</a></nav>
  <a class="boton boton-primario" href="{raiz}#precios">Crear alerta</a>
</header>
<main class="seo">
{cuerpo}
<aside class="aviso-alerta">
  <p><strong>Recibe las nuevas cada mañana.</strong> Con el plan Pro te llegan por email solo las de tu sector y tu zona, con la rebaja habitual de cada órgano y quién suele ganar. 14 días gratis.</p>
  <a class="boton boton-primario" href="{raiz}#precios">Ver planes</a>
</aside>
</main>
<footer class="pie">
  <p>Datos: Plataforma de Contratación del Sector Público, reutilizados conforme a la Ley 37/2007. Este servicio no es oficial ni está vinculado a la Administración.</p>
  <nav aria-label="Legal"><a href="{raiz}legal.html#aviso">Aviso legal</a><a href="{raiz}legal.html#privacidad">Privacidad</a><a href="{raiz}directorio.html">Directorio</a></nav>
</footer>
</body>
</html>
"""


def tabla_licitaciones(lista: list[dict]) -> str:
    filas = []
    for r in lista[:MAX_FILAS]:
        importe = r.get("presupuestoSinIva") or r.get("valorEstimado")
        lugar = ", ".join(x for x in (r.get("municipio"), provincia(r)) if x)
        filas.append(
            f'<tr><td><a href="{e(r.get("urlDetalle") or "#")}" target="_blank" rel="noopener">{e(r.get("titulo") or "")}</a>'
            f'<small>{e(r.get("organoContratacion") or "")}{" · " + e(lugar) if lugar else ""}</small></td>'
            f'<td class="num">{euros(importe)}</td><td>{e(fecha_larga(r.get("fechaLimite")))}</td></tr>'
        )
    resto = len(lista) - MAX_FILAS
    mas = f'<p class="nota">Y {resto} más en el buscador.</p>' if resto > 0 else ""
    return ('<div class="tabla-envoltorio"><table><thead><tr><th scope="col">Licitación</th>'
            '<th scope="col" class="num">Presupuesto sin IVA</th><th scope="col">Plazo</th></tr></thead>'
            f'<tbody>{"".join(filas)}</tbody></table></div>{mas}')


def resumen_adjudicaciones(adjs: list[dict]) -> str:
    bajas = sorted(b for b in (baja(a) for a in adjs) if b is not None)
    if len(bajas) < 3:
        return ""
    mediana = bajas[len(bajas) // 2]
    return (f'<p>En las {len(adjs)} adjudicaciones de los últimos meses, la rebaja mediana sobre el presupuesto '
            f'fue del <b>{mediana * 100:.0f} %</b> ({len(bajas)} con importe comparable).</p>')


def generar(dist: str = "web/dist", build: str = "web/build", hoy: date | None = None) -> list[str]:
    hoy = hoy or date.today()
    urls: list[str] = []
    for clave, v in VERTICALES.items():
        ruta_datos = os.path.join(build, clave, "data", "datos.json")
        if not os.path.exists(ruta_datos):
            continue
        datos = json.load(open(ruta_datos, encoding="utf-8"))
        abiertas, adjs = datos.get("abiertas", []), datos.get("adjudicaciones", [])
        tema = v["config"].get("tema", "de energía")
        base_dir = os.path.join(dist, v["ruta"]) if v["ruta"] else dist
        base_url = f"{URL_BASE}/{v['ruta']}/" if v["ruta"] else f"{URL_BASE}/"
        urls.append(base_url)
        directorio = {"provincia": [], "sector": [], "empresa": []}

        usados: set[str] = set()

        def escribir(tipo: str, nombre: str, titulo: str, desc: str, cuerpo: str) -> None:
            s, n = slug(nombre), 2
            while f"{tipo}/{s}" in usados:  # dos empresas con el mismo nombre
                s, n = f"{slug(nombre)}-{n}", n + 1
            usados.add(f"{tipo}/{s}")
            os.makedirs(os.path.join(base_dir, tipo), exist_ok=True)
            url = f"{base_url}{tipo}/{s}.html"
            with open(os.path.join(base_dir, tipo, f"{s}.html"), "w", encoding="utf-8") as f:
                f.write(plantilla(v, titulo, desc, url, cuerpo, 1))
            urls.append(url)
            directorio[tipo].append((nombre, f"{tipo}/{s}.html"))

        # Provincias
        por_prov: dict[str, list[dict]] = {}
        for r in abiertas:
            if provincia(r):
                por_prov.setdefault(provincia(r), []).append(r)
        adj_prov: dict[str, list[dict]] = {}
        for a in adjs:
            if provincia(a):
                adj_prov.setdefault(provincia(a), []).append(a)
        for prov, lista in sorted(por_prov.items()):
            lista.sort(key=lambda r: r.get("fechaLimite") or "9999")
            ca = lista[0].get("comunidadAutonoma") or ""
            q = f"?comunidad={ca}&provincia={prov}".replace(" ", "+")
            titulo = f"Licitaciones {tema} en {prov}: {len(lista)} abiertas hoy"
            desc = (f"{len(lista)} licitaciones públicas {tema} abiertas en la provincia de {prov}, con presupuesto, "
                    f"plazo y enlace oficial. Actualizado el {fecha_larga(hoy.isoformat())}.")
            cuerpo = (f'<h1>Licitaciones {e(tema)} en {e(prov)}</h1>'
                      f'<p class="entradilla-seo">Hoy hay <b>{len(lista)}</b> abiertas. Actualizado el {fecha_larga(hoy.isoformat())} '
                      f'con datos oficiales. <a href="../{e(q)}#lista">Ver y filtrar en el buscador</a>.</p>'
                      f'{resumen_adjudicaciones(adj_prov.get(prov, []))}{tabla_licitaciones(lista)}')
            escribir("provincia", prov, titulo, desc, cuerpo)

        # Sectores
        por_sector: dict[str, list[dict]] = {}
        for r in abiertas:
            for s in r.get("sectores") or []:
                por_sector.setdefault(s, []).append(r)
        for sector, lista in sorted(por_sector.items()):
            lista.sort(key=lambda r: r.get("fechaLimite") or "9999")
            adj_s = [a for a in adjs if sector in (a.get("sectores") or [])]
            q = f"?sector={sector}".replace(" ", "+")
            titulo = f"Licitaciones de {sector.lower()}: {len(lista)} abiertas en España"
            desc = (f"{len(lista)} licitaciones públicas de {sector.lower()} abiertas hoy en España: presupuesto, plazo, "
                    f"órgano y rebaja habitual. Datos oficiales actualizados cada mañana.")
            cuerpo = (f'<h1>Licitaciones de {e(sector.lower())}</h1>'
                      f'<p class="entradilla-seo">Hoy hay <b>{len(lista)}</b> abiertas en España. '
                      f'<a href="../{e(q)}#lista">Ver y filtrar en el buscador</a>.</p>'
                      f'{resumen_adjudicaciones(adj_s)}{tabla_licitaciones(lista)}')
            escribir("sector", sector, titulo, desc, cuerpo)

        # Empresas adjudicatarias
        rank = ranking(adjs)[:MAX_EMPRESAS]
        for pos, emp in enumerate(rank, 1):
            nombre = emp["nombre"] or ""
            clave_emp = (emp.get("nif") or nombre).upper()
            ganadas = [a for a in adjs for g in a.get("adjudicatarios") or []
                       if ((g.get("nif") or "").upper() == clave_emp or (g.get("nombre") or "").upper() == clave_emp)]
            ganadas.sort(key=lambda a: a.get("actualizado") or "", reverse=True)
            filas = "".join(
                f'<tr><td><a href="{e(a.get("urlDetalle") or "#")}" target="_blank" rel="noopener">{e(a.get("titulo") or "")}</a>'
                f'<small>{e(a.get("organoContratacion") or "")}{" · " + e(provincia(a)) if provincia(a) else ""}</small></td>'
                f'<td class="num">{euros(next((g.get("importe") for g in a.get("adjudicatarios") or [] if (g.get("nif") or "").upper() == clave_emp or (g.get("nombre") or "").upper() == clave_emp), None))}</td>'
                f'<td class="num">{euros(a.get("presupuestoSinIva"))}</td></tr>'
                for a in ganadas[:40]
            )
            nif = f" (NIF {e(emp['nif'])})" if emp.get("nif") else ""
            titulo = f"{nombre}: contratos públicos {tema} adjudicados"
            desc = (f"{nombre}{nif and ', ' + emp['nif']} ha ganado {emp['contratos']} contratos públicos {tema} en los últimos "
                    f"meses por {euros(emp['importe'])} sin IVA. Puesto {pos} del ranking de adjudicatarias.")
            cuerpo = (f'<h1>{e(nombre)}</h1>'
                      f'<p class="entradilla-seo">Empresa adjudicataria{nif}. Puesto <b>{pos}</b> de {len(ranking(adjs))} en contratos públicos '
                      f'{e(tema)} de los últimos meses: <b>{emp["contratos"]}</b> contratos por <b>{euros(emp["importe"])}</b> sin IVA, '
                      f'sobre todo en {e(", ".join(emp["comunidades"]) or "varias comunidades")}.</p>'
                      '<div class="tabla-envoltorio"><table><thead><tr><th scope="col">Contrato</th>'
                      '<th scope="col" class="num">Adjudicado</th><th scope="col" class="num">Presupuesto</th></tr></thead>'
                      f'<tbody>{filas}</tbody></table></div>'
                      '<p class="candado">¿Compites con ella? El plan Empresa te envía cada lunes en Excel el ranking completo de '
                      'adjudicatarias, con NIF, importes, comunidades y sectores.</p>')
            escribir("empresa", nombre, titulo, desc, cuerpo)

        # Directorio
        bloques = []
        for tipo, rotulo in (("sector", "Por sector"), ("provincia", "Por provincia"), ("empresa", "Empresas que más ganan")):
            items = "".join(f'<li><a href="{e(h)}">{e(n)}</a></li>' for n, h in directorio[tipo])
            if items:
                bloques.append(f'<h2>{rotulo}</h2><ul class="directorio">{items}</ul>')
        cuerpo = (f'<h1>Directorio de licitaciones {e(tema)}</h1>'
                  f'<p class="entradilla-seo">Licitaciones abiertas por sector y provincia, y fichas de las empresas que más '
                  f'contratos ganan. Actualizado el {fecha_larga(hoy.isoformat())}.</p>{"".join(bloques)}')
        os.makedirs(base_dir, exist_ok=True)
        with open(os.path.join(base_dir, "directorio.html"), "w", encoding="utf-8") as f:
            f.write(plantilla(v, f"Directorio de licitaciones {tema}", f"Licitaciones públicas {tema} por sector, provincia y empresa adjudicataria.",
                              f"{base_url}directorio.html", cuerpo, 0))
        urls.append(f"{base_url}directorio.html")
        print(f"{clave}: {sum(len(x) for x in directorio.values())} páginas")

    lastmod = hoy.isoformat()
    with open(os.path.join(dist, "sitemap.xml"), "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n')
        for u in urls:
            f.write(f"  <url><loc>{e(u)}</loc><lastmod>{lastmod}</lastmod></url>\n")
        f.write("</urlset>\n")
    with open(os.path.join(dist, "robots.txt"), "w", encoding="utf-8") as f:
        f.write(f"User-agent: *\nAllow: /\nSitemap: {URL_BASE}/sitemap.xml\n")
    return urls


if __name__ == "__main__":
    generar(*sys.argv[1:])
