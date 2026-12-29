import asyncio
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RAIZ, "tests", "fake_apify"))
sys.path.insert(0, RAIZ)
sys.path.insert(0, os.path.join(RAIZ, "tests"))

import muestra  # noqa: E402
from src import main as actor_main  # noqa: E402
from web import enviar_alertas, generar_datos  # noqa: E402

AHORA = datetime(2026, 10, 8, 9, 0, tzinfo=timezone.utc)
HOY = date(2026, 10, 8)


async def fetch_falso(url, **_):
    return muestra.PAGINAS[url]


class TestWeb(unittest.TestCase):
    def setUp(self):
        actor_main.ESPERA_ENTRE_PAGINAS = 0
        generar_datos.descargar = fetch_falso

    def leer(self):
        return asyncio.run(generar_datos.leer_feed(2, AHORA, log=lambda *_: None))

    def test_corte_de_la_plataforma(self):
        primera = next(iter(muestra.PAGINAS))

        async def solo_primera(url, **_):
            if url == primera:
                return muestra.PAGINAS[url]
            raise TimeoutError("timed out")

        async def nada(url, **_):
            raise TimeoutError("timed out")

        if len(muestra.PAGINAS) > 1:
            generar_datos.descargar = solo_primera
            self.assertTrue(self.leer())  # se publica lo leído antes del corte
        generar_datos.descargar = nada
        with self.assertRaises(TimeoutError):  # sin nada leído, falla y no publica
            self.leer()

    def test_ya_actualizada(self):
        from web import ya_actualizada as ya
        hoy = {"actualizado": "2026-10-08T05:10:00+00:00"}
        ayer = {"actualizado": "2026-10-07T05:10:00+00:00"}
        self.assertTrue(ya.actualizada_hoy(AHORA, lambda u: hoy))
        self.assertFalse(ya.actualizada_hoy(AHORA, lambda u: ayer))
        self.assertFalse(ya.actualizada_hoy(AHORA, lambda u: None))
        madrugada = datetime(2026, 10, 7, 23, 30, tzinfo=timezone.utc)  # 01:30 en Madrid
        self.assertTrue(ya.debe_saltarse(madrugada, "schedule", lambda u: ayer))
        self.assertFalse(ya.debe_saltarse(madrugada, "workflow_dispatch", lambda u: ayer))
        self.assertFalse(ya.debe_saltarse(AHORA, "schedule", lambda u: ayer))

    def test_inteligencia_y_excel(self):
        def adj(org, pres, imp, ofertas, ganador):
            return {"organoContratacion": org, "presupuestoSinIva": pres, "sectores": ["Alumbrado"],
                    "adjudicatarios": [{"nombre": ganador, "importe": imp, "ofertas": ofertas}]}
        lista = [adj("Ayto A", 100, 80, 4, "X"), adj("Ayto A", 200, 180, 6, "X"), adj("Ayto A", 100, 5, 1, "Y"),
                 adj("Ayto B", 100, 90, 2, "Z")]
        self.assertAlmostEqual(generar_datos.baja(lista[0]), 0.2)
        self.assertIsNone(generar_datos.baja(lista[2]))  # 95 % de rebaja: dato no fiable
        intel = generar_datos.inteligencia(lista, [{"organoContratacion": "Ayto A"}])
        a = intel["organos"]["Ayto A"]
        self.assertEqual((a["n"], a["nBajas"], a["ganadores"][0]), (3, 2, "X"))
        self.assertAlmostEqual(a["baja"], 0.15)
        self.assertNotIn("Ayto B", intel["organos"])  # sin licitaciones abiertas no se publica
        self.assertNotIn("ganadores", intel["sectores"]["Alumbrado"])
        self.assertIn("rebaja mediana 15 %", enviar_alertas.historico_html(a))
        x = enviar_alertas.ranking_xlsx([{"nombre": "A", "nif": "B1", "contratos": 2, "importe": 10.5,
                                          "comunidades": ["Madrid"], "sectores": ["Alumbrado"]}])
        self.assertTrue(x is None or x[:2] == b"PK")

    def test_paginas_seo(self):
        import tempfile
        from web import paginas
        self.assertEqual(paginas.slug("Alicante/Alacant"), "alicante-alacant")
        ab = {"id": "1", "titulo": "Luminarias LED", "organoContratacion": "Ayto", "codigoNuts": "ES300",
              "comunidadAutonoma": "Comunidad de Madrid", "sectores": ["Alumbrado"], "fechaLimite": "2026-10-20"}
        adj = {"id": "2", "titulo": "Placas", "organoContratacion": "Ayto", "codigoNuts": "ES300", "sectores": ["Alumbrado"],
               "presupuestoSinIva": 100, "adjudicatarios": [{"nombre": "Empresa, S.L.", "nif": "B12345678", "importe": 80}]}
        with tempfile.TemporaryDirectory() as t:
            os.makedirs(os.path.join(t, "privado", "energia"))
            with open(os.path.join(t, "privado", "energia", "historial.json"), "w") as f:
                json.dump({"abiertas": [ab], "adjudicaciones": [adj]}, f)
            os.makedirs(os.path.join(t, "dist"))
            urls = paginas.generar(os.path.join(t, "dist"), os.path.join(t, "privado"), HOY)
            self.assertTrue(any(u.endswith("provincia/madrid.html") for u in urls))
            self.assertTrue(any(u.endswith("empresa/empresa-s-l.html") for u in urls))
            texto = open(os.path.join(t, "dist", "provincia", "madrid.html"), encoding="utf-8").read()
            self.assertIn("Luminarias LED", texto)
            self.assertIn("<loc>", open(os.path.join(t, "dist", "sitemap.xml")).read())

    def test_seguir_guardadas_y_previstas(self):
        adj = [{"id": "u/1", "titulo": "Alumbrado", "organoContratacion": "Ayto", "presupuestoSinIva": 100,
                "adjudicatarios": [{"nombre": "Luces del Norte, S.L.", "nif": "B11111111", "importe": 80}]},
               {"id": "u/2", "titulo": "Placas", "adjudicatarios": [{"nombre": "Otra SA", "nif": "A2", "importe": 5}]}]
        self.assertEqual(len(enviar_alertas.de_seguidas(adj, ["b11111111"])), 1)
        self.assertEqual(len(enviar_alertas.de_seguidas(adj, ["luces del norte"])), 1)
        self.assertEqual(enviar_alertas.de_seguidas(adj, ["SA"]), [])  # demasiado corto para buscar por nombre
        self.assertEqual(enviar_alertas._cola_id({"id": "https://x/licitacionesPerfilContratante/21088070"}), "21088070")
        prev = generar_datos.previstas([{"id": "u/3", "titulo": "Fotovoltaica", "duracion": "12 MON",
                                         "adjudicatarios": [{"nombre": "X", "importe": 9, "fecha": "2026-03-01"}]},
                                        {"id": "u/4", "duracion": "5 ANN", "actualizado": "2026-01-01"}], HOY)
        self.assertEqual([p["id"] for p in prev], ["u/3"])  # la de 5 años vence fuera de la ventana
        self.assertEqual(prev[0]["relicitacion"], "2026-12-01")
        cuerpo = enviar_alertas.cuerpo_html("", [], "https://w", None, [], [{"titulo": "G", "fechaLimite": "2026-10-11"}],
                                            [{**adj[0], "ganador": adj[0]["adjudicatarios"][0]}], prev)
        for texto in ("Tus guardadas", "Empresas que sigues", "Se volverán a licitar", "Luces del Norte"):
            self.assertIn(texto, cuerpo)

    def test_combinar_y_ranking(self):
        nuevos = self.leer()
        nuevos = generar_datos.reclasificar(nuevos)
        self.assertTrue(nuevos)
        abiertas, adj, nuevas_hoy = generar_datos.combinar({}, nuevos, HOY)
        self.assertTrue(all(r["estado"] in ("PUB", "PRE") for r in abiertas))
        self.assertEqual(len(nuevas_hoy), len(abiertas))
        # Segunda pasada con los mismos datos: nada es nuevo.
        previos = {"abiertas": abiertas, "adjudicaciones": adj}
        ab2, adj2, nuevas2 = generar_datos.combinar(previos, nuevos, HOY)
        self.assertEqual(nuevas2, [])
        self.assertEqual(len(ab2), len(abiertas))
        rank = generar_datos.ranking(adj)
        if adj:
            self.assertGreaterEqual(rank[0]["contratos"], 1)

    def test_reclasifica_lo_guardado(self):
        previos = {"abiertas": [
            {"id": "a", "titulo": "Suministro de tira led", "cpv": ["31680000"], "estado": "PUB", "fechaLimite": "2026-12-01"},
            {"id": "b", "titulo": "Renovación del alumbrado público", "cpv": ["45316110"], "estado": "PUB", "fechaLimite": "2026-12-01"},
        ]}
        ab, _, _ = generar_datos.combinar(previos, [], HOY)
        self.assertEqual([r["id"] for r in ab], ["b"])

    def test_vencidas_salen(self):
        previos = {"abiertas": [{"id": "x", "titulo": "Alumbrado viejo", "cpv": ["45316110"], "estado": "PUB", "fechaLimite": "2026-01-01"}]}
        ab, _, _ = generar_datos.combinar(previos, [], HOY)
        self.assertEqual(ab, [])

    def test_adjudicada_sale_de_abiertas(self):
        previos = {"abiertas": [{"id": "x", "titulo": "Alumbrado A", "cpv": ["45316110"], "estado": "PUB", "fechaLimite": "2026-12-01"}]}
        rec = {"id": "x", "titulo": "Alumbrado A", "cpv": ["45316110"], "estado": "ADJ", "actualizado": "2026-10-07T10:00:00+02:00",
               "adjudicatarios": [{"nombre": "Solar SL", "nif": "B12345678", "importeSinIva": 1000}]}
        ab, adj, _ = generar_datos.combinar(previos, [rec], HOY)
        self.assertEqual(ab, [])
        self.assertEqual(adj[0]["adjudicatarios"][0]["nombre"], "Solar SL")
        self.assertEqual(generar_datos.ranking(adj)[0]["nif"], "B12345678")

    def test_main_escribe_ficheros(self):
        with tempfile.TemporaryDirectory() as d:
            sal, priv = os.path.join(d, "build"), os.path.join(d, "priv")
            argv = sys.argv
            sys.argv = ["x", "--salida", sal, "--privado", priv, "--sin-previos"]
            real_now = generar_datos.datetime
            try:
                class Fijo(real_now):
                    @classmethod
                    def now(cls, tz=None):
                        return AHORA
                generar_datos.datetime = Fijo
                generar_datos.main()
            finally:
                sys.argv = argv
                generar_datos.datetime = real_now
            for vertical in ("energia", "comunicacion"):
                web = json.load(open(os.path.join(sal, vertical, "data", "web.json"), encoding="utf-8"))
                self.assertIn("abiertas", web)
                self.assertLessEqual(len(web["ranking"]), 10)
                self.assertTrue(os.path.exists(os.path.join(priv, vertical, "ranking_completo.json")))
                self.assertTrue(os.path.exists(os.path.join(priv, vertical, "cierran_pronto.json")))
                self.assertFalse(os.path.exists(os.path.join(sal, vertical, "data", "ranking_completo.json")))
            energia = json.load(open(os.path.join(sal, "energia", "data", "web.json"), encoding="utf-8"))
            self.assertTrue(energia["abiertas"])

    def test_cada_vertical_solo_sus_sectores(self):
        nuevos = [
            {"id": "e", "titulo": "Instalación fotovoltaica en el colegio", "cpv": ["09331200"], "estado": "PUB",
             "fechaLimite": "2026-12-01"},
            {"id": "c", "titulo": "Organización de eventos del Ayuntamiento", "cpv": ["79952000"], "estado": "PUB",
             "fechaLimite": "2026-12-01"},
        ]
        from src.catalogo import GRUPOS
        from src.filtros import Config as Cfg
        ab_e, _, _ = generar_datos.combinar({}, nuevos, HOY, Cfg())
        ab_c, _, _ = generar_datos.combinar({}, nuevos, HOY, Cfg(sectores=GRUPOS["comunicacion_eventos"]))
        self.assertEqual([r["id"] for r in ab_e], ["e"])
        self.assertEqual([r["id"] for r in ab_c], ["c"])
        self.assertEqual(ab_c[0]["sectores"], ["Eventos, ferias y congresos"])

    def test_filtrar_alertas(self):
        lic = [
            {"titulo": "Instalación fotovoltaica en colegio", "sectores": ["Fotovoltaica y autoconsumo"],
             "comunidadAutonoma": "Comunidad de Madrid", "presupuestoSinIva": 50000},
            {"titulo": "Alumbrado LED", "sectores": ["Alumbrado público e iluminación"],
             "comunidadAutonoma": "Andalucía", "presupuestoSinIva": 10000},
        ]
        s = {"sectores": ["Fotovoltaica y autoconsumo"], "comunidades": ["Comunidad de Madrid"],
             "presupuestoMinimo": 20000, "palabras": ["colegio"]}
        self.assertEqual(len(enviar_alertas.filtrar(lic, s)), 1)
        self.assertEqual(len(enviar_alertas.filtrar(lic, {})), 2)
        self.assertEqual(enviar_alertas.filtrar(lic, {"presupuestoMinimo": 60000}), [])
        csv = enviar_alertas.ranking_csv([{"nombre": "A", "nif": "B1", "contratos": 2, "importe": 10.5,
                                           "comunidades": ["Madrid"], "sectores": ["Alumbrado"]}])
        self.assertIn("10,5".encode(), csv)

    def test_suscriptores_de_stripe(self):
        from web.verticales import url_vertical
        creada = int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp())
        alerta = json.dumps({"sectores": ["Fotovoltaica y autoconsumo"], "comunidades": [], "minimo": 20000, "palabras": []})
        subs = [
            {"id": "sub_a", "status": "trialing", "created": creada, "metadata": {
                "proyecto": "licitaciones", "vertical": "comunicacion", "plan": "empresa", "token": "tk",
                "email": "a@b.es", "alerta1": alerta, "alerta2": alerta}},
            {"id": "sub_b", "status": "canceled", "created": creada, "metadata": {
                "proyecto": "licitaciones", "token": "tk", "email": "baja@b.es", "alerta1": alerta}},
            {"id": "sub_c", "status": "active", "created": creada, "metadata": {
                "proyecto": "licitaciones", "token": "tk2", "email": "nuevo@b.es"}},
            {"id": "sub_d", "status": "active", "created": creada, "metadata": {"proyecto": "radar"}},
        ]
        sus, rec = enviar_alertas.suscriptores_de_stripe(subs, url_vertical, hoy=date(2026, 12, 2))
        self.assertEqual([s["email"] for s in sus], ["a@b.es", "a@b.es"])  # una entrada por alerta, sin la cancelada
        self.assertEqual(sus[0]["presupuestoMinimo"], 20000)
        self.assertEqual(sus[0]["plan"], "empresa")
        self.assertIn("/comunicacion/gracias.html?s=sub_a&t=tk", sus[0]["gestion"])
        self.assertEqual([r["email"] for r in rec], ["nuevo@b.es"])  # sin alerta: recordatorio el día 1
        _, rec = enviar_alertas.suscriptores_de_stripe(subs, url_vertical, hoy=date(2026, 12, 6))
        self.assertEqual(rec, [])  # y no más allá del día 3
        cuerpo = enviar_alertas.cuerpo_html("", [], "https://x", sus[0]["gestion"])
        self.assertIn("Cambiar mi alerta", cuerpo)
        self.assertIn("Hola:", cuerpo)

    def test_aviso_de_plazo(self):
        from src.filtros import Config as Cfg
        hoy = date(2026, 12, 23)
        previos = {"abiertas": [
            {"id": "p3", "titulo": "Instalación fotovoltaica en colegio", "cpv": ["09331200"], "estado": "PUB",
             "fechaLimite": "2026-12-26"},
            {"id": "p5", "titulo": "Instalación fotovoltaica en polideportivo", "cpv": ["09331200"], "estado": "PUB",
             "fechaLimite": "2026-12-28"}]}
        with tempfile.TemporaryDirectory() as d:
            generar_datos.guardar_vertical(os.path.join(d, "s"), os.path.join(d, "p"), AHORA, previos, [], hoy, Cfg())
            cierran = json.load(open(os.path.join(d, "p", "cierran_pronto.json"), encoding="utf-8"))
        self.assertEqual([r["id"] for r in cierran], ["p3"])  # solo las que cierran justo en 3 días
        cuerpo = enviar_alertas.cuerpo_html("", [], "https://x", None, cierran)
        self.assertIn("Cierra en 3 días", cuerpo)
        self.assertNotIn("Hoy hay", cuerpo)
        self.assertEqual(enviar_alertas.asunto("de energía", 0, 2), "Cierran en 3 días: 2 licitaciones de energía de tu alerta")
        self.assertEqual(enviar_alertas.asunto("de energía", 1, 1), "1 licitación de energía nueva para ti y 1 que cierra en 3 días")


if __name__ == "__main__":
    unittest.main()


class TestFotos(unittest.TestCase):
    def test_extraer_creditos(self):
        from web import fotos
        datos = {"query": {"pages": {"1": {"imageinfo": [{
            "thumburl": "https://upload.wikimedia.org/x/1600px-a.jpg", "descriptionurl": "https://commons.wikimedia.org/wiki/File:A.jpg",
            "extmetadata": {"Artist": {"value": '<a href="u">Ana &amp; Luis</a>'}, "LicenseShortName": {"value": "CC BY-SA 4.0"}}}]}}}}
        m = fotos.extraer(datos)
        self.assertEqual(m["autor"], "Ana & Luis")
        self.assertEqual(m["licencia"], "CC BY-SA 4.0")
        self.assertIsNone(fotos.extraer({"query": {"pages": {"-1": {"missing": ""}}}}))


def _topo(objeto, geometrias):
    """TopoJSON mínimo sin cuantizar: un arco cerrado por geometría."""
    arcos, geoms = [], []
    for gid, anillo in geometrias:
        arcos.append(anillo + [anillo[0]])
        geoms.append({"type": "Polygon", "id": gid, "arcs": [[len(arcos) - 1]]})
    return {"type": "Topology", "arcs": arcos, "objects": {objeto: {"type": "GeometryCollection", "geometries": geoms}}}


class TestMapa(unittest.TestCase):
    def test_construir(self):
        from web import mapa
        madrid = [(-4.2, 40.0), (-3.0, 40.0), (-3.0, 41.0), (-4.2, 41.0)]
        andalucia = [(-7.0, 36.0), (-2.0, 36.0), (-2.0, 38.5), (-7.0, 38.5)]
        canarias = [(-18.0, 27.6), (-13.4, 27.6), (-13.4, 29.4), (-18.0, 29.4)]
        ccaa = _topo("autonomous_regions", [("13", madrid), ("01", andalucia), ("05", canarias)])
        prov = _topo("provinces", [("28", madrid), ("41", andalucia), ("35", canarias)])
        m = mapa.construir(ccaa, prov)
        nombres = {c["nombre"] for c in m["comunidades"]}
        self.assertEqual(nombres, {"Comunidad de Madrid", "Andalucía", "Canarias"})
        self.assertEqual(m["ancho"], 1000)
        self.assertTrue(m["comunidades"][0]["d"].startswith("M"))
        p = {x["nombre"]: x for x in m["provincias"]}
        self.assertEqual(p["Sevilla"]["comunidad"], "Andalucía")
        self.assertIsNotNone(m["recuadroCanarias"])
        # El centro de Madrid cae dentro de su caja en el dibujo
        madrid_svg = next(c for c in m["comunidades"] if c["nombre"] == "Comunidad de Madrid")
        xs = [float(v.split(",")[0]) for v in madrid_svg["d"][1:-1].split("L")]
        self.assertTrue(min(xs) <= madrid_svg["c"][0] <= max(xs))

    def test_cuantizado(self):
        from web import mapa
        topo = {"transform": {"scale": [0.5, 0.5], "translate": [10, 20]}, "arcs": [[[0, 0], [2, 0], [0, 2]]]}
        self.assertEqual(mapa.decodificar_arcos(topo)[0], [(10, 20), (11, 20), (11, 21)])


class TestConstruir(unittest.TestCase):
    def test_webs_por_vertical(self):
        from web import construir
        from web.verticales import VERTICALES
        with tempfile.TemporaryDirectory() as d:
            build, dist = os.path.join(d, "build"), os.path.join(d, "dist")
            for clave in VERTICALES:
                os.makedirs(os.path.join(build, clave, "data"))
                open(os.path.join(build, clave, "data", "web.json"), "w").write("{}")
            open(os.path.join(build, "mapa.json"), "w").write("{}")
            cwd = os.getcwd()
            os.chdir(RAIZ)
            try:
                construir.construir(build, dist)
            finally:
                os.chdir(cwd)
            raiz = open(os.path.join(dist, "index.html"), encoding="utf-8").read()
            com = open(os.path.join(dist, "comunicacion", "index.html"), encoding="utf-8").read()
            self.assertIn("Licitaciones de energía abiertas hoy", raiz)
            self.assertIn("Licitaciones de comunicación y eventos abiertas hoy", com)
            self.assertIn('data-sector="Eventos, ferias y congresos"', com)
            self.assertNotIn("Fotovoltaica", com.split('class="sectores"')[1].split("</section>")[0])
            cfg = open(os.path.join(dist, "comunicacion", "config.js"), encoding="utf-8").read()
            self.assertIn('tema: "de comunicación y eventos"', cfg)
            self.assertTrue(os.path.exists(os.path.join(dist, "comunicacion", "data", "mapa.json")))
            self.assertFalse(os.path.exists(os.path.join(dist, "comunicacion", "comunicacion")))

