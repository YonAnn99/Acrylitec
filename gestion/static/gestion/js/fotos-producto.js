/* Fotos del producto: galería de hasta 6 con recorte cuadrado (formulario de Productos). */
document.addEventListener('DOMContentLoaded', function () {
    'use strict';

    const tarjeta = document.getElementById('fotosProducto');
    if (!tarjeta) return;
    // Sin Cropper o sin DataTransfer se queda el formulario de siempre (una foto)
    let puedeArmarArchivos = true;
    try { new DataTransfer(); } catch (e) { puedeArmarArchivos = false; }
    if (!window.Cropper || !puedeArmarArchivos || !window.bootstrap) return;

    const MAXIMO = Number(tarjeta.dataset.maximo) || 6;
    const galeria = document.getElementById('fotosGaleria');
    const botones = document.getElementById('fotosBotones');
    const conteo = document.getElementById('fotosConteo');
    const inputSubir = document.getElementById('fotoInput');
    const inputCamara = document.getElementById('fotoCamara');
    const inputNuevas = document.getElementById('fotosNuevas');
    const inputOrden = document.getElementById('galeriaOrden');
    const form = tarjeta.closest('form');
    const toast = (msg, tipo) => (window.acryToast ? window.acryToast(msg, tipo) : console.log(msg));

    // Desde aquí manda la galería; los campos de una sola foto ya no se envían
    inputSubir.removeAttribute('name');
    inputCamara.removeAttribute('name');
    inputNuevas.disabled = false;
    inputOrden.disabled = false;

    // existentes: {id, src}; nuevas: {blob, src}
    let fotos = [...galeria.querySelectorAll('.foto-item')].map(li => ({ id: Number(li.dataset.id), src: li.dataset.src }));

    function boton(clase, icono, etiqueta, accion) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'foto-accion ' + clase;
        b.setAttribute('aria-label', etiqueta);
        b.title = etiqueta;
        const i = document.createElement('i');
        i.className = 'bi ' + icono;
        b.appendChild(i);
        b.addEventListener('click', accion);
        return b;
    }

    function mover(i, a) {
        const [f] = fotos.splice(i, 1);
        fotos.splice(a, 0, f);
        pintar();
    }

    function pintar() {
        galeria.replaceChildren(...fotos.map((f, i) => {
            const li = document.createElement('li');
            li.className = 'foto-item' + (i === 0 ? ' principal' : '');
            const img = document.createElement('img');
            img.src = f.src; img.alt = '';
            li.appendChild(img);
            if (i === 0) {
                const marca = document.createElement('span');
                marca.className = 'foto-marca';
                marca.textContent = 'Principal';
                li.appendChild(marca);
            }
            const acciones = document.createElement('div');
            acciones.className = 'foto-acciones';
            if (i > 0) acciones.appendChild(boton('', 'bi-star', 'Hacer principal', () => mover(i, 0)));
            if (i > 0) acciones.appendChild(boton('', 'bi-arrow-left', 'Mover a la izquierda', () => mover(i, i - 1)));
            if (i < fotos.length - 1) acciones.appendChild(boton('', 'bi-arrow-right', 'Mover a la derecha', () => mover(i, i + 1)));
            acciones.appendChild(boton('', 'bi-crop', 'Recortar de nuevo', () => recortar([{ src: f.src, indice: i }])));
            acciones.appendChild(boton('peligro', 'bi-x-lg', 'Quitar foto', () => {
                const [quitada] = fotos.splice(i, 1);
                if (quitada.blob) URL.revokeObjectURL(quitada.src);
                pintar();
            }));
            li.appendChild(acciones);
            return li;
        }));
        conteo.textContent = `${fotos.length} de ${MAXIMO}`;
        botones.hidden = fotos.length >= MAXIMO;
    }

    // ── Recorte ──
    const modalEl = document.getElementById('modalRecorte');
    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    const imagen = document.getElementById('recorteImagen');
    let cropper = null;
    let cola = [];      // [{src, indice?, temporal?}]
    let actual = null;

    function recortar(lista) {
        cola = cola.concat(lista);
        if (!actual) siguiente();
    }
    function siguiente() {
        actual = cola.shift() || null;
        if (!actual) return;
        imagen.src = actual.src;
        modal.show();
    }
    modalEl.addEventListener('shown.bs.modal', () => {
        cropper = new Cropper(imagen, {
            aspectRatio: 1, viewMode: 1, dragMode: 'move', autoCropArea: 1,
            background: false, responsive: true, toggleDragModeOnDblclick: false,
        });
    });
    modalEl.addEventListener('hidden.bs.modal', () => {
        if (cropper) { cropper.destroy(); cropper = null; }
        if (actual && actual.temporal) URL.revokeObjectURL(actual.src);
        actual = null;
        siguiente();
    });
    modalEl.querySelectorAll('[data-girar]').forEach(b => b.addEventListener('click', () => cropper && cropper.rotate(Number(b.dataset.girar))));
    modalEl.querySelectorAll('[data-zoom]').forEach(b => b.addEventListener('click', () => cropper && cropper.zoom(Number(b.dataset.zoom))));

    document.getElementById('recorteUsar').addEventListener('click', () => {
        if (!cropper) return;
        const lienzo = cropper.getCroppedCanvas({ width: 1200, height: 1200, fillColor: '#fff', imageSmoothingQuality: 'high' });
        if (!lienzo) { toast('No se pudo recortar la foto.', 'error'); return; }
        const destino = actual;
        lienzo.toBlob((blob) => {
            if (!blob) { toast('No se pudo recortar la foto.', 'error'); return; }
            const nueva = { blob, src: URL.createObjectURL(blob) };
            if (destino && Number.isInteger(destino.indice) && fotos[destino.indice]) {
                const vieja = fotos[destino.indice];
                if (vieja.blob) URL.revokeObjectURL(vieja.src);
                fotos[destino.indice] = nueva;
            } else if (fotos.length < MAXIMO) {
                fotos.push(nueva);
            }
            pintar();
            modal.hide();
        }, 'image/jpeg', 0.88);
    });

    function elegir(input) {
        const espacio = MAXIMO - fotos.length;
        const archivos = [...input.files].filter(f => f.type.startsWith('image/'));
        input.value = '';
        if (!archivos.length) return;
        if (archivos.length > espacio) toast(`Solo caben ${espacio} foto(s) más; se tomarán las primeras.`, 'warning');
        recortar(archivos.slice(0, espacio).map(f => ({ src: URL.createObjectURL(f), temporal: true })));
    }
    inputSubir.addEventListener('change', () => elegir(inputSubir));
    inputCamara.addEventListener('change', () => elegir(inputCamara));

    // ── Al guardar: orden de la galería + archivos nuevos ──
    form.addEventListener('submit', () => {
        const dt = new DataTransfer();
        const orden = fotos.map(f => {
            if (f.blob) {
                dt.items.add(new File([f.blob], `foto-${dt.items.length + 1}.jpg`, { type: 'image/jpeg' }));
                return { nueva: dt.items.length - 1 };
            }
            return { id: f.id };
        });
        inputNuevas.files = dt.files;
        inputOrden.value = JSON.stringify(orden);
    });

    pintar();
});
