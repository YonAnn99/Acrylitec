/* Panel del catálogo en línea (/ajustes/catalogo/). */
document.addEventListener('DOMContentLoaded', function () {
    'use strict';

    const toast = (msg, tipo) => (window.acryToast ? window.acryToast(msg, tipo) : console.log(msg));
    const csrf = () => {
        const campo = document.querySelector('input[name=csrfmiddlewaretoken]');
        return campo ? campo.value : '';
    };

    // ── Pestañas (sin recargar; la URL guarda la pestaña) ──
    const tabs = document.querySelectorAll('.cat-tabs [data-tab]');
    const paneles = document.querySelectorAll('.cat-panel');
    const preview = document.getElementById('catPreview');
    function mostrarTab(nombre) {
        tabs.forEach(t => {
            const activa = t.dataset.tab === nombre;
            t.classList.toggle('active', activa);
            t.setAttribute('aria-selected', activa ? 'true' : 'false');
        });
        paneles.forEach(p => { p.hidden = p.dataset.panel !== nombre; });
        // La vista previa solo acompaña a Personalizar; Productos usa todo el ancho
        const trabajo = document.querySelector('.cat-trabajo');
        if (trabajo) trabajo.dataset.tab = nombre;
        document.body.classList.remove('cat-vista-abierta');
        const fondoVista = document.getElementById('catVistaFondo');
        if (fondoVista) fondoVista.hidden = true;
        if (nombre === 'personalizar') requestAnimationFrame(() => window.dispatchEvent(new Event('resize')));
        const url = new URL(location.href);
        url.searchParams.set('tab', nombre);
        history.replaceState(null, '', url);
    }
    tabs.forEach(t => t.addEventListener('click', () => mostrarTab(t.dataset.tab)));

    // ── Vista previa al lado ──
    const docVista = () => { try { return preview.contentDocument; } catch (e) { return null; } };
    let scrollVista = 0;
    let esperaRecarga = null;
    function recargarVista() {
        if (!preview) return;
        try { scrollVista = preview.contentWindow.scrollY; } catch (e) { scrollVista = 0; }
        preview.src = preview.dataset.src;
    }
    // Después de guardar un producto: espera un poco para juntar varios cambios seguidos
    function recargarLuego() {
        clearTimeout(esperaRecarga);
        esperaRecarga = setTimeout(recargarVista, 600);
    }
    if (preview) {
        preview.addEventListener('load', () => {
            try { if (scrollVista) preview.contentWindow.scrollTo(0, scrollVista); } catch (e) { /* nada */ }
            aplicarBorrador();
        });
        preview.src = preview.dataset.src;
    }
    const btnRecargar = document.getElementById('catRecargar');
    if (btnRecargar) btnRecargar.addEventListener('click', recargarVista);

    // ── Estado (en línea / apagado) ──
    const tarjeta = document.querySelector('.cat-estado');
    const interruptor = document.getElementById('catActivo');
    if (interruptor) {
        interruptor.addEventListener('change', async () => {
            const activo = interruptor.checked;
            const datos = new FormData();
            datos.append('activo', activo ? '1' : '0');
            datos.append('csrfmiddlewaretoken', csrf());
            try {
                const r = await fetch(tarjeta.dataset.urlEstado, { method: 'POST', body: datos, headers: { 'X-CSRFToken': csrf() } });
                const j = await r.json();
                if (!j.ok) throw new Error();
                tarjeta.querySelector('[data-estado-texto]').textContent = j.activo ? 'Tu catálogo está en línea' : 'Tu catálogo está apagado';
                tarjeta.querySelector('[data-aviso-apagado]').hidden = j.activo;
                toast(j.activo ? 'Catálogo en línea' : 'Catálogo apagado', j.activo ? 'success' : 'info');
            } catch (e) {
                interruptor.checked = !activo;
                toast('No se pudo cambiar el estado. Intenta de nuevo.', 'error');
            }
        });
    }

    // ── Copiar enlace ──
    const copiar = document.querySelector('[data-copiar]');
    if (copiar) {
        copiar.addEventListener('click', async () => {
            const url = tarjeta.dataset.urlPublica;
            try {
                await navigator.clipboard.writeText(url);
            } catch (e) {
                const rango = document.createRange();
                rango.selectNodeContents(document.getElementById('catUrl'));
                const sel = getSelection(); sel.removeAllRanges(); sel.addRange(rango);
                document.execCommand('copy');
                sel.removeAllRanges();
            }
            toast('Enlace copiado', 'success');
        });
    }

    // ── Productos: guardar campo por campo ──
    const tabla = document.getElementById('catTabla');
    const fichas = JSON.parse(document.getElementById('catFichas').textContent || '{}');

    async function guardar(fila, datos) {
        const r = await fetch(fila.dataset.url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
            body: JSON.stringify(datos),
        });
        const j = await r.json().catch(() => ({ ok: false }));
        if (!j.ok) throw new Error(j.error || 'No se pudo guardar.');
        fila.dataset.publicado = j.publicado ? '1' : '0';
        fila.dataset.destacado = j.destacado ? '1' : '0';
        const modo = fila.querySelector('[data-modo]');
        if (modo) modo.textContent = j.modo === 'desde' ? 'Se ve "Desde"' : (j.modo === 'cotizar' ? 'Se ve "A cotizar"' : '');
        contar();
        filtrar();
        recargarLuego();
        return j;
    }

    if (tabla) {
        tabla.addEventListener('change', async (ev) => {
            const campo = ev.target.dataset.campo;
            if (!campo || campo === 'destacado') return;
            const fila = ev.target.closest('tr');
            const valor = ev.target.type === 'checkbox' ? ev.target.checked : ev.target.value;
            try {
                await guardar(fila, { [campo]: valor });
                if (campo === 'publicado') toast(valor ? 'Publicado en el catálogo' : 'Oculto del catálogo', 'success');
                else toast('Guardado', 'success');
            } catch (e) {
                if (ev.target.type === 'checkbox') ev.target.checked = !valor;
                toast(e.message, 'error');
            }
        });

        tabla.addEventListener('click', async (ev) => {
            const estrella = ev.target.closest('[data-campo="destacado"]');
            if (estrella) {
                const fila = estrella.closest('tr');
                const nuevo = fila.dataset.destacado !== '1';
                try {
                    await guardar(fila, { destacado: nuevo });
                    estrella.classList.toggle('activa', nuevo);
                    estrella.setAttribute('aria-pressed', nuevo ? 'true' : 'false');
                    estrella.querySelector('i').className = 'bi ' + (nuevo ? 'bi-star-fill' : 'bi-star');
                    toast(nuevo ? 'Destacado: aparece primero' : 'Ya no está destacado', 'success');
                } catch (e) { toast(e.message, 'error'); }
                return;
            }
            const botonFicha = ev.target.closest('[data-ficha]');
            if (botonFicha) abrirFicha(botonFicha.closest('tr'), botonFicha.dataset.nombre);
        });
    }

    // ── Filtros ──
    const buscar = document.getElementById('catBuscar');
    const filtroCat = document.getElementById('catCategoria');
    let filtro = 'todos';
    const quitarAcentos = (t) => t.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();

    function contar() {
        if (!tabla) return;
        const filas = [...tabla.tBodies[0].rows];
        const n = {
            todos: filas.length,
            publicados: filas.filter(f => f.dataset.publicado === '1').length,
            ocultos: filas.filter(f => f.dataset.publicado !== '1').length,
            destacados: filas.filter(f => f.dataset.destacado === '1').length,
        };
        Object.entries(n).forEach(([k, v]) => {
            const el = document.querySelector(`[data-conteo="${k}"]`);
            if (el) el.textContent = v;
        });
    }

    function filtrar() {
        if (!tabla) return;
        const texto = quitarAcentos(buscar.value.trim());
        const cat = filtroCat.value;
        let visibles = 0;
        [...tabla.tBodies[0].rows].forEach(f => {
            let ok = !texto || quitarAcentos(f.dataset.busqueda).includes(texto);
            if (ok && cat) ok = cat === 'sin' ? !f.dataset.categoria : f.dataset.categoria === cat;
            if (ok && filtro === 'publicados') ok = f.dataset.publicado === '1';
            if (ok && filtro === 'ocultos') ok = f.dataset.publicado !== '1';
            if (ok && filtro === 'destacados') ok = f.dataset.destacado === '1';
            f.hidden = !ok;
            if (ok) visibles++;
        });
        const vacio = document.getElementById('catVacio');
        if (vacio) vacio.hidden = visibles > 0;
    }

    if (buscar) buscar.addEventListener('input', filtrar);
    if (filtroCat) filtroCat.addEventListener('change', filtrar);
    document.querySelectorAll('[data-filtro]').forEach(b => b.addEventListener('click', () => {
        filtro = b.dataset.filtro;
        document.querySelectorAll('[data-filtro]').forEach(x => x.classList.toggle('active', x === b));
        filtrar();
    }));

    // ── Ficha del producto (modal) ──
    const modalEl = document.getElementById('modalFicha');
    const form = document.getElementById('formFicha');
    let filaFicha = null;
    function abrirFicha(fila, nombre) {
        filaFicha = fila;
        const f = fichas[fila.dataset.id] || {};
        document.getElementById('modalFichaTitulo').textContent = nombre;
        form.categoria.value = f.categoria || '';
        form.sku.value = f.sku || '';
        form.medidas.value = f.medidas || '';
        form.descripcion.value = f.descripcion || '';
        const marcadas = new Set((f.variantes || []).map(String));
        form.querySelectorAll('input[name=variantes]').forEach(c => { c.checked = marcadas.has(c.value); });
        bootstrap.Modal.getOrCreateInstance(modalEl).show();
    }
    if (form) {
        form.addEventListener('submit', async (ev) => {
            ev.preventDefault();
            const datos = {
                categoria: form.categoria.value,
                sku: form.sku.value,
                medidas: form.medidas.value,
                descripcion: form.descripcion.value,
                variantes: [...form.querySelectorAll('input[name=variantes]:checked')].map(c => Number(c.value)),
            };
            try {
                await guardar(filaFicha, datos);
                fichas[filaFicha.dataset.id] = Object.assign({}, datos, { categoria: datos.categoria ? Number(datos.categoria) : null });
                filaFicha.dataset.categoria = datos.categoria;
                const opcion = form.categoria.selectedOptions[0];
                filaFicha.querySelector('[data-cat-nombre]').textContent = datos.categoria ? opcion.textContent : 'Sin categoría';
                filaFicha.dataset.busqueda = (filaFicha.querySelector('[data-ficha]').dataset.nombre + ' ' + datos.sku).toLowerCase();
                bootstrap.Modal.getOrCreateInstance(modalEl).hide();
                filtrar();
                toast('Ficha guardada', 'success');
            } catch (e) { toast(e.message, 'error'); }
        });
    }

    // ── Personalizar: variables de la plantilla ──
    const plantilla = document.getElementById('cat_plantilla');
    document.querySelectorAll('[data-variable]').forEach(b => b.addEventListener('click', () => {
        const v = b.dataset.variable;
        const ini = plantilla.selectionStart ?? plantilla.value.length;
        const fin = plantilla.selectionEnd ?? ini;
        plantilla.value = plantilla.value.slice(0, ini) + v + plantilla.value.slice(fin);
        plantilla.focus();
        plantilla.setSelectionRange(ini + v.length, ini + v.length);
    }));

    // ── Foto de categoría: se guarda al elegirla ──
    document.querySelectorAll('[data-autoenviar]').forEach(input => input.addEventListener('change', () => {
        if (!input.files.length) return;
        const form = input.closest('form');
        form.requestSubmit(form.querySelector('[data-guardar]'));
    }));
    // Vista previa de la foto en la categoría nueva
    document.querySelectorAll('.cat-lista-nueva .cat-foto input').forEach(input => input.addEventListener('change', () => {
        const label = input.closest('.cat-foto');
        const viejo = label.querySelector('img, i');
        if (!input.files.length || !viejo) return;
        const img = document.createElement('img');
        img.src = URL.createObjectURL(input.files[0]); img.alt = '';
        viejo.replaceWith(img);
    }));

    // ── Eliminar en dos toques (sin ventanas emergentes) ──
    document.querySelectorAll('[data-confirmar]').forEach(b => b.addEventListener('click', (ev) => {
        if (b.dataset.listo === '1') return;
        ev.preventDefault();
        b.dataset.listo = '1';
        b.classList.add('confirmando');
        b.innerHTML = '¿Eliminar?';
        setTimeout(() => {
            b.dataset.listo = '';
            b.classList.remove('confirmando');
            b.innerHTML = '<i class="bi bi-trash"></i>';
        }, 4000);
    }));

    // ── Personalizar: los cambios se ven en la vista previa mientras se escribe ──
    const personalizar = document.getElementById('catPersonalizar');
    const sinGuardar = document.getElementById('catSinGuardar');
    const TEXTOS = ['titulo', 'descripcion', 'banner', 'laser_titulo', 'laser_texto', 'tiempo_entrega', 'aviso_anticipo', 'horario'];
    let hayBorrador = false;
    let logoBorrador = null;
    function aplicarBorrador() {
        const d = docVista();
        if (!hayBorrador || !personalizar || !d || !d.body) return;
        TEXTOS.forEach(nombre => {
            const campo = personalizar.elements[nombre];
            if (!campo) return;
            const valor = campo.value.trim();
            d.querySelectorAll(`[data-vp="${nombre}"]`).forEach(el => {
                el.textContent = valor;
                // En el pie y el carrito el texto va dentro de un <p> con ícono
                const caja = el.tagName === 'SPAN' ? el.parentElement : el;
                if (nombre !== 'titulo' && nombre !== 'laser_titulo') caja.hidden = !valor;
            });
        });
        const acento = personalizar.querySelector('input[name=acento]:checked');
        if (acento) {
            [...d.body.classList].filter(c => c.startsWith('acento-')).forEach(c => d.body.classList.remove(c));
            d.body.classList.add('acento-' + acento.value);
        }
        const laser = personalizar.elements.mostrar_laser;
        const tarjetaLaser = d.getElementById('servicioLaser');
        if (laser && tarjetaLaser) tarjetaLaser.hidden = !laser.checked;
        const logo = d.querySelector('[data-vp-logo]');
        if (logo && logoBorrador) logo.src = logoBorrador;
        if (d.title !== undefined && personalizar.elements.titulo) d.title = personalizar.elements.titulo.value;
    }
    if (personalizar) {
        const alCambiar = (ev) => {
            if (ev.target.name === 'logo') {
                if (logoBorrador) URL.revokeObjectURL(logoBorrador);
                logoBorrador = ev.target.files.length ? URL.createObjectURL(ev.target.files[0]) : null;
            }
            hayBorrador = true;
            if (sinGuardar) sinGuardar.hidden = false;
            aplicarBorrador();
        };
        personalizar.addEventListener('input', alCambiar);
        personalizar.addEventListener('change', alCambiar);
    }

    // ── Vista previa: móvil / escritorio ──
    const marco = document.querySelector('.cat-preview-marco');
    function escalar() {
        if (!marco || !preview) return;
        if (marco.dataset.marco === 'escritorio') {
            const ancho = marco.clientWidth - 32;
            const escala = Math.min(1, ancho / 1280);
            preview.style.transform = `scale(${escala})`;
            preview.style.height = `${(marco.clientHeight - 32) / escala}px`;
        } else {
            preview.style.transform = '';
            preview.style.height = '';
        }
    }
    document.querySelectorAll('[data-dispositivo]').forEach(b => b.addEventListener('click', () => {
        marco.dataset.marco = b.dataset.dispositivo;
        document.querySelectorAll('[data-dispositivo]').forEach(x => x.classList.toggle('active', x === b));
        escalar();
    }));
    window.addEventListener('resize', escalar);

    // ── Pantallas angostas: la vista previa se abre como panel ──
    const vista = document.getElementById('catVista');
    const fondo = document.getElementById('catVistaFondo');
    const abrirVista = document.getElementById('catVistaAbrir');
    const cerrarVista = () => { document.body.classList.remove('cat-vista-abierta'); if (fondo) fondo.hidden = true; };
    if (abrirVista && vista) {
        abrirVista.addEventListener('click', () => {
            document.body.classList.add('cat-vista-abierta');
            fondo.hidden = false;
            escalar();
        });
        fondo.addEventListener('click', cerrarVista);
        document.getElementById('catVistaCerrar').addEventListener('click', cerrarVista);
        document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape') cerrarVista(); });
    }
});
