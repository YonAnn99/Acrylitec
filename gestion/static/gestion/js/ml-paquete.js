/* Paquete Mercado Libre (Punto de venta).
   El precio lo pone el servidor con la lista de Mercado Libre; aquí solo se muestra
   si el usuario puede ver montos (ML_POS.conMontos). */
(function () {
    'use strict';
    const cfg = window.ML_POS || {};
    const productos = JSON.parse(document.getElementById('ml-productos').textContent);
    const inicialEl = document.getElementById('ml-inicial');
    const inicial = inicialEl ? JSON.parse(inicialEl.textContent) : null;
    const porId = new Map(productos.map(p => [p.id, p]));

    const $ = id => document.getElementById(id);
    const form = $('formML'), lista = $('mlProductos'), tbody = $('mlRenglones');
    const buscar = $('mlBuscar'), otros = $('mlOtros'), hora = $('mlHora'), fecha = $('mlFecha');
    const csrf = form.querySelector('[name=csrfmiddlewaretoken]').value;
    const renglones = new Map();   // producto_id → cantidad

    const dinero = n => '$' + Number(n).toLocaleString('es-MX', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const normal = t => (t || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    const aviso = (msg, tipo) => window.acryToast ? window.acryToast(msg, tipo || 'info') : console.log(msg);
    function el(tag, attrs, hijos) {
        const n = document.createElement(tag);
        Object.entries(attrs || {}).forEach(([k, v]) => {
            if (k === 'text') n.textContent = v; else if (k === 'class') n.className = v; else n.setAttribute(k, v);
        });
        (hijos || []).forEach(h => h && n.appendChild(h));
        return n;
    }

    // ── Productos para elegir ──
    function pintarProductos() {
        const q = normal(buscar.value.trim());
        const visibles = productos.filter(p =>
            (otros.checked || p.ml || renglones.has(p.id)) &&
            (!q || normal(p.nombre).includes(q) || normal(p.sku).includes(q)));
        lista.replaceChildren();
        if (!visibles.length) {
            lista.appendChild(el('p', { class: 'text-muted m-0', text: productos.some(p => p.ml)
                ? 'Ningún producto coincide.' : 'Aún no hay productos en la Lista de Mercado Libre. Marca "Mostrar otros productos".' }));
            return;
        }
        visibles.slice(0, 40).forEach(p => {
            const agotado = p.stock !== null && p.stock < 1;
            const boton = el('button', { type: 'button', class: 'ml-prod' + (renglones.has(p.id) ? ' is-en' : ''), 'data-id': p.id }, [
                p.foto ? el('img', { src: p.foto, alt: '', loading: 'lazy' }) : el('span', { class: 'ml-prod-ph' }, [el('i', { class: 'bi bi-box' })]),
                el('span', { class: 'ml-prod-txt' }, [
                    el('strong', { text: p.nombre }),
                    el('small', { text: [p.sku, p.stock !== null ? `Stock ${p.stock}` : '', p.ml ? '' : 'Fuera de la lista'].filter(Boolean).join(' · ') }),
                ]),
                cfg.conMontos ? el('span', { class: 'ml-prod-precio text-num', text: dinero(p.precio) }) : null,
            ]);
            if (agotado) { boton.disabled = true; boton.title = 'Sin stock'; }
            lista.appendChild(boton);
        });
    }
    lista.addEventListener('click', e => {
        const b = e.target.closest('.ml-prod');
        if (!b) return;
        const id = Number(b.dataset.id);
        agregar(id, (renglones.get(id) || 0) + 1);
    });
    buscar.addEventListener('input', pintarProductos);
    buscar.addEventListener('keydown', e => {
        if (e.key !== 'Enter') return;
        e.preventDefault();
        const primero = lista.querySelector('.ml-prod:not([disabled])');
        if (primero) primero.click();
    });
    otros.addEventListener('change', pintarProductos);

    function agregar(id, cantidad) {
        const p = porId.get(id);
        if (!p) return;
        if (p.stock !== null && cantidad > p.stock) { aviso(`Solo hay ${p.stock} de "${p.nombre}".`, 'warning'); cantidad = p.stock; }
        if (cantidad < 1) renglones.delete(id); else renglones.set(id, cantidad);
        pintarRenglones(); pintarProductos();
    }

    // ── Renglones del paquete ──
    function pintarRenglones() {
        tbody.replaceChildren();
        let piezas = 0, total = 0;
        renglones.forEach((cant, id) => {
            const p = porId.get(id);
            piezas += cant;
            if (cfg.conMontos) total += Number(p.precio) * cant;
            const input = el('input', { type: 'number', class: 'form-control form-control-sm text-num', min: '1', step: '1', value: cant, 'aria-label': `Cantidad de ${p.nombre}` });
            if (p.stock !== null) input.max = p.stock;
            input.addEventListener('change', () => agregar(id, parseInt(input.value, 10) || 0));
            const menos = el('button', { type: 'button', class: 'btn btn-icon btn-sm', 'aria-label': 'Una menos' }, [el('i', { class: 'bi bi-dash' })]);
            const mas = el('button', { type: 'button', class: 'btn btn-icon btn-sm', 'aria-label': 'Una más' }, [el('i', { class: 'bi bi-plus' })]);
            menos.onclick = () => agregar(id, cant - 1);
            mas.onclick = () => agregar(id, cant + 1);
            const quitar = el('button', { type: 'button', class: 'btn btn-icon btn-sm', 'aria-label': `Quitar ${p.nombre}` }, [el('i', { class: 'bi bi-x-lg' })]);
            quitar.onclick = () => agregar(id, 0);
            tbody.appendChild(el('tr', {}, [
                el('td', { style: 'white-space: normal;' }, [el('strong', { text: p.nombre }), p.sku ? el('div', { class: 'text-muted', style: 'font-size: .8125rem;', text: p.sku }) : null]),
                el('td', {}, [el('div', { class: 'ml-cant' }, [menos, input, mas])]),
                cfg.conMontos ? el('td', { class: 'text-end text-num', text: dinero(Number(p.precio) * cant) }) : null,
                el('td', {}, [quitar]),
            ]));
        });
        if (!renglones.size) {
            tbody.appendChild(el('tr', {}, [el('td', { colspan: cfg.conMontos ? 4 : 3, class: 'text-center text-muted', style: 'padding: 20px;', text: 'Toca un producto para agregarlo al paquete.' })]));
        }
        $('mlConteo').textContent = renglones.size;
        $('mlPiezas').textContent = piezas;
        if (cfg.conMontos) $('mlTotal').textContent = dinero(total);
    }

    // ── Hora límite ──
    const botonesHora = form.querySelectorAll('[data-hora]');
    function textoLimite() {
        botonesHora.forEach(b => b.classList.toggle('active', b.dataset.hora === hora.value));
        if (!hora.value) { $('mlLimiteTxt').textContent = '—'; return; }
        const [h, m] = hora.value.split(':').map(Number);
        const local = new Date(); const hoyLocal = `${local.getFullYear()}-${String(local.getMonth() + 1).padStart(2, '0')}-${String(local.getDate()).padStart(2, '0')}`;
        const dia = !fecha.value || fecha.value === hoyLocal ? 'hoy' : fecha.value.split('-').reverse().join('/');
        $('mlLimiteTxt').textContent = `${(h % 12) || 12}:${String(m).padStart(2, '0')} ${h >= 12 ? 'p.m.' : 'a.m.'} · ${dia}`;
    }
    botonesHora.forEach(b => b.addEventListener('click', () => { hora.value = b.dataset.hora; textoLimite(); }));
    hora.addEventListener('input', textoLimite);
    fecha.addEventListener('input', textoLimite);

    // ── Guardar ──
    form.addEventListener('submit', async e => {
        e.preventDefault();
        if (!renglones.size) { aviso('Agrega al menos un producto al paquete.', 'warning'); buscar.focus(); return; }
        if (!hora.value) { aviso('Elige la hora límite de envío.', 'warning'); hora.focus(); return; }
        const boton = $('mlConfirmar');
        boton.disabled = true;
        try {
            const resp = await fetch(cfg.url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
                body: JSON.stringify({
                    referencia: $('mlReferencia').value,
                    fecha_envio: fecha.value,
                    hora_limite: hora.value,
                    notas: $('mlNotas').value,
                    renglones: [...renglones].map(([producto_id, cantidad]) => ({ producto_id, cantidad })),
                }),
            });
            const data = await resp.json();
            if (!data.ok) { aviso(data.error || 'No se pudo guardar.', 'danger'); boton.disabled = false; return; }
            window.location.href = `/ventas/${data.venta_id}/`;
        } catch (err) {
            aviso('Sin conexión con el servidor. Intenta de nuevo.', 'danger');
            boton.disabled = false;
        }
    });

    // ── Inicio (nuevo o edición) ──
    if (inicial) {
        $('mlReferencia').value = inicial.referencia || '';
        if (inicial.fecha_envio) fecha.value = inicial.fecha_envio;
        hora.value = inicial.hora_limite || '';
        $('mlNotas').value = inicial.notas || '';
        (inicial.renglones || []).forEach(r => { if (porId.has(r.producto_id)) renglones.set(r.producto_id, (renglones.get(r.producto_id) || 0) + r.cantidad); });
        // Al editar se puede bajar la fecha mínima a la que ya tenía
        if (fecha.value && fecha.value < fecha.min) fecha.min = fecha.value;
    }
    pintarRenglones(); pintarProductos(); textoLimite();
})();
