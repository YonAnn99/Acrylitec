/* Catálogo público: búsqueda, ficha, pedido (carrito) y envío por WhatsApp.
   Todo el texto se escribe con textContent: nada del servidor se mete como HTML. */
(function () {
    'use strict';

    const D = JSON.parse(document.getElementById('datosCatalogo').textContent);
    const productos = D.productos;
    const porId = new Map(productos.map(p => [p.id, p]));
    const CLAVE = 'acrylitec-catalogo-carrito';
    const $ = (id) => document.getElementById(id);

    // ── Utilidades ──
    function dinero(n) {
        const entero = Math.abs(n - Math.round(n)) < 0.005;
        return new Intl.NumberFormat('es-MX', {
            style: 'currency', currency: 'MXN',
            minimumFractionDigits: entero ? 0 : 2, maximumFractionDigits: entero ? 0 : 2,
        }).format(n);
    }
    function el(tag, clase, texto) {
        const e = document.createElement(tag);
        if (clase) e.className = clase;
        if (texto !== undefined && texto !== null) e.textContent = texto;
        return e;
    }
    const sinAcentos = (t) => (t || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    function precioBase(p, ajuste) {
        return p.precio === null ? null : Number(p.precio) + (Number(ajuste) || 0);
    }
    function textoPrecio(p, ajuste) {
        const precio = precioBase(p, ajuste);
        if (p.modo === 'cotizar' || precio === null) return 'Precio a cotizar';
        return (p.modo === 'desde' ? 'Desde ' : '') + dinero(precio);
    }
    function cookie(nombre) {
        const m = document.cookie.match('(?:^|; )' + nombre + '=([^;]*)');
        return m ? decodeURIComponent(m[1]) : '';
    }
    function evento(tipo, producto) {
        if (!D.url_evento) return;  // vista previa: no cuenta
        try {
            fetch(D.url_evento, {
                method: 'POST', keepalive: true, credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': cookie('csrftoken') },
                body: JSON.stringify({ tipo, producto: producto || null }),
            }).catch(() => {});
        } catch (e) { /* sin analítica no pasa nada */ }
    }
    let avisoTimer;
    function aviso(texto) {
        const a = $('aviso');
        a.textContent = texto;
        a.hidden = false;
        clearTimeout(avisoTimer);
        avisoTimer = setTimeout(() => { a.hidden = true; }, 2200);
    }

    // ── Hojas (ficha, pedido, medida) ──
    let hojaAbierta = null;
    let focoPrevio = null;
    function abrir(hoja) {
        if (hojaAbierta) cerrar(true);
        focoPrevio = document.activeElement;
        hojaAbierta = hoja;
        $('fondo').hidden = false;
        hoja.hidden = false;
        document.body.classList.add('bloqueado');
        requestAnimationFrame(() => { hoja.classList.add('abierta'); $('fondo').classList.add('visible'); });
        const foco = hoja.querySelector('h2') || hoja;
        foco.setAttribute('tabindex', '-1');
        foco.focus({ preventScroll: true });
    }
    function cerrar(rapido) {
        const hoja = hojaAbierta;
        if (!hoja) return;
        hojaAbierta = null;
        hoja.classList.remove('abierta');
        $('fondo').classList.remove('visible');
        const fin = () => { hoja.hidden = true; if (!hojaAbierta) { $('fondo').hidden = true; document.body.classList.remove('bloqueado'); } };
        if (rapido) fin(); else setTimeout(fin, 220);
        if (focoPrevio && !rapido) focoPrevio.focus({ preventScroll: true });
    }
    $('fondo').addEventListener('click', () => cerrar());
    document.querySelectorAll('[data-cerrar]').forEach(b => b.addEventListener('click', () => cerrar()));
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') cerrar(); });

    // ── Tarjetas y filtros ──
    let categoria = '';
    function tarjeta(p) {
        const b = el('button', 'tarjeta');
        b.type = 'button';
        const foto = el('div', 'tarjeta-foto');
        if (p.foto) {
            const img = el('img');
            img.src = p.foto; img.alt = ''; img.loading = 'lazy';
            foto.appendChild(img);
        } else {
            foto.appendChild(el('i', 'bi bi-gem'));
        }
        if (p.etiqueta) foto.appendChild(el('span', 'etiqueta', p.etiqueta));
        b.appendChild(foto);
        const info = el('div', 'tarjeta-info');
        info.appendChild(el('span', 'tarjeta-nombre', p.nombre));
        if (p.medidas) info.appendChild(el('span', 'tarjeta-medidas', p.medidas));
        info.appendChild(el('span', 'tarjeta-precio' + (p.modo === 'cotizar' ? ' cotizar' : ''), textoPrecio(p)));
        b.appendChild(info);
        b.setAttribute('aria-label', `${p.nombre}, ${textoPrecio(p)}`);
        b.addEventListener('click', () => abrirFicha(p));
        return b;
    }

    function pintar() {
        const texto = sinAcentos($('buscar').value.trim());
        const lista = productos.filter(p => {
            if (categoria && String(p.categoria) !== categoria) return false;
            if (!texto) return true;
            return sinAcentos(`${p.nombre} ${p.detalle} ${p.sku} ${p.categoria_nombre} ${p.descripcion}`).includes(texto);
        });
        const rejilla = $('productos');
        rejilla.replaceChildren(...lista.map(tarjeta));
        $('vacio').hidden = lista.length > 0;
        const destacados = productos.filter(p => p.destacado);
        const verDestacados = !texto && !categoria && destacados.length > 0;
        $('seccionDestacados').hidden = !verDestacados;
        if (verDestacados) $('destacados').replaceChildren(...destacados.map(tarjeta));
        const cat = D.categorias.find(c => String(c.id) === categoria);
        $('tituloTodos').textContent = texto ? `Resultados (${lista.length})` : (cat ? cat.nombre : 'Todos los productos');
    }

    function pintarCategorias() {
        const nav = $('categorias');
        if (!D.categorias.length) { nav.hidden = true; return; }
        const opciones = [{ id: '', nombre: 'Todos' }].concat(D.categorias);
        nav.replaceChildren(...opciones.map(c => {
            const b = el('button', 'cat' + (String(c.id) === categoria ? ' activa' : ''), c.nombre);
            b.type = 'button';
            b.setAttribute('aria-pressed', String(c.id) === categoria ? 'true' : 'false');
            b.addEventListener('click', () => { categoria = String(c.id); pintarCategorias(); pintar(); });
            return b;
        }));
    }
    $('buscar').addEventListener('input', pintar);

    // ── Ficha ──
    let fichaActual = null;
    let eleccion = { color: null, espesor: null };
    function opcionesFicha(grupo, lista, contenedor) {
        const caja = contenedor.querySelector('.opciones-lista');
        contenedor.hidden = lista.length === 0;
        caja.replaceChildren(...lista.map((v, i) => {
            const b = el('button', 'opcion' + (i === 0 ? ' activa' : ''), v.nombre);
            b.type = 'button';
            b.setAttribute('aria-pressed', i === 0 ? 'true' : 'false');
            if (grupo === 'espesor' && Number(v.ajuste) > 0 && fichaActual.modo !== 'cotizar') {
                b.appendChild(el('small', null, ` +${dinero(Number(v.ajuste))}`));
            }
            b.addEventListener('click', () => {
                eleccion[grupo] = v;
                caja.querySelectorAll('.opcion').forEach(o => {
                    o.classList.toggle('activa', o === b);
                    o.setAttribute('aria-pressed', o === b ? 'true' : 'false');
                });
                $('fichaPrecio').textContent = textoPrecio(fichaActual, eleccion.espesor && eleccion.espesor.ajuste);
            });
            return b;
        }));
        eleccion[grupo] = lista[0] || null;
    }
    function abrirFicha(p) {
        fichaActual = p;
        const foto = $('fichaFoto');
        foto.replaceChildren();
        if (p.foto) { const img = el('img'); img.src = p.foto; img.alt = p.nombre; foto.appendChild(img); }
        else foto.appendChild(el('i', 'bi bi-gem'));
        $('fichaEtiqueta').hidden = !p.etiqueta;
        $('fichaEtiqueta').textContent = p.etiqueta;
        $('fichaNombre').textContent = p.nombre;
        $('fichaMedidas').hidden = !p.medidas;
        $('fichaMedidas').textContent = p.medidas ? `Medidas: ${p.medidas}` : '';
        const desc = p.descripcion || p.detalle;
        $('fichaDesc').hidden = !desc;
        $('fichaDesc').textContent = desc;
        opcionesFicha('color', p.colores, $('fichaColores'));
        opcionesFicha('espesor', p.espesores, $('fichaEspesores'));
        $('fichaPrecio').textContent = textoPrecio(p, eleccion.espesor && eleccion.espesor.ajuste);
        $('fichaCantidad').value = 1;
        abrir($('hojaFicha'));
    }
    function cantidadDe(input) {
        const n = Math.floor(Number(input.value));
        return Number.isFinite(n) && n >= 1 ? Math.min(n, 9999) : 1;
    }
    document.querySelector('[data-menos]').addEventListener('click', () => { const c = $('fichaCantidad'); c.value = Math.max(1, cantidadDe(c) - 1); });
    document.querySelector('[data-mas]').addEventListener('click', () => { const c = $('fichaCantidad'); c.value = Math.min(9999, cantidadDe(c) + 1); });
    $('fichaAgregar').addEventListener('click', () => {
        const p = fichaActual;
        const cantidad = cantidadDe($('fichaCantidad'));
        agregar(p, eleccion.color, eleccion.espesor, cantidad);
        evento('agregar', p.id);
        cerrar();
        aviso(`Agregado: ${p.nombre}`);
    });

    // ── Pedido (carrito en localStorage) ──
    let carrito = [];
    try { carrito = JSON.parse(localStorage.getItem(CLAVE) || '[]'); } catch (e) { carrito = []; }
    if (!Array.isArray(carrito)) carrito = [];
    // Solo lo que sigue publicado
    carrito = carrito.filter(i => i && porId.has(i.id) && Number(i.cantidad) >= 1);

    function guardarCarrito() {
        try { localStorage.setItem(CLAVE, JSON.stringify(carrito)); } catch (e) { /* modo privado */ }
        pintarCarrito();
    }
    function agregar(p, color, espesor, cantidad) {
        const clave = [p.id, color ? color.id : '', espesor ? espesor.id : ''].join('-');
        const existe = carrito.find(i => i.clave === clave);
        if (existe) existe.cantidad = Math.min(9999, existe.cantidad + cantidad);
        else carrito.push({
            clave, id: p.id, cantidad,
            color: color ? color.nombre : '',
            espesor: espesor ? espesor.nombre : '',
            ajuste: espesor ? Number(espesor.ajuste) || 0 : 0,
        });
        guardarCarrito();
    }
    function calcular() {
        let subtotal = 0, piezas = 0, cotizar = false;
        const renglones = carrito.map(i => {
            const p = porId.get(i.id);
            const unit = precioBase(p, i.ajuste);
            const suma = p.modo === 'fijo' && unit !== null;
            if (suma) subtotal += unit * i.cantidad; else cotizar = true;
            piezas += i.cantidad;
            return { i, p, unit, suma };
        });
        return { renglones, subtotal, piezas, cotizar };
    }
    function pintarCarrito() {
        const { renglones, subtotal, piezas, cotizar } = calcular();
        const flotante = $('abrirCarrito');
        flotante.hidden = carrito.length === 0;
        $('carritoN').textContent = piezas;
        $('carritoTotal').textContent = subtotal > 0 ? dinero(subtotal) : '';
        $('carritoSubtotal').textContent = dinero(subtotal) + (cotizar ? ' + cotizar' : '');
        $('carritoCotizar').hidden = !cotizar;
        const lista = $('carritoLista');
        if (!renglones.length) {
            lista.replaceChildren(el('li', 'carrito-vacio', 'Tu pedido está vacío.'));
            return;
        }
        lista.replaceChildren(...renglones.map(({ i, p, unit, suma }) => {
            const li = el('li', 'carrito-item');
            const info = el('div', 'carrito-info');
            info.appendChild(el('strong', null, p.nombre));
            const variante = [i.color, i.espesor].filter(Boolean).join(' · ');
            if (variante) info.appendChild(el('span', null, variante));
            info.appendChild(el('span', 'carrito-precio', suma ? `${dinero(unit)} c/u · ${dinero(unit * i.cantidad)}` : (p.modo === 'desde' ? `Desde ${dinero(unit)} c/u · a cotizar` : 'Precio a cotizar')));
            li.appendChild(info);
            const cont = el('div', 'contador contador-sm');
            const menos = el('button', null, '−'); menos.type = 'button'; menos.setAttribute('aria-label', `Quitar uno de ${p.nombre}`);
            const n = el('span', 'contador-n', String(i.cantidad));
            const mas = el('button', null, '+'); mas.type = 'button'; mas.setAttribute('aria-label', `Agregar uno de ${p.nombre}`);
            menos.addEventListener('click', () => {
                i.cantidad -= 1;
                if (i.cantidad < 1) carrito = carrito.filter(x => x !== i);
                guardarCarrito();
            });
            mas.addEventListener('click', () => { i.cantidad = Math.min(9999, i.cantidad + 1); guardarCarrito(); });
            cont.append(menos, n, mas);
            li.appendChild(cont);
            return li;
        }));
    }
    $('abrirCarrito').addEventListener('click', () => abrir($('hojaCarrito')));
    $('vaciarCarrito').addEventListener('click', () => { carrito = []; guardarCarrito(); cerrar(); });

    const formPedido = $('formPedido');
    formPedido.querySelectorAll('input[name=tipo]').forEach(r => r.addEventListener('change', () => {
        $('camposEmpresa').hidden = formPedido.tipo.value !== 'mayoreo';
    }));

    function rellenar(plantilla, valores) {
        return plantilla.replace(/\{(nombre_cliente|tipo_pedido|lista_productos|subtotal_estimado|notas)\}/g, (_, k) => valores[k] || '');
    }
    function abrirWhatsApp(texto) {
        const url = `https://wa.me/${D.whatsapp}?text=${encodeURIComponent(texto)}`;
        const ventana = window.open(url, '_blank');
        if (ventana) ventana.opener = null; else location.href = url;
        return url;
    }

    function mensajePedido() {
        const f = formPedido;
        const { renglones, subtotal, cotizar } = calcular();
        const lista = renglones.map(({ i, p, unit, suma }, n) => {
            const lineas = [`${n + 1}. ${p.nombre}${p.medidas ? ` (${p.medidas})` : ''}`];
            const variante = [i.color, i.espesor].filter(Boolean).join(' ');
            if (variante) lineas.push(`   - Variante: ${variante}`);
            const pzas = `${i.cantidad} ${i.cantidad === 1 ? 'pza' : 'pzas'}`;
            if (suma) lineas.push(`   - Cant: ${pzas} × ${dinero(unit)} = ${dinero(unit * i.cantidad)}`);
            else if (p.modo === 'desde' && unit !== null) lineas.push(`   - Cant: ${pzas} · desde ${dinero(unit)} c/u (a cotizar)`);
            else lineas.push(`   - Cant: ${pzas} · precio a cotizar`);
            return lineas.join('\n');
        }).join('\n\n');
        let tipo = 'Personal / Menudeo';
        if (f.tipo.value === 'mayoreo') {
            tipo = 'Corporativo / Mayoreo';
            const empresa = f.empresa.value.trim();
            if (empresa) tipo += `\nEmpresa: ${empresa}`;
            tipo += `\nFactura: ${f.factura.value === 'si' ? 'Sí' : 'No'}`;
        }
        let total = `${dinero(subtotal)} MXN`;
        if (cotizar) total += subtotal > 0 ? ' + productos a cotizar' : ' (por cotizar)';
        return rellenar(D.plantilla, {
            nombre_cliente: f.nombre.value.trim(),
            tipo_pedido: tipo,
            lista_productos: lista,
            subtotal_estimado: total,
            notas: f.notas.value.trim() || 'Sin notas',
        });
    }
    formPedido.addEventListener('submit', (ev) => {
        ev.preventDefault();
        const error = $('errorPedido');
        error.hidden = true;
        if (!carrito.length) { error.textContent = 'Agrega al menos un producto.'; error.hidden = false; return; }
        if (!formPedido.nombre.value.trim()) {
            error.textContent = 'Escribe tu nombre para enviar el pedido.'; error.hidden = false;
            formPedido.nombre.focus(); return;
        }
        evento('envio');
        abrirWhatsApp(mensajePedido());
    });

    // ── Medida especial ──
    const formMedida = $('formMedida');
    let medidaProducto = null;
    D.espesores.forEach(v => { const o = el('option', null, v.nombre); o.value = v.nombre; $('medidaEspesor').appendChild(o); });
    D.colores.forEach(v => { const o = el('option', null, v.nombre); o.value = v.nombre; $('medidaColor').appendChild(o); });
    document.querySelectorAll('[data-abrir-medida]').forEach(b => b.addEventListener('click', () => {
        medidaProducto = b.hasAttribute('data-desde-ficha') ? fichaActual : null;
        $('medidaProducto').hidden = !medidaProducto;
        $('medidaProducto').textContent = medidaProducto ? `Basado en: ${medidaProducto.nombre}` : '';
        $('errorMedida').hidden = true;
        abrir($('hojaMedida'));
    }));
    formMedida.addEventListener('submit', (ev) => {
        ev.preventDefault();
        const f = formMedida;
        const num = (v) => { const n = Number(String(v).replace(',', '.')); return Number.isFinite(n) && n > 0 ? n : 0; };
        const largo = num(f.largo.value), ancho = num(f.ancho.value), alto = num(f.alto.value);
        const cantidad = Math.floor(num(f.cantidad.value));
        const error = $('errorMedida');
        if (!largo || !ancho || cantidad < 1) {
            error.textContent = 'Escribe el largo, el ancho y la cantidad.';
            error.hidden = false; return;
        }
        error.hidden = true;
        const medidas = [largo, ancho, alto].filter(Boolean).join(' × ') + ' cm';
        const lineas = ['Hola, quiero cotizar una medida especial desde su catálogo en línea:', ''];
        if (medidaProducto) lineas.push(`Producto: ${medidaProducto.nombre}`);
        lineas.push(`Medidas: ${medidas}${alto ? ' (largo × ancho × alto)' : ' (largo × ancho)'}`);
        lineas.push(`Espesor: ${f.espesor.value || 'Que me recomienden'}`);
        if (f.color.value) lineas.push(`Color / acabado: ${f.color.value}`);
        lineas.push(`Cantidad: ${cantidad} ${cantidad === 1 ? 'pza' : 'pzas'}`);
        if (f.nombre.value.trim()) lineas.push(`Cliente: ${f.nombre.value.trim()}`);
        if (f.notas.value.trim()) lineas.push(`Notas: ${f.notas.value.trim()}`);
        evento('medida');
        abrirWhatsApp(lineas.join('\n'));
    });

    // ── Corte y grabado láser ──
    const formLaser = $('formLaser');
    if (formLaser) {
        document.querySelectorAll('[data-abrir-laser]').forEach(b => b.addEventListener('click', () => {
            $('errorLaser').hidden = true;
            abrir($('hojaLaser'));
        }));
        formLaser.addEventListener('submit', (ev) => {
            ev.preventDefault();
            const f = formLaser;
            const error = $('errorLaser');
            const descripcion = f.descripcion.value.trim();
            if (!descripcion) {
                error.textContent = 'Cuéntanos qué quieres cortar o grabar.';
                error.hidden = false; f.descripcion.focus(); return;
            }
            error.hidden = true;
            const cantidad = Math.max(1, Math.floor(Number(f.cantidad.value) || 1));
            const lineas = ['Hola, quiero cotizar un trabajo de corte / grabado láser desde su catálogo en línea:', ''];
            lineas.push(`Servicio: ${f.servicio.value}`);
            lineas.push(`Material: ${f.material.value}`);
            if (f.medidas.value.trim()) lineas.push(`Medidas aprox.: ${f.medidas.value.trim()}`);
            lineas.push(`Cantidad: ${cantidad} ${cantidad === 1 ? 'pza' : 'pzas'}`);
            lineas.push(`Descripción: ${descripcion}`);
            if (f.nombre.value.trim()) lineas.push(`Cliente: ${f.nombre.value.trim()}`);
            if (f.archivo.checked) lineas.push('', 'Les envío mi diseño / archivo por este chat.');
            evento('laser');
            abrirWhatsApp(lineas.join('\n'));
        });
    }

    // Para pruebas y soporte: arma el mensaje sin abrir WhatsApp
    window.AcryCatalogo = { mensajePedido, agregar: (id, cantidad) => agregar(porId.get(id), null, null, cantidad || 1), carrito: () => carrito };

    pintarCategorias();
    pintar();
    pintarCarrito();
})();
