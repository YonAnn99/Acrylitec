/* ── Vista previa 3D del artículo (Punto de venta) ──
   Caja translúcida si hay Alto; placa plana si no. Escucha el evento
   'acry:articulo' que manda calcularMontoRealTime() con las medidas. */
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { CSS2DRenderer, CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js';

const caja = document.getElementById('vista3d');
const lienzo = document.getElementById('vista3dLienzo');
const aviso = document.getElementById('vista3dAviso');
const etiquetaPlaca = document.getElementById('vista3dPlaca');

function mostrarAviso(texto) {
    aviso.textContent = texto;
    aviso.hidden = !texto;
}

function hayWebGL() {
    try {
        const c = document.createElement('canvas');
        return !!(window.WebGLRenderingContext && (c.getContext('webgl2') || c.getContext('webgl')));
    } catch { return false; }
}

if (!caja) {
    // El POS no tiene vista 3D en esta página
} else if (!hayWebGL()) {
    window.AcryVista3DLista = true;
    mostrarAviso('Tu navegador no permite la vista 3D. La calculadora sigue funcionando.');
} else {
    iniciar();
}

function iniciar() {
    window.AcryVista3DLista = true;
    const reducido = matchMedia('(prefers-reduced-motion: reduce)').matches;

    const render = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    render.setPixelRatio(Math.min(devicePixelRatio, 2));
    lienzo.appendChild(render.domElement);

    const etiquetas = new CSS2DRenderer();
    etiquetas.domElement.className = 'vista3d-etiquetas';
    lienzo.appendChild(etiquetas.domElement);

    const escena = new THREE.Scene();
    const camara = new THREE.PerspectiveCamera(35, 1, 0.1, 5000);
    const controles = new OrbitControls(camara, etiquetas.domElement);
    controles.enableDamping = true;
    controles.dampingFactor = 0.08;
    controles.autoRotateSpeed = 1.6;

    escena.add(new THREE.HemisphereLight(0xffffff, 0x1a1917, 1.4));
    const luz = new THREE.DirectionalLight(0xffffff, 1.6);
    luz.position.set(3, 5, 4);
    escena.add(luz);

    const rejilla = new THREE.GridHelper(1, 10, 0x3a3631, 0x2a2724);
    rejilla.material.transparent = true;
    rejilla.material.opacity = 0.55;
    escena.add(rejilla);

    const matAcrilico = new THREE.MeshPhysicalMaterial({
        color: 0xa8ecff, roughness: 0.06, metalness: 0, clearcoat: 1,
        transparent: true, opacity: 0.26, side: THREE.DoubleSide, depthWrite: false,
    });
    const matBorde = new THREE.LineBasicMaterial({ color: 0xdff8ff, transparent: true, opacity: 0.9 });
    const matCota = new THREE.LineBasicMaterial({ color: 0xc9a45c });
    const matHerraje = new THREE.MeshStandardMaterial({ color: 0xd9b56a, metalness: 0.6, roughness: 0.35 });

    let figura = null;
    let tamano = 30;
    let ultimaClave = '';
    let vista = 'iso';
    let primera = true;

    // ── Piezas ──
    function panel(grupo, ancho, alto, fondo, x, y, z) {
        const geo = new THREE.BoxGeometry(ancho, alto, fondo);
        const m = new THREE.Mesh(geo, matAcrilico);
        m.position.set(x, y, z);
        const borde = new THREE.LineSegments(new THREE.EdgesGeometry(geo), matBorde);
        borde.position.copy(m.position);
        grupo.add(m, borde);
    }

    function cota(grupo, desde, hasta, texto, clase) {
        const a = new THREE.Vector3(...desde), b = new THREE.Vector3(...hasta);
        const linea = new THREE.BufferGeometry().setFromPoints([a, b]);
        grupo.add(new THREE.Line(linea, matCota));
        const dir = b.clone().sub(a).normalize();
        const tick = Math.max(tamano * 0.018, 0.2);
        const perp = Math.abs(dir.y) > 0.9 ? new THREE.Vector3(1, 0, 0) : new THREE.Vector3(0, 1, 0);
        [a, b].forEach((p) => {
            const g = new THREE.BufferGeometry().setFromPoints([
                p.clone().addScaledVector(perp, -tick), p.clone().addScaledVector(perp, tick)]);
            grupo.add(new THREE.Line(g, matCota));
        });
        const div = document.createElement('div');
        div.className = 'cota-3d ' + (clase || '');
        div.textContent = texto;
        const obj = new CSS2DObject(div);
        obj.position.copy(a.clone().add(b).multiplyScalar(0.5));
        grupo.add(obj);
    }

    const fmt = (v) => (Math.round(v * 100) / 100).toLocaleString('es-MX');

    function construir(d) {
        if (figura) {
            figura.traverse((o) => {
                if (o.geometry) o.geometry.dispose();
                if (o.element) o.element.remove();
            });
            escena.remove(figura);
        }
        figura = new THREE.Group();
        const L = d.largo, A = d.ancho, H = d.alto;
        const esCaja = H > 0;
        tamano = Math.max(L, A, H, 1);
        const sep = tamano * 0.09;                 // separación de las cotas

        if (esCaja) {
            const t = Math.max(d.espesorMm / 10, tamano * 0.006);
            panel(figura, L, t, A, 0, t / 2, 0);                                   // base
            panel(figura, L, H, t, 0, H / 2, A / 2 - t / 2);                       // frente
            panel(figura, L, H, t, 0, H / 2, -A / 2 + t / 2);                      // reverso
            panel(figura, t, H, A - 2 * t, L / 2 - t / 2, H / 2, 0);               // lateral
            panel(figura, t, H, A - 2 * t, -L / 2 + t / 2, H / 2, 0);              // lateral
            if (d.tapa !== 'sin_tapa') {
                const alza = d.tapa === 'desmontable' ? tamano * 0.14 : tamano * 0.035;
                panel(figura, L, t, A, 0, H + alza + t / 2, 0);
                const r = Math.max(tamano * 0.02, 0.2);
                if (d.tapa === 'bisagras') {
                    [-L * 0.3, L * 0.3].forEach((x) => {
                        const b = new THREE.Mesh(new THREE.CylinderGeometry(r, r, L * 0.14, 16), matHerraje);
                        b.rotation.z = Math.PI / 2;
                        b.position.set(x, H + alza / 2, -A / 2 - r * 0.6);
                        figura.add(b);
                    });
                } else if (d.tapa === 'magnetico') {
                    [-L * 0.25, L * 0.25].forEach((x) => {
                        const m = new THREE.Mesh(new THREE.CylinderGeometry(r * 1.4, r * 1.4, r, 20), matHerraje);
                        m.position.set(x, H, A / 2 - t * 2);
                        figura.add(m);
                    });
                }
            }
            cota(figura, [-L / 2, 0, A / 2 + sep], [L / 2, 0, A / 2 + sep], `↔ Largo: ${fmt(L)} cm`);
            cota(figura, [L / 2 + sep, 0, A / 2], [L / 2 + sep, 0, -A / 2], `↗ Ancho: ${fmt(A)} cm`);
            cota(figura, [-L / 2 - sep, 0, A / 2], [-L / 2 - sep, H, A / 2], `↕ Alto: ${fmt(H)} cm`);
        } else {
            const t = Math.max(d.espesorMm / 10, tamano * 0.015);
            panel(figura, L, t, A, 0, t / 2, 0);
            cota(figura, [-L / 2, 0, A / 2 + sep], [L / 2, 0, A / 2 + sep], `↔ Largo: ${fmt(L)} cm`);
            cota(figura, [L / 2 + sep, 0, A / 2], [L / 2 + sep, 0, -A / 2], `↗ Ancho: ${fmt(A)} cm`);
        }

        figura.position.y = -(esCaja ? H : 0) / 2;
        escena.add(figura);
        rejilla.scale.setScalar(tamano * 1.8);
        rejilla.position.y = figura.position.y - 0.01;

        etiquetaPlaca.hidden = esCaja;
        etiquetaPlaca.textContent = d.espesorMm ? `Placa plana (Espesor: ${fmt(d.espesorMm)} mm)` : 'Placa plana';
    }

    // ── Cámara ──
    const DIRECCIONES = {
        iso: new THREE.Vector3(1, 0.85, 1.25),
        planta: new THREE.Vector3(0, 1, 0.0001),
        frente: new THREE.Vector3(0, 0.08, 1),
    };
    let destino = null;

    function encuadrar(nombre, inmediato) {
        vista = nombre;
        const radio = tamano * 0.95;
        const dist = radio / Math.sin(THREE.MathUtils.degToRad(camara.fov / 2)) * 0.9;
        destino = DIRECCIONES[nombre].clone().normalize().multiplyScalar(dist);
        controles.target.set(0, 0, 0);
        controles.minDistance = dist * 0.3;
        controles.maxDistance = dist * 4;
        camara.near = dist / 100;
        camara.far = dist * 20;
        camara.updateProjectionMatrix();
        if (inmediato || reducido) { camara.position.copy(destino); destino = null; }
        document.querySelectorAll('[data-vista3d]').forEach((b) =>
            b.setAttribute('aria-pressed', String(b.dataset.vista3d === nombre)));
    }

    function actualizar(d) {
        if (!d || d.bloqueado) {
            if (figura) figura.visible = false;
            etiquetaPlaca.hidden = true;
            mostrarAviso(d && d.bloqueado ? 'Producto con precio fijo: no lleva medidas.' : 'Escribe largo y ancho para ver la pieza.');
            ultimaClave = '';
            return;
        }
        if (!(d.largo > 0 && d.ancho > 0)) {
            if (figura) figura.visible = false;
            etiquetaPlaca.hidden = true;
            mostrarAviso('Escribe largo y ancho para ver la pieza.');
            ultimaClave = '';
            return;
        }
        mostrarAviso('');
        const clave = [d.largo, d.ancho, d.alto, d.espesorMm, d.tapa].join('|');
        if (clave === ultimaClave) return;
        const antes = tamano;
        const eraCaja = ultimaClave && Number(ultimaClave.split('|')[2]) > 0;
        ultimaClave = clave;
        construir(d);
        // Reencuadrar solo si cambia mucho el tamaño o la forma
        if (primera || !eraCaja !== !(d.alto > 0) || tamano > antes * 1.25 || tamano < antes * 0.6) {
            encuadrar(vista, primera);
            primera = false;
        }
    }

    // ── Botones ──
    document.querySelectorAll('[data-vista3d]').forEach((b) =>
        b.addEventListener('click', () => encuadrar(b.dataset.vista3d)));
    const btnRotar = document.getElementById('vista3dRotar');
    btnRotar.addEventListener('click', () => {
        controles.autoRotate = !controles.autoRotate;
        btnRotar.setAttribute('aria-pressed', String(controles.autoRotate));
    });

    // ── Tamaño y ciclo ──
    function ajustar() {
        const w = lienzo.clientWidth, h = lienzo.clientHeight;
        if (!w || !h) return;
        render.setSize(w, h);
        etiquetas.setSize(w, h);
        camara.aspect = w / h;
        camara.updateProjectionMatrix();
    }
    new ResizeObserver(ajustar).observe(lienzo);
    ajustar();

    let visible = true;
    new IntersectionObserver(([e]) => { visible = e.isIntersecting; }).observe(lienzo);

    render.setAnimationLoop(() => {
        if (!visible || document.hidden) return;
        if (destino) {
            camara.position.lerp(destino, 0.18);
            if (camara.position.distanceTo(destino) < tamano * 0.005) { camara.position.copy(destino); destino = null; }
        }
        controles.update();
        render.render(escena, camara);
        etiquetas.render(escena, camara);
    });

    document.addEventListener('acry:articulo', (e) => actualizar(e.detail));
    actualizar(window.AcryArticulo);
}
