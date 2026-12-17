/* ═══════════════════════════════════════════════════════════════════
   ACRYLITEC — App instalable (PWA)
   - Registra el service worker (/sw.js)
   - Botón "Instalar app": Chrome/Edge/Android con el aviso del navegador;
     iPhone/iPad con los pasos de Safari (Compartir → Agregar a inicio)
   ═══════════════════════════════════════════════════════════════════ */
(function () {
    'use strict';

    if ('serviceWorker' in navigator) {
        window.addEventListener('load', function () {
            navigator.serviceWorker.register('/sw.js').catch(function () { /* sin PWA, la web sigue igual */ });
        });
    }

    var instalada = window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true;
    var esIOS = /iphone|ipad|ipod/i.test(navigator.userAgent) ||
        (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    var aviso = null;  // evento beforeinstallprompt guardado

    function botones() { return document.querySelectorAll('[data-instalar-app]'); }
    function mostrar(si) { botones().forEach(function (b) { b.hidden = !si; }); }
    function toast(msg, tipo) { if (window.acryToast) window.acryToast(msg, tipo || 'success'); }

    function pasosIOS() {
        var caja = document.getElementById('pasosIOS');
        if (!caja) {
            caja = document.createElement('div');
            caja.id = 'pasosIOS';
            caja.className = 'ios-install';
            caja.setAttribute('role', 'dialog');
            caja.setAttribute('aria-label', 'Instalar en iPhone');
            caja.innerHTML =
                '<p class="ios-install-title">Instalar Acrylitec</p>' +
                '<ol>' +
                '<li>Toca <i class="bi bi-box-arrow-up" aria-hidden="true"></i> <strong>Compartir</strong> en Safari.</li>' +
                '<li>Elige <strong>Agregar a inicio</strong>.</li>' +
                '<li>Toca <strong>Agregar</strong>.</li>' +
                '</ol>' +
                '<button type="button" class="btn btn-sm w-100">Entendido</button>';
            caja.querySelector('button').addEventListener('click', function () { caja.hidden = true; });
            document.body.appendChild(caja);
        }
        caja.hidden = false;
    }

    window.addEventListener('beforeinstallprompt', function (e) {
        e.preventDefault();  // el aviso sale cuando el usuario pulsa el botón
        aviso = e;
        mostrar(true);
    });

    window.addEventListener('appinstalled', function () {
        aviso = null;
        mostrar(false);
        toast('Acrylitec se instaló como app.');
    });

    function instalar() {
        if (window.toggleSheet) window.toggleSheet(false);
        if (aviso) {
            aviso.prompt();
            aviso.userChoice.finally(function () { aviso = null; mostrar(false); });
        } else if (esIOS) {
            pasosIOS();
        }
    }

    function init() {
        botones().forEach(function (b) { b.addEventListener('click', instalar); });
        if (!instalada && esIOS) mostrar(true);
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
