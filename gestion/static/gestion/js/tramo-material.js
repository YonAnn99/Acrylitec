/* ── Tramo de material (Largo × Ancho de lámina) ──
   Calcula las piezas de una placa o una caja y el rectángulo de lámina donde caben.
   Es un cálculo interno: nunca se muestra en el ticket. */
(function (raiz) {
    'use strict';

    const MARGEN = 1;               // cm de margen de corte en placas
    const SIN_TAPA = 'sin_tapa';

    const redondear = (v) => Math.ceil(v * 2 - 1e-9) / 2;   // hacia arriba a 0.5 cm
    const num = (v) => {
        const n = parseFloat(String(v ?? '').replace(',', '.'));
        return Number.isFinite(n) && n > 0 ? n : 0;
    };

    function calcular({ largo, ancho, alto, espesorMm, tapa } = {}) {
        const L = num(largo), A = num(ancho), H = num(alto);
        const e = num(espesorMm) / 10;            // mm → cm
        const vacio = { esCaja: H > 0, piezas: [], numPiezas: 0, tramoLargo: 0, tramoAncho: 0, areaTramoCm2: 0, volumenL: 0 };
        if (!L || !A) return vacio;

        if (!H) {
            const tramoLargo = redondear(L + MARGEN), tramoAncho = redondear(A + MARGEN);
            return {
                esCaja: false,
                piezas: [{ nombre: 'Placa', l: L, a: A, n: 1 }],
                numPiezas: 1,
                tramoLargo, tramoAncho,
                areaTramoCm2: tramoLargo * tramoAncho,
                volumenL: 0,
            };
        }

        const conTapa = tapa !== SIN_TAPA;
        const interiorA = Math.max(A - 2 * e, 0);
        const interiorL = Math.max(L - 2 * e, 0);
        const piezas = [
            { nombre: 'Frente y reverso', l: L, a: H, n: 2 },
            { nombre: 'Laterales', l: interiorA, a: H, n: 2 },
            { nombre: 'Base', l: interiorL, a: interiorA, n: 1 },
        ];
        if (conTapa) piezas.push({ nombre: 'Tapa', l: L, a: A, n: 1 });

        // Acomodo en 2 filas: (frente + reverso + tapa) y (laterales + base)
        const fila1Largo = 2 * L + (conTapa ? L : 0);
        const fila1Alto = Math.max(H, conTapa ? A : 0);
        const fila2Largo = 2 * interiorA + interiorL;
        const fila2Alto = Math.max(H, interiorA);
        const tramoLargo = redondear(Math.max(fila1Largo, fila2Largo));
        const tramoAncho = redondear(fila1Alto + fila2Alto);

        return {
            esCaja: true,
            piezas,
            numPiezas: piezas.reduce((s, p) => s + p.n, 0),
            tramoLargo, tramoAncho,
            areaTramoCm2: tramoLargo * tramoAncho,
            volumenL: (L * A * H) / 1000,
        };
    }

    const api = { calcular, MARGEN, SIN_TAPA };
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
    else raiz.AcryTramo = api;
})(typeof window !== 'undefined' ? window : globalThis);
