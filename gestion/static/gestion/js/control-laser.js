/* ── Control Láser: formulario de registro ──
   Calcula en vivo el tiempo total (todos) y el costo (solo admin: los precios
   llegan en #laser-precios únicamente en su página). Guarda con fetch. */
(function () {
    'use strict';
    const C = window.LASER || {};
    const $ = (id) => document.getElementById(id);
    const leer = (id) => { const el = $(id); return el ? JSON.parse(el.textContent || 'null') : null; };
    const toast = (msg, tipo) => (window.acryToast ? window.acryToast(msg, tipo) : console.log(msg));
    const num = (v) => { const n = parseFloat(String(v ?? '').replace(',', '.')); return Number.isFinite(n) ? n : 0; };
    const dinero = (v) => '$' + v.toLocaleString('es-MX', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

    const form = $('formLaser');
    if (!form) return;
    const precios = C.admin ? (leer('laser-precios') || { tarifas: {}, piezas: {} }) : null;
    const piezas = leer('laser-piezas') || [];
    const CSRF = form.querySelector('[name=csrfmiddlewaretoken]').value;
    const campo = $('laserTrabajo');
    const lista = $('laserSugerencias');
    let pieza = null;        // pieza del catálogo elegida (precio fijo); null = por tiempo
    let sugeridas = [];
    let activa = -1;

    function tiempoTexto(segundos) {
        const min = segundos / 60;
        const redondo = Math.round(min);
        const h = Math.floor(redondo / 60), m = redondo % 60;
        const partes = h ? `${h} h ${m} min` : `${m} min`;
        return `${min.toLocaleString('es-MX', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} min (${partes})`;
    }

    // ── Pieza o trabajo: la modalidad la decide si eligieron una pieza del catálogo ──
    const normal = (t) => String(t || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().trim();

    function ponerPieza(p) {
        pieza = p;
        if (p) campo.value = p.nombre;
        $('laserChip').hidden = !p;
        form.querySelectorAll('[data-solo-tiempo]').forEach((el) => { el.hidden = !!p; });
        $('laserModoTexto').textContent = p
            ? 'Pieza de catálogo: se cobra a precio fijo, no hace falta el tiempo.'
            : 'Se cobra por minuto láser. Si es una pieza del catálogo, elígela de la lista.';
        cerrarLista();
        calcular();
    }

    function cerrarLista() {
        lista.hidden = true;
        campo.setAttribute('aria-expanded', 'false');
        campo.removeAttribute('aria-activedescendant');
        activa = -1;
    }

    function marcar(i) {
        activa = i;
        [...lista.children].forEach((li, n) => li.setAttribute('aria-selected', String(n === i)));
        if (i >= 0) {
            campo.setAttribute('aria-activedescendant', lista.children[i].id);
            lista.children[i].scrollIntoView({ block: 'nearest' });
        } else campo.removeAttribute('aria-activedescendant');
    }

    function sugerir() {
        const q = normal(campo.value);
        sugeridas = q ? piezas.filter((p) => normal(p.nombre).includes(q)).slice(0, 8) : [];
        lista.replaceChildren();
        sugeridas.forEach((p, i) => {
            const li = document.createElement('li');
            li.id = 'laserSug' + i;
            li.setAttribute('role', 'option');
            li.setAttribute('aria-selected', 'false');
            const nombre = document.createElement('span');
            nombre.textContent = p.nombre;
            li.appendChild(nombre);
            if (precios && precios.piezas[p.id]) {
                const pr = document.createElement('span');
                pr.className = 'laser-sug-precio';
                pr.textContent = dinero(num(precios.piezas[p.id]));
                li.appendChild(pr);
            }
            li.addEventListener('mousedown', (e) => { e.preventDefault(); ponerPieza(p); });
            lista.appendChild(li);
        });
        const abierta = sugeridas.length > 0 && !(pieza && normal(pieza.nombre) === q);
        lista.hidden = !abierta;
        campo.setAttribute('aria-expanded', String(abierta));
        activa = -1;
    }

    campo.addEventListener('input', () => {
        // Si cambian el texto, ya no es la pieza del catálogo: vuelve a "por tiempo"
        if (pieza && normal(campo.value) !== normal(pieza.nombre)) ponerPieza(null);
        // Si escriben el nombre completo de una pieza del catálogo, se elige sola
        const exacta = !pieza && piezas.find((p) => normal(p.nombre) === normal(campo.value));
        if (exacta) { const texto = campo.value; ponerPieza(exacta); campo.value = texto; return; }
        sugerir();
    });
    campo.addEventListener('keydown', (e) => {
        if (lista.hidden) {
            if (e.key === 'ArrowDown' && campo.value) { sugerir(); if (!lista.hidden) { e.preventDefault(); marcar(0); } }
            return;
        }
        if (e.key === 'ArrowDown') { e.preventDefault(); marcar(Math.min(activa + 1, sugeridas.length - 1)); }
        else if (e.key === 'ArrowUp') { e.preventDefault(); marcar(Math.max(activa - 1, -1)); }
        else if (e.key === 'Enter' && activa >= 0) { e.preventDefault(); ponerPieza(sugeridas[activa]); }
        else if (e.key === 'Escape') { e.preventDefault(); cerrarLista(); }
    });
    campo.addEventListener('blur', () => setTimeout(cerrarLista, 100));
    $('laserQuitarPieza').addEventListener('click', () => { ponerPieza(null); campo.focus(); campo.select(); });

    function datos() {
        const d = { modalidad: pieza ? 'fijo' : 'tiempo', maquina: $('laserMaquina').value, cantidad: $('laserCantidad').value };
        if (pieza) {
            d.pieza = pieza.id;
        } else {
            d.descripcion = campo.value.trim();
            d.tiempo = $('laserTiempo').value;
            d.unidad = $('laserUnidad').value;
            if ($('laserTarifa')) d.tarifa = $('laserTarifa').value;
        }
        if ($('laserFecha') && $('laserFecha').value) d.creado_en = $('laserFecha').value;
        return d;
    }

    // Todo en segundos, como el servidor (100 × 45 s = 4500 s = 75 min)
    function calcular() {
        const d = datos();
        const cantidad = Math.max(0, Math.floor(num(d.cantidad)));
        let segundos = 0, costo = 0, precio = 0;
        if (!pieza) {
            const porPieza = num(d.tiempo) * (d.unidad === 'min' ? 60 : 1);
            segundos = cantidad * porPieza;
            if (precios) {
                precio = num(precios.tarifas[d.tarifa]);
                costo = segundos * precio / 60;
            }
        } else {
            segundos = cantidad * num(pieza.segundos);
            if (precios) {
                precio = num(precios.piezas[d.pieza]);
                costo = cantidad * precio;
            }
        }
        $('laserTiempoTotal').textContent = segundos > 0 ? tiempoTexto(segundos) : (pieza ? 'Sin tiempo estimado' : '—');
        if (precios) {
            $('laserPrecioEtq').textContent = pieza ? 'Precio unitario' : 'Tarifa';
            $('laserPrecio').textContent = precio ? dinero(precio) + (pieza ? '' : ' / min') : '—';
            $('laserCosto').textContent = dinero(Math.round(costo * 100) / 100);
        }
    }

    // ── Lista de hoy (sin montos para el cajero: el servidor no los manda) ──
    const tbody = $('laserHoy');
    let hoy = leer('laser-hoy') || [];
    function pintarHoy(nuevoId) {
        if (!tbody) return;
        tbody.replaceChildren();
        if (!hoy.length) {
            const tr = document.createElement('tr');
            const td = document.createElement('td');
            td.colSpan = C.admin ? 6 : 5;
            td.className = 'text-center text-muted';
            td.style.padding = '24px';
            td.textContent = 'Aún no hay producción registrada hoy.';
            tr.appendChild(td);
            tbody.appendChild(tr);
        }
        hoy.forEach((r) => {
            const tr = document.createElement('tr');
            if (r.id === nuevoId) tr.className = 'cart-item-enter';
            const celdas = [r.hora, r.maquina, r.descripcion, r.cantidad.toLocaleString('es-MX'), r.tiempo];
            if (C.admin) celdas.push(r.total || '');
            celdas.forEach((v, i) => {
                const td = document.createElement('td');
                td.textContent = v;
                if (i === 3 || i === 5) td.className = 'text-num text-end';
                if (i === 4) td.className = 'text-num';
                if (i === 2 && r.modalidad === 'fijo') {
                    const b = document.createElement('span');
                    b.className = 'badge tag-pagada laser-badge';
                    b.textContent = 'Catálogo';
                    td.append(' ', b);
                }
                tr.appendChild(td);
            });
            tbody.appendChild(tr);
        });
        const conteo = $('laserConteo');
        if (conteo) conteo.textContent = hoy.length;
    }

    // ── Guardar ──
    let guardando = false;
    form.addEventListener('submit', async (e) => {
        e.preventDefault();
        if (guardando) return;
        guardando = true;
        const btn = $('laserGuardar');
        btn.disabled = true;
        try {
            const resp = await fetch(C.url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': CSRF },
                body: JSON.stringify(datos()),
            });
            const data = await resp.json();
            if (!data.ok) { toast(data.error || 'No se pudo guardar.', 'warning'); return; }
            if (C.editando) { window.location.href = data.url; return; }
            toast('Producción registrada correctamente', 'success');
            if (data.hoy) { hoy.unshift(data.registro); pintarHoy(data.registro.id); }
            // Listo para el siguiente lote: se conservan la máquina y la unidad
            campo.value = '';
            $('laserTiempo').value = '';
            $('laserCantidad').value = '1';
            ponerPieza(null);
            campo.focus();
            if ($('laserFecha')) $('laserFecha').value = '';
            calcular();
        } catch (err) {
            console.error(err);
            toast('Error de conexión. Revisa tu internet e intenta de nuevo.', 'error');
        } finally {
            guardando = false;
            btn.disabled = false;
        }
    });

    form.addEventListener('input', calcular);
    form.addEventListener('change', calcular);

    // Reloj (la hora la pone el servidor al guardar)
    const reloj = $('laserReloj');
    if (reloj) {
        const tic = () => { reloj.textContent = new Date().toLocaleString('es-MX', { dateStyle: 'medium', timeStyle: 'short' }); };
        tic();
        setInterval(tic, 30000);
    }

    // Editar: cargar el registro
    const ini = leer('laser-inicial');
    if (ini) {
        $('laserMaquina').value = ini.maquina;
        if ($('laserFecha')) $('laserFecha').value = ini.creado_en;
        $('laserCantidad').value = ini.cantidad;
        const p = ini.modalidad === 'fijo' ? piezas.find((x) => x.id === ini.pieza) : null;
        if (p) {
            ponerPieza(p);
        } else {
            campo.value = ini.descripcion;
            $('laserTiempo').value = ini.tiempo;
            $('laserUnidad').value = 'seg';
            if ($('laserTarifa') && ini.tarifa) $('laserTarifa').value = ini.tarifa;
            ponerPieza(null);
        }
    } else {
        ponerPieza(null);
    }
    pintarHoy();
})();
