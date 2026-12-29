(() => {
  const C = window.CONFIG || {};
  const ESCALA_DIAS = 60;
  const POR_PAGINA = 40;
  const $ = (id) => document.getElementById(id);
  const euros = new Intl.NumberFormat("es-ES", { style: "currency", currency: "EUR", maximumFractionDigits: 0 });
  const fecha = new Intl.DateTimeFormat("es-ES", { day: "numeric", month: "long" });
  const fechaHora = new Intl.DateTimeFormat("es-ES", { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" });
  let datos = { abiertas: [] };
  let visibles = POR_PAGINA;

  const quitarTildes = (t) => (t || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  const diasHasta = (iso) => {
    if (!iso) return null;
    const hoy = new Date(); hoy.setHours(0, 0, 0, 0);
    return Math.round((new Date(iso + "T00:00:00") - hoy) / 86400000);
  };
  // 0 € suele ser un contrato sin importe fijo (precios unitarios o ingresos para la Administración).
  const importeDe = (r) => r.presupuestoSinIva || r.valorEstimado || null;
  const PROV = window.PROVINCIAS || {};
  const provinciaDe = (r) => r.provincia || PROV[(r.codigoNuts || "").slice(0, 5)] || "";
  const capitalizar = (t) => t.toLocaleLowerCase("es").replace(/(^|[\s\-\/(])(\p{L})/gu, (m, a, b) => a + b.toLocaleUpperCase("es"))
    .replace(/\b(De|Del|La|Las|Los|El|Y|I|D')\b/g, (m, x, off) => (off ? x.toLowerCase() : x));
  const municipioDe = (r) => { const t = (r.municipio || "").trim(); return t && t === t.toUpperCase() ? capitalizar(t) : t; };
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pct = (x) => `${Math.round(x * 100)}\u00a0%`;

  // Licitaciones guardadas por el usuario (solo en este navegador).
  const CLAVE_GUARDADAS = `guardadas:${location.pathname.replace(/[^/]*$/, "")}`;
  let guardadas = new Set();
  try { guardadas = new Set(JSON.parse(localStorage.getItem(CLAVE_GUARDADAS) || "[]")); } catch (e) { /* sin almacenamiento */ }
  // Suscriptores: el enlace privado de su alerta (lo guarda gracias.html) permite guardar las estrellas en su
  // suscripción, para avisarles por correo 3 días y 1 día antes de que cierren.
  const API_ALERTA = "https://arcaslab.es/api/licitaciones/alerta";
  let suscripcion = null;
  try { suscripcion = JSON.parse(localStorage.getItem(`suscripcion:${location.pathname.replace(/[^/]*$/, "")}`) || "null"); } catch (e) { /* sin almacenamiento */ }
  const cola = (id) => String(id || "").replace(/\/+$/, "").split("/").pop();
  let envio = null;
  function sincronizar() {
    if (!suscripcion) return;
    clearTimeout(envio);
    envio = setTimeout(() => {
      fetch(API_ALERTA, { method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ s: suscripcion.s, t: suscripcion.t, guardadas: [...guardadas].map(cola) }) }).catch(() => {});
    }, 1500);
  }
  const persistir = () => { try { localStorage.setItem(CLAVE_GUARDADAS, JSON.stringify([...guardadas])); } catch (e) { /* sin almacenamiento */ } sincronizar(); };
  const contarGuardadas = () => { const n = datos.abiertas.filter((r) => guardadas.has(r.id)).length; $("n-guardadas").textContent = n ? `(${n})` : ""; };

  function historico(r) {
    const I = datos.inteligencia || {};
    const o = (I.organos || {})[r.organoContratacion];
    const sec = (r.sectores || []).map((x) => (I.sectores || {})[x]).find((x) => x && x.nBajas >= 3);
    return { o, sec };
  }
  function lineaHistorico(o) {
    if (!o || !o.n) return "";
    const partes = [];
    if (o.baja != null && o.nBajas >= 2) partes.push(`rebaja mediana del ${pct(o.baja)}`);
    if (o.ofertas) partes.push(`${String(o.ofertas).replace(".", ",")} ofertas de mediana`);
    if (o.ganadores?.length) partes.push(`${o.n === 1 ? "la ganó" : "suele ganar"} ${o.ganadores[0].replace(/\.+$/, ".").replace(/\.$/, "")}`);
    return partes.length ? `${o.n === 1 ? "En su última adjudicación" : `En sus ${o.n} adjudicaciones recientes`}: ${partes.join(", ")}.` : "";
  }

  function calendario(r) {
    const d = (r.fechaLimite || "").replaceAll("-", "");
    if (!d) return;
    const h = (r.horaLimite || "").replace(":", "");
    const inicio = h ? `DTSTART;TZID=Europe/Madrid:${d}T${h}00` : `DTSTART;VALUE=DATE:${d}`;
    const txt = (t) => String(t || "").replace(/[\\,;]/g, (c) => "\\" + c).replace(/\n/g, " ");
    const ics = [
      "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Arcas Lab//Licitaciones//ES", "BEGIN:VEVENT",
      `UID:${txt(r.id || r.expediente)}@arcaslab.es`, `DTSTAMP:${new Date().toISOString().replace(/[-:]/g, "").slice(0, 15)}Z`,
      inicio, `SUMMARY:${txt("Cierra: " + r.titulo)}`, `DESCRIPTION:${txt(r.organoContratacion + " · " + (r.urlDetalle || ""))}`,
      `URL:${txt(r.urlDetalle || "")}`,
      "BEGIN:VALARM", "TRIGGER:-P3D", "ACTION:DISPLAY", "DESCRIPTION:Quedan 3 días para presentar la oferta", "END:VALARM",
      "END:VEVENT", "END:VCALENDAR",
    ].join("\r\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([ics], { type: "text/calendar" }));
    a.download = `plazo-${(r.expediente || "licitacion").replace(/[^\w-]+/g, "_")}.ics`;
    document.body.append(a); a.click(); a.remove();
  }

  function rellenarFicha(cont, r) {
    const { o, sec } = historico(r);
    const filas = [
      ["Expediente", r.expediente], ["Procedimiento", /^\d+$/.test(r.procedimiento || "") ? null : r.procedimiento], ["Duración", r.duracion],
      ["Lotes", r.numeroLotes], ["Valor estimado", r.valorEstimado != null ? euros.format(r.valorEstimado) : null],
      ["Fecha límite", r.fechaLimite ? `${fecha.format(new Date(r.fechaLimite + "T00:00:00"))}${r.horaLimite ? " a las " + r.horaLimite : ""}` : null],
    ].filter(([, v]) => v != null && v !== "");
    let h = `<dl class="ficha-datos">${filas.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>`;
    const lo = lineaHistorico(o);
    if (lo || sec) {
      h += `<div class="ficha-historico"><p class="ficha-titulo">Lo que suele pasar</p>`;
      if (lo) h += `<p><b>${esc(r.organoContratacion)}.</b> ${esc(lo)}</p>`;
      if (o?.ganadores?.length > 1) h += `<p class="nota">Otras adjudicatarias de este órgano: ${esc(o.ganadores.slice(1).join(", "))}.</p>`;
      if (sec) h += `<p>En el sector, la rebaja mediana es del <b>${pct(sec.baja)}</b> (${sec.nBajas} adjudicaciones con importe)${sec.ofertas ? ` y se presentan ${String(sec.ofertas).replace(".", ",")} ofertas de mediana` : ""}.</p>`;
      const ref = o?.bajaP25 != null ? o : sec?.bajaP25 != null ? sec : null;
      if (ref && importeDe(r)) {
        h += `<div class="calculadora"><p class="ficha-titulo">Calcula tu oferta</p>`
          + `<p>Las ofertas ganadoras ${ref === o ? "de este órgano" : "del sector"} rebajaron entre el <b>${pct(ref.bajaP25)}</b> y el <b>${pct(ref.bajaP75)}</b> sobre el presupuesto (la mitad central de ${ref.nBajas} adjudicaciones).</p>`
          + `<label>Tu rebaja <input type="number" min="0" max="80" step="0.5" value="${Math.round(ref.baja * 1000) / 10}" data-calc> %</label>`
          + `<p class="calc-resultado" aria-live="polite"></p></div>`;
      }
      h += `<p class="nota">Calculado con las adjudicaciones de los últimos meses publicadas en la Plataforma. Orientativo.</p></div>`;
    }
    const docs = r.documentos || [];
    h += `<div class="ficha-acciones">`;
    docs.slice(0, 6).forEach((d) => { h += `<a class="boton boton-secundario boton-peq" href="${esc(d.url)}" target="_blank" rel="noopener">${esc(d.tipo)}</a>`; });
    if (r.urlDetalle) h += `<a class="boton boton-secundario boton-peq" href="${esc(r.urlDetalle)}" target="_blank" rel="noopener">Ficha oficial</a>`;
    if (r.fechaLimite) h += `<button type="button" class="boton boton-secundario boton-peq" data-accion="ics">Añadir el plazo al calendario</button>`;
    h += `</div>`;
    cont.innerHTML = h;
    cont.querySelector('[data-accion="ics"]')?.addEventListener("click", () => calendario(r));
    const calc = cont.querySelector("[data-calc]");
    if (calc) {
      const { o: oo, sec: ss } = historico(r);
      const ref = oo?.bajaP25 != null ? oo : ss;
      const salida = cont.querySelector(".calc-resultado");
      const actualizar = () => {
        const b = Math.min(80, Math.max(0, parseFloat(calc.value) || 0)) / 100;
        const zona = b < ref.bajaP25 ? "por debajo de lo habitual: más margen, menos opciones si el precio pesa mucho"
          : b > ref.bajaP75 ? "por encima de lo habitual: revisa costes y el umbral de oferta anormalmente baja del pliego"
          : "dentro de lo habitual en las ofertas ganadoras";
        salida.innerHTML = `Ofertarías <b>${euros.format(importeDe(r) * (1 - b))}</b> sin IVA. Rebaja ${zona}.`;
      };
      calc.addEventListener("input", actualizar);
      actualizar();
    }
  }

  let periodo = "mes";
  function enlacesPlanes() {
    const anual = periodo === "anual";
    document.querySelectorAll(".precio[data-mes]").forEach((p) => { p.innerHTML = anual ? p.dataset.anual : p.dataset.mes; });
    document.querySelectorAll("[data-plan]").forEach((a) => {
      const plan = a.dataset.plan;
      const stripe = plan === "pro" ? (anual ? C.stripeProAnual : C.stripePro) : (anual ? C.stripeEmpresaAnual : C.stripeEmpresa);
      if (stripe) { a.href = stripe; return; }
      const asunto = encodeURIComponent(`Alta plan ${plan === "pro" ? "Pro" : "Empresa"}`);
      const cuerpo = encodeURIComponent("Hola, quiero darme de alta.\n\nEmpresa:\nNIF:\nSectores que me interesan:\nComunidades:\nImporte mínimo:\nPalabras clave (opcional):\n");
      a.href = C.emailContacto ? `mailto:${C.emailContacto}?subject=${asunto}&body=${cuerpo}` : "#precios";
    });
    if (C.portalClientes) {
      $("baja").innerHTML = `Desde el <a href="${C.portalClientes}">portal de clientes</a>, con el email con el que pagaste, o respondiendo a cualquier email de alerta. No hay permanencia.`;
    }
  }

  function rellenarSelect(sel, valores) {
    [...new Set(valores.filter(Boolean))].sort((a, b) => a.localeCompare(b, "es"))
      .forEach((v) => sel.add(new Option(v, v)));
  }

  function filtradas() {
    const texto = quitarTildes($("f-texto").value.trim());
    const sector = $("f-sector").value;
    const comunidad = $("f-comunidad").value;
    const tipo = $("f-tipo").value;
    const provincia = $("f-provincia").value;
    const municipio = $("f-municipio").value;
    const minimo = Number($("f-importe").value) || 0;
    const orden = $("f-orden").value;
    const soloGuardadas = $("f-guardadas").checked;
    const lista = datos.abiertas.filter((r) => {
      if (soloGuardadas && !guardadas.has(r.id)) return false;
      if (sector && !(r.sectores || []).includes(sector)) return false;
      if (comunidad && r.comunidadAutonoma !== comunidad) return false;
      if (tipo && r.tipoContrato !== tipo) return false;
      if (provincia && provinciaDe(r) !== provincia) return false;
      if (municipio && municipioDe(r) !== municipio) return false;
      if (minimo && !(importeDe(r) >= minimo)) return false;
      if (texto && !quitarTildes(`${r.titulo} ${r.organoContratacion} ${r.municipio}`).includes(texto)) return false;
      return true;
    });
    const cmp = {
      plazo: (a, b) => (a.fechaLimite || "9999").localeCompare(b.fechaLimite || "9999"),
      importe: (a, b) => (importeDe(b) || 0) - (importeDe(a) || 0),
      recientes: (a, b) => (b.actualizado || "").localeCompare(a.actualizado || ""),
    }[orden];
    return lista.sort(cmp);
  }

  function pintar() {
    const lista = filtradas();
    const ol = $("licitaciones");
    const tpl = $("tpl-licitacion");
    const refUltima = datos.actualizado ? new Date(datos.actualizado) - 36 * 3600000 : 0;
    ol.replaceChildren();
    lista.slice(0, visibles).forEach((r) => {
      const li = tpl.content.firstElementChild.cloneNode(true);
      const a = li.querySelector(".titulo");
      a.textContent = r.titulo;
      a.href = r.urlDetalle || "#";
      li.querySelector(".organo").textContent = [r.organoContratacion, r.municipio || r.comunidadAutonoma].filter(Boolean).join(", ");
      const bg = li.querySelector(".guardar");
      const marcar = () => { const si = guardadas.has(r.id); bg.setAttribute("aria-pressed", String(si)); bg.firstChild.textContent = si ? "★" : "☆"; bg.title = si ? "Quitar de guardadas" : "Guardar para seguirla"; };
      marcar();
      bg.addEventListener("click", () => { guardadas.has(r.id) ? guardadas.delete(r.id) : guardadas.add(r.id); persistir(); marcar(); contarGuardadas(); });
      const ficha = li.querySelector(".ficha");
      ficha.addEventListener("toggle", () => { if (ficha.open && !ficha.dataset.lleno) { rellenarFicha(ficha.querySelector(".ficha-cuerpo"), r); ficha.dataset.lleno = "1"; } });
      const et = li.querySelector(".etiquetas");
      if (r.actualizado && new Date(r.actualizado) >= refUltima) {
        et.insertAdjacentHTML("beforeend", '<span class="etiqueta etiqueta-nueva">Últimas 24 h</span>');
      }
      [...(r.sectores || []).slice(0, 2), r.comunidadAutonoma, r.tipoContrato].filter(Boolean).forEach((t) => {
        const s = document.createElement("span"); s.className = "etiqueta"; s.textContent = t; et.append(s);
      });
      const imp = importeDe(r);
      li.querySelector(".importe").innerHTML = imp != null ? `${euros.format(imp)}<small>sin IVA</small>` : "<small>Importe no publicado</small>";
      const d = diasHasta(r.fechaLimite);
      const plazo = li.querySelector(".plazo");
      if (d == null) {
        li.querySelector(".dias").textContent = "Sin fecha límite publicada";
        li.querySelector(".cable").hidden = true;
      } else {
        li.querySelector(".conductor").style.width = `${Math.max(4, Math.min(100, (d / ESCALA_DIAS) * 100))}%`;
        li.querySelector(".dias").textContent = d === 0 ? "Cierra hoy" : `${d} ${d === 1 ? "día" : "días"} · hasta el ${fecha.format(new Date(r.fechaLimite + "T00:00:00"))}`;
        if (d <= 7) plazo.classList.add("urgente");
      }
      ol.append(li);
    });
    $("resumen").textContent = lista.length
      ? `${lista.length} ${lista.length === 1 ? "licitación" : "licitaciones"} con estos filtros.`
      : $("f-guardadas").checked
        ? "Aún no has guardado ninguna. Pulsa la estrella de una licitación para seguirla."
        : "Ninguna licitación abierta con estos filtros. Prueba con otra comunidad o quita el importe mínimo.";
    $("mas").hidden = lista.length <= visibles;
  }

  function pintarRanking() {
    const tb = $("ranking");
    tb.replaceChildren();
    (datos.ranking || []).forEach((e) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `<td></td><td class="num"></td><td class="num"></td><td></td>`;
      tr.children[0].textContent = e.nombre;
      if (e.sectores?.length) tr.children[0].insertAdjacentHTML("beforeend", `<small></small>`), (tr.children[0].lastChild.textContent = e.sectores.join(", "));
      tr.children[1].textContent = e.contratos;
      tr.children[2].textContent = e.importe ? euros.format(e.importe) : "—";
      tr.children[3].textContent = (e.comunidades || []).join(", ");
      tb.append(tr);
    });
    if (datos.empresasRanking) {
      $("ganadores-nota").textContent = `Las 10 primeras de ${datos.empresasRanking} empresas que han ganado alguna de las ${datos.adjudicacionesAnalizadas} adjudicaciones ${C.tema || "de energía"} de los últimos cuatro meses.`;
    }
  }

  async function cargar() {
    try {
      const r = await fetch("data/web.json", { cache: "no-cache" });
      if (!r.ok) throw new Error(r.status);
      datos = await r.json();
    } catch (e) {
      $("actualizado").textContent = "No se han podido cargar los datos. Recarga la página en unos minutos.";
      return;
    }
    const n = datos.abiertas.length;
    $("titular").innerHTML = `Hoy hay <span class="cuenta">${n.toLocaleString("es-ES")}</span> licitaciones ${C.tema || "de energía"} abiertas en España`;
    $("actualizado").innerHTML = `Actualizado el <b>${fechaHora.format(new Date(datos.actualizado))}</b>${datos.nuevasHoy ? ` · ${datos.nuevasHoy} nuevas desde ayer` : ""}.`;
    rellenarSelect($("f-sector"), datos.abiertas.flatMap((r) => r.sectores || []));
    rellenarSelect($("f-comunidad"), datos.abiertas.map((r) => r.comunidadAutonoma));
    rellenarSelect($("f-tipo"), datos.abiertas.map((r) => r.tipoContrato));
    // Guardadas en otro dispositivo con la misma suscripción
    if (suscripcion) {
      fetch(`${API_ALERTA}?s=${encodeURIComponent(suscripcion.s)}&t=${encodeURIComponent(suscripcion.t)}`)
        .then((r) => (r.ok ? r.json() : null)).then((d) => {
          if (!d) return;
          const remotas = new Set(d.guardadas || []);
          const antes = guardadas.size;
          datos.abiertas.forEach((r) => { if (remotas.has(cola(r.id))) guardadas.add(r.id); });
          if (guardadas.size !== antes) { try { localStorage.setItem(CLAVE_GUARDADAS, JSON.stringify([...guardadas])); } catch (e) { /* */ } contarGuardadas(); pintar(); }
          $("aviso-guardadas").hidden = false;
        }).catch(() => {});
    }
    // Comunidad → provincia → municipio: cada paso rellena las opciones del siguiente.
    for (let i = 0; i < 3; i++) { aplicarUrl(); encadenar(); }
    contarGuardadas();
    pintar();
    pintarSectores();
    pintarMapa();
    pintarRanking();
    pintarCifras();
    pintarEjemplo();
    pintarPrevistas();
  }

  function pintarPrevistas() {
    const lista = datos.previstas || [];
    if (!lista.length) return;
    const mes = new Intl.DateTimeFormat("es-ES", { month: "long", year: "numeric" });
    $("previstas-lista").innerHTML = lista.map((p) => `<li><a href="${esc(p.urlDetalle || "#")}" target="_blank" rel="noopener">${esc(p.titulo)}</a>`
      + `<span>${esc(p.organoContratacion)} · ${esc(p.comunidadAutonoma || "")}${p.adjudicatarios?.length ? " · hoy lo tiene " + esc(p.adjudicatarios[0]) : ""}</span>`
      + `<span class="previsto">Vence ${p.finOrigen === "publicado" ? "en" : "hacia"} ${esc(mes.format(new Date(p.finContrato + "T00:00:00")))}${p.importeAdjudicado ? " · " + euros.format(p.importeAdjudicado) : ""}</span></li>`).join("");
    $("previstas-total").textContent = (datos.previstasTotal || lista.length).toLocaleString("es-ES");
    $("previstas").hidden = false;
  }

  // Enlaces directos desde las páginas de provincia y sector: ?sector=…&comunidad=…&provincia=…&q=…
  function aplicarUrl() {
    const q = new URLSearchParams(location.search);
    const poner = (id, v) => { if (!v) return; const sel = $(id); if (sel.tagName === "SELECT" && ![...sel.options].some((o) => o.value === v)) return; sel.value = v; };
    poner("f-sector", q.get("sector")); poner("f-comunidad", q.get("comunidad"));
    poner("f-provincia", q.get("provincia")); poner("f-municipio", q.get("municipio")); poner("f-texto", q.get("q"));
  }

  function pintarCifras() {
    const total = datos.abiertas.reduce((s, r) => s + (importeDe(r) || 0), 0);
    const millones = new Intl.NumberFormat("es-ES", { maximumFractionDigits: total >= 1e8 ? 0 : 1 }).format(total / 1e6);
    const c = [
      [datos.abiertas.length.toLocaleString("es-ES"), "abiertas hoy"],
      [String(datos.nuevasHoy || 0), "nuevas desde ayer"],
      [`${millones} M€`, "en juego, sin IVA"],
      [(datos.adjudicacionesAnalizadas || 0).toLocaleString("es-ES"), "adjudicaciones analizadas"],
    ];
    const dl = $("cifras-dia");
    dl.innerHTML = c.map(([n, t]) => `<div><dt>${esc(t)}</dt><dd>${esc(n)}</dd></div>`).join("");
    dl.hidden = false;
  }

  function pintarEjemplo() {
    // Las más recientes, primero las que tienen histórico del órgano (es lo que hace valiosa la alerta).
    const conHist = (r) => (lineaHistorico(historico(r).o) ? 1 : 0);
    const lista = datos.abiertas.filter((r) => importeDe(r))
      .sort((a, b) => conHist(b) - conHist(a) || (b.actualizado || "").localeCompare(a.actualizado || "")).slice(0, 3);
    if (!lista.length) return;
    $("ejemplo-asunto").textContent = `${lista.length} licitaciones ${C.tema || "de energía"} nuevas para ti`;
    $("ejemplo-lista").innerHTML = lista.map((r) => {
      const lo = lineaHistorico(historico(r).o);
      return `<li><b>${esc(r.titulo)}</b><span>${esc(r.organoContratacion)} · ${esc(r.comunidadAutonoma || "")}</span>`
        + `<span>${euros.format(importeDe(r))} · plazo hasta ${r.fechaLimite ? esc(fecha.format(new Date(r.fechaLimite + "T00:00:00"))) : "sin fecha"}</span>`
        + (lo ? `<span class="correo-historico">${esc(lo)}</span>` : "") + `</li>`;
    }).join("");
    $("ejemplo").hidden = false;
  }

  function opciones(sel, valores, todos) {
    const actual = sel.value;
    sel.replaceChildren(new Option(todos, ""));
    rellenarSelect(sel, valores);
    sel.value = [...sel.options].some((o) => o.value === actual) ? actual : "";
  }
  function encadenar() {
    const ca = $("f-comunidad").value;
    const enCa = datos.abiertas.filter((r) => !ca || r.comunidadAutonoma === ca);
    opciones($("f-provincia"), enCa.map(provinciaDe), "Todas");
    const pr = $("f-provincia").value;
    opciones($("f-municipio"), enCa.filter((r) => !pr || provinciaDe(r) === pr).map(municipioDe), "Todos");
  }

  const contar = (lista, f) => lista.reduce((m, r) => { const k = f(r); if (k) m[k] = (m[k] || 0) + 1; return m; }, {});
  let geo = null;
  const NS = "http://www.w3.org/2000/svg";
  const nivel = (n, max) => (n === 0 ? 0 : Math.min(4, 1 + Math.floor((n / max) * 3.999)));
  function caja(d) {
    const nums = d.match(/-?\d+(\.\d+)?/g).map(Number);
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (let i = 0; i < nums.length; i += 2) {
      x0 = Math.min(x0, nums[i]); x1 = Math.max(x1, nums[i]); y0 = Math.min(y0, nums[i + 1]); y1 = Math.max(y1, nums[i + 1]);
    }
    return [x0, y0, x1 - x0, y1 - y0];
  }
  function pintarSvg() {
    const svg = $("mapa-svg");
    const ca = $("f-comunidad").value;
    const lista = datos.abiertas;
    svg.replaceChildren();
    let capa, viewBox;
    if (ca) {
      capa = geo.provincias.filter((p) => p.comunidad === ca);
      const cuenta = contar(lista.filter((r) => r.comunidadAutonoma === ca), provinciaDe);
      capa = capa.map((p) => ({ ...p, n: cuenta[p.nombre] || 0, valor: p.nombre, campo: "f-provincia" }));
      const cajas = capa.map((p) => caja(p.d));
      if (cajas.length) {
        const x0 = Math.min(...cajas.map((c) => c[0])), y0 = Math.min(...cajas.map((c) => c[1]));
        const x1 = Math.max(...cajas.map((c) => c[0] + c[2])), y1 = Math.max(...cajas.map((c) => c[1] + c[3]));
        const m = Math.max(x1 - x0, y1 - y0) * 0.08;
        viewBox = [x0 - m, y0 - m, x1 - x0 + 2 * m, y1 - y0 + 2 * m];
      }
    } else {
      const cuenta = contar(lista, (r) => r.comunidadAutonoma);
      capa = geo.comunidades.map((c) => ({ ...c, n: cuenta[c.nombre] || 0, valor: c.nombre, campo: "f-comunidad" }));
    }
    viewBox = viewBox || [0, 0, geo.ancho, geo.alto];
    svg.setAttribute("viewBox", viewBox.join(" "));
    const escalaTexto = viewBox[2] / geo.ancho;
    const max = Math.max(1, ...capa.map((c) => c.n));
    if (!ca && geo.recuadroCanarias) {
      const [x, y, w, hh] = geo.recuadroCanarias;
      const r = document.createElementNS(NS, "rect");
      Object.entries({ x, y, width: w, height: hh, class: "recuadro" }).forEach(([k, v]) => r.setAttribute(k, v));
      svg.append(r);
    }
    const sel = $("f-provincia").value;
    capa.forEach((c) => {
      const p = document.createElementNS(NS, "path");
      p.setAttribute("d", c.d);
      p.setAttribute("class", "zona");
      p.dataset.nivel = nivel(c.n, max);
      p.setAttribute("tabindex", "0");
      p.setAttribute("role", "button");
      p.setAttribute("aria-label", `${c.nombre}: ${c.n} ${c.n === 1 ? "licitación abierta" : "licitaciones abiertas"}`);
      if (ca && sel === c.nombre) p.setAttribute("aria-pressed", "true");
      const titulo = document.createElementNS(NS, "title"); titulo.textContent = `${c.nombre}: ${c.n}`; p.append(titulo);
      const accion = () => {
        if (c.campo === "f-comunidad") { $("f-comunidad").value = c.valor; $("f-provincia").value = ""; }
        else { $("f-provincia").value = sel === c.valor ? "" : c.valor; }
        $("f-municipio").value = "";
        refrescar();
      };
      p.addEventListener("click", accion);
      p.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); accion(); } });
      svg.append(p);
      if (!ca && (c.nombre === "Ceuta" || c.nombre === "Melilla")) {
        // Son demasiado pequeñas para verse y pulsarse: se marcan con un punto y su nombre.
        const g = document.createElementNS(NS, "g");
        g.setAttribute("class", "ciudad");
        const punto = document.createElementNS(NS, "circle");
        punto.setAttribute("cx", c.c[0]); punto.setAttribute("cy", c.c[1]); punto.setAttribute("r", 9 * escalaTexto);
        punto.dataset.nivel = nivel(c.n, max);
        const et = document.createElementNS(NS, "text");
        et.setAttribute("x", c.c[0] + (c.nombre === "Ceuta" ? -14 : 14) * escalaTexto);
        et.setAttribute("y", c.c[1] + 24 * escalaTexto);
        et.setAttribute("text-anchor", c.nombre === "Ceuta" ? "end" : "start");
        et.setAttribute("font-size", 20 * escalaTexto);
        et.textContent = `${c.nombre} ${c.n}`;
        g.append(punto, et);
        g.addEventListener("click", accion);
        svg.append(g);
        c.sinCifra = true;
      }
    });
    capa.forEach((c) => {
      if (!c.n || c.sinCifra) return;
      const t = document.createElementNS(NS, "text");
      t.setAttribute("x", c.c[0]); t.setAttribute("y", c.c[1]);
      t.setAttribute("class", "cifra");
      t.setAttribute("font-size", (ca ? 30 : 26) * escalaTexto);
      t.setAttribute("stroke-width", 5 * escalaTexto);
      t.textContent = c.n;
      svg.append(t);
    });
    $("volver").hidden = !ca;
  }
  async function cargarMapa() {
    try {
      const r = await fetch("data/mapa.json");
      if (!r.ok) return;
      geo = await r.json();
      if (!geo.comunidades?.length) { geo = null; return; }
      $("mapa-svg").removeAttribute("hidden"); $("teselas").hidden = true; $("leyenda").hidden = false;
      if (datos.abiertas.length) pintarMapa();
    } catch (e) { geo = null; }
  }
  $("volver").addEventListener("click", () => {
    $("f-comunidad").value = ""; $("f-provincia").value = ""; $("f-municipio").value = ""; refrescar();
  });

  function pintarMapa() {
    if (geo) { pintarSvg(); pintarDetalle(); return; }
    const cont = $("teselas");
    const porCa = contar(datos.abiertas, (r) => r.comunidadAutonoma);
    const max = Math.max(1, ...Object.values(porCa));
    const sel = $("f-comunidad").value;
    cont.replaceChildren();
    (window.TESELAS || []).forEach(([ca, corto, col, fila, ancho, iso]) => {
      const n = porCa[ca] || 0;
      const b = document.createElement("button");
      b.className = "tesela";
      b.style.gridColumn = `${col} / span ${ancho}`;
      b.style.gridRow = String(fila);
      // Intensidad de 0 a 4 según el número de licitaciones (escala relativa a la comunidad con más).
      b.dataset.nivel = n === 0 ? 0 : Math.min(4, 1 + Math.floor((n / max) * 3.999));
      b.setAttribute("aria-pressed", String(sel === ca));
      b.setAttribute("aria-label", `${ca}: ${n} ${n === 1 ? "licitación abierta" : "licitaciones abiertas"}`);
      b.innerHTML = `<span class="tesela-n"></span><span class="tesela-nombre" aria-hidden="true"></span><span class="tesela-iso" aria-hidden="true"></span>`;
      b.children[0].textContent = n;
      b.children[1].textContent = corto;
      b.children[2].textContent = iso || corto;
      b.addEventListener("click", () => {
        $("f-comunidad").value = sel === ca ? "" : ca;
        $("f-provincia").value = ""; $("f-municipio").value = "";
        refrescar();
      });
      cont.append(b);
    });
    pintarDetalle();
  }
  function pintarDetalle() {
    const d = $("detalle");
    const ca = $("f-comunidad").value;
    d.classList.toggle("vacio", !ca);
    if (!ca) { d.innerHTML = '<p class="detalle-vacio">Elige una comunidad en el mapa.</p>'; return; }
    const lista = datos.abiertas.filter((r) => r.comunidadAutonoma === ca);
    const provs = Object.entries(contar(lista, provinciaDe)).sort((a, b) => b[1] - a[1]);
    const munis = Object.entries(contar(lista, municipioDe)).sort((a, b) => b[1] - a[1]).slice(0, 8);
    d.replaceChildren();
    const h = document.createElement("h3"); h.textContent = `${ca}: ${lista.length} ${lista.length === 1 ? "abierta" : "abiertas"}`; d.append(h);
    const bloque = (titulo, filas, campo) => {
      if (!filas.length) return;
      const t = document.createElement("p"); t.className = "detalle-titulo"; t.textContent = titulo; d.append(t);
      const ul = document.createElement("ul"); ul.className = "barras";
      const max = filas[0][1];
      filas.forEach(([nombre, n]) => {
        const li = document.createElement("li");
        const b = document.createElement("button");
        b.innerHTML = '<span class="barra-nombre"></span><span class="barra-n"></span><span class="barra-fondo"><span class="barra-relleno"></span></span>';
        b.querySelector(".barra-nombre").textContent = nombre;
        b.querySelector(".barra-n").textContent = n;
        b.querySelector(".barra-relleno").style.width = `${(n / max) * 100}%`;
        b.setAttribute("aria-pressed", String($(campo).value === nombre));
        b.addEventListener("click", () => {
          if (campo === "f-provincia") { $("f-provincia").value = $("f-provincia").value === nombre ? "" : nombre; $("f-municipio").value = ""; }
          else { encadenar(); $("f-municipio").value = $("f-municipio").value === nombre ? "" : nombre; }
          refrescar();
        });
        li.append(b); ul.append(li);
      });
      d.append(ul);
    };
    bloque("Provincias", provs, "f-provincia");
    bloque("Municipios con más licitaciones", munis, "f-municipio");
  }
  function refrescar() {
    const muni = $("f-municipio").value;
    encadenar();
    if (muni && [...$("f-municipio").options].some((o) => o.value === muni)) $("f-municipio").value = muni;
    visibles = POR_PAGINA; pintar(); pintarSectores(); pintarMapa();
  }

  function pintarSectores() {
    document.querySelectorAll(".sector").forEach((b) => {
      const n = datos.abiertas.filter((r) => (r.sectores || []).includes(b.dataset.sector)).length;
      b.querySelector(".sector-n").textContent = `${n} ${n === 1 ? "abierta" : "abiertas"}`;
      b.setAttribute("aria-pressed", String($("f-sector").value === b.dataset.sector));
    });
  }
  document.querySelectorAll(".sector").forEach((b) => b.addEventListener("click", () => {
    const sel = $("f-sector");
    if (![...sel.options].some((o) => o.value === b.dataset.sector)) sel.add(new Option(b.dataset.sector, b.dataset.sector));
    sel.value = sel.value === b.dataset.sector ? "" : b.dataset.sector;
    visibles = POR_PAGINA; pintar(); pintarSectores(); pintarMapa();
    $("lista").scrollIntoView({ behavior: "smooth" });
  }));

  async function cargarCreditos() {
    try {
      const r = await fetch("img/fotos/creditos.json");
      if (!r.ok) return;
      const lista = await r.json();
      const p = $("creditos");
      p.textContent = "Fotos de Wikimedia Commons: ";
      lista.forEach((c, i) => {
        const a = document.createElement("a");
        a.href = c.pagina; a.target = "_blank"; a.rel = "noopener";
        a.textContent = `${c.alt}, ${c.autor}`;
        p.append(a, ` (${c.licencia})${i < lista.length - 1 ? "; " : "."}`);
      });
    } catch (e) { /* sin créditos si no hay fotos */ }
  }

  ["f-texto", "f-sector", "f-tipo", "f-importe", "f-orden", "f-municipio"].forEach((id) =>
    $(id).addEventListener("input", () => { visibles = POR_PAGINA; pintar(); pintarSectores(); pintarDetalle(); }));
  $("f-comunidad").addEventListener("input", () => { $("f-provincia").value = ""; $("f-municipio").value = ""; refrescar(); });
  $("f-provincia").addEventListener("input", () => { $("f-municipio").value = ""; refrescar(); });
  $("mas").addEventListener("click", () => { visibles += POR_PAGINA; pintar(); });

  let aviso;
  window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); aviso = e; $("instalar").hidden = false; });
  $("instalar").addEventListener("click", async () => { if (!aviso) return; aviso.prompt(); await aviso.userChoice; $("instalar").hidden = true; });
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});

  if (C.stripeProAnual && C.stripeEmpresaAnual) {
    $("periodo").hidden = false;
    $("periodo").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
      periodo = b.dataset.periodo;
      $("periodo").querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
      enlacesPlanes();
    }));
  }
  $("f-guardadas").addEventListener("input", () => { visibles = POR_PAGINA; pintar(); });
  enlacesPlanes();
  cargar().then(cargarMapa);
  cargarCreditos();
})();
