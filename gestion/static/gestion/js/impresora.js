/* Acrylitec — impresión de tickets
 * La configuración es de cada equipo (localStorage 'acrylitec-impresora').
 * Conexiones:
 *   sistema   → ticket HTML + diálogo de impresión del navegador (cualquier impresora instalada)
 *   bluetooth → Web Bluetooth + ESC/POS (Chrome en Android o computadora)
 *   serial    → Web Serial + ESC/POS (Chrome/Edge en computadora, USB o Bluetooth "COM")
 */
(function () {
    'use strict';

    var CLAVE = 'acrylitec-impresora';
    var PREDETERMINADA = {
        conexion: 'sistema', ancho: 80, copias: 1, auto: false,
        cortar: true, logo: true, codificacion: 'pc850', baudios: 9600, qr_imagen: false,
        bt_id: '', bt_nombre: '', serial_nombre: ''
    };

    // Servicios BLE de las térmicas ESC/POS más comunes (genéricas chinas, Xprinter, Epson, MUNBYN…)
    var SERVICIOS_BT = [
        '000018f0-0000-1000-8000-00805f9b34fb',
        'e7810a71-73ae-499d-8c15-faa9aef0c3f2',
        '49535343-fe7d-4ae5-8fa9-9fafd205e455',
        '0000ff00-0000-1000-8000-00805f9b34fb',
        '0000fee7-0000-1000-8000-00805f9b34fb',
        '0000ae30-0000-1000-8000-00805f9b34fb'
    ];

    var soporta = {
        bluetooth: !!(navigator.bluetooth && navigator.bluetooth.requestDevice),
        serial: !!(navigator.serial && navigator.serial.requestPort)
    };

    // ── Configuración ──
    function config() {
        var c = {};
        try { c = JSON.parse(localStorage.getItem(CLAVE) || '{}') || {}; } catch (e) { c = {}; }
        if (!c.ancho) {
            try { if (localStorage.getItem('acrylitec-ticket-ancho') === '58') c.ancho = 58; } catch (e) {}
        }
        var r = Object.assign({}, PREDETERMINADA, c);
        r.ancho = Number(r.ancho) === 58 ? 58 : 80;
        r.copias = Math.min(3, Math.max(1, parseInt(r.copias, 10) || 1));
        r.baudios = parseInt(r.baudios, 10) || 9600;
        if (r.conexion === 'bluetooth' && !soporta.bluetooth) r.conexion = 'sistema';
        if (r.conexion === 'serial' && !soporta.serial) r.conexion = 'sistema';
        return r;
    }

    function guardar(cambios) {
        var c = Object.assign(config(), cambios || {});
        try {
            localStorage.setItem(CLAVE, JSON.stringify(c));
            localStorage.removeItem('acrylitec-ticket-ancho');
        } catch (e) {}
        return c;
    }

    function aviso(texto, tipo) {
        if (window.acryToast) window.acryToast(texto, tipo || 'info');
        else console.log('[impresora]', texto);
    }

    // ── Texto a bytes (tabla de caracteres de la impresora) ──
    var TABLAS = {
        pc850: { n: 2, mapa: { 'á': 0xA0, 'é': 0x82, 'í': 0xA1, 'ó': 0xA2, 'ú': 0xA3, 'ñ': 0xA4, 'Ñ': 0xA5, 'ü': 0x81, 'Ü': 0x9A,
                               'Á': 0xB5, 'É': 0x90, 'Í': 0xD6, 'Ó': 0xE0, 'Ú': 0xE9, '¡': 0xAD, '¿': 0xA8, '°': 0xF8, '×': 0x9E, '·': 0xFA } },
        pc437: { n: 0, mapa: { 'á': 0xA0, 'é': 0x82, 'í': 0xA1, 'ó': 0xA2, 'ú': 0xA3, 'ñ': 0xA4, 'Ñ': 0xA5, 'ü': 0x81, 'Ü': 0x9A,
                               'É': 0x90, '¡': 0xAD, '¿': 0xA8, '°': 0xF8, '·': 0xFA } },
        ascii: { n: null, mapa: {} }
    };
    var SUSTITUTOS = { '×': 'x', '·': '-', '–': '-', '—': '-', '¡': '', '¿': '', '“': '"', '”': '"', '‘': "'", '’': "'", '…': '...', '✔': '*' };

    function codificar(texto, tabla) {
        var mapa = (TABLAS[tabla] || TABLAS.pc850).mapa;
        var out = [];
        Array.from(String(texto || '')).forEach(function (ch) {
            var code = ch.charCodeAt(0);
            if (code >= 0x20 && code < 0x7F) { out.push(code); return; }
            if (mapa[ch] !== undefined) { out.push(mapa[ch]); return; }
            var simple = SUSTITUTOS[ch] !== undefined ? SUSTITUTOS[ch] : ch.normalize('NFD').replace(/[\u0300-\u036f]/g, '');
            Array.from(simple).forEach(function (c2) {
                var k = c2.charCodeAt(0);
                out.push(k >= 0x20 && k < 0x7F ? k : 0x3F); // '?'
            });
        });
        return out;
    }

    // Largo visible (1 carácter = 1 columna en la impresora)
    function largo(texto, tabla) { return codificar(texto, tabla).length; }

    function envolver(texto, cols) {
        var lineas = [];
        String(texto || '').split(/\r?\n/).forEach(function (parrafo) {
            var actual = '';
            parrafo.split(/\s+/).filter(Boolean).forEach(function (palabra) {
                while (palabra.length > cols) {
                    if (actual) { lineas.push(actual); actual = ''; }
                    lineas.push(palabra.slice(0, cols));
                    palabra = palabra.slice(cols);
                }
                if (!actual) actual = palabra;
                else if ((actual + ' ' + palabra).length <= cols) actual += ' ' + palabra;
                else { lineas.push(actual); actual = palabra; }
            });
            lineas.push(actual);
        });
        return lineas;
    }

    // ── ESC/POS ──
    var ESC = 0x1B, GS = 0x1D, LF = 0x0A;

    // logo / qrImagen: bytes GS v 0 ya listos (opcionales)
    function escpos(ticket, cfg, logo, qrImagen) {
        cfg = Object.assign({}, PREDETERMINADA, cfg || {});
        var tabla = cfg.codificacion;
        var cols = Number(cfg.ancho) === 58 ? 32 : 48;
        var b = [];
        function bytes() { for (var i = 0; i < arguments.length; i++) b.push(arguments[i]); }
        function texto(t) { codificar(t, tabla).forEach(function (x) { b.push(x); }); }
        function linea(t) { texto(t || ''); b.push(LF); }
        function alinear(n) { bytes(ESC, 0x61, n); }        // 0 izq, 1 centro, 2 der
        function negrita(on) { bytes(ESC, 0x45, on ? 1 : 0); }
        function tamano(n) { bytes(GS, 0x21, n); }           // 0x00 normal, 0x01 doble alto, 0x11 doble
        function separador() { linea(new Array(cols + 1).join('-')); }
        function columnas(izq, der) {
            izq = String(izq || ''); der = String(der || '');
            var li = largo(izq, tabla), ld = largo(der, tabla);
            if (li + ld + 1 <= cols) {
                linea(izq + new Array(cols - li - ld + 1).join(' ') + der);
            } else {
                envolver(izq, cols).forEach(function (l) { linea(l); });
                linea(new Array(Math.max(cols - ld, 0) + 1).join(' ') + der);
            }
        }
        function centrado(t) { envolver(t, cols).forEach(function (l) { linea(l); }); }
        // QR nativo de la impresora (GS ( k): modelo 2, corrección M
        function qrNativo(datos, tam) {
            var d = Array.from(new TextEncoder().encode(datos));
            var n = d.length + 3;
            bytes(GS, 0x28, 0x6B, 0x04, 0x00, 0x31, 0x41, 0x32, 0x00);
            bytes(GS, 0x28, 0x6B, 0x03, 0x00, 0x31, 0x43, tam);
            bytes(GS, 0x28, 0x6B, 0x03, 0x00, 0x31, 0x45, 0x31);
            bytes(GS, 0x28, 0x6B, n & 0xFF, (n >> 8) & 0xFF, 0x31, 0x50, 0x30);
            d.forEach(function (x) { b.push(x); });
            bytes(GS, 0x28, 0x6B, 0x03, 0x00, 0x31, 0x51, 0x30);
        }

        var copias = Math.min(3, Math.max(1, parseInt(cfg.copias, 10) || 1));
        for (var copia = 0; copia < copias; copia++) {
            bytes(ESC, 0x40);                                    // inicializar
            if (TABLAS[tabla] && TABLAS[tabla].n !== null) bytes(ESC, 0x74, TABLAS[tabla].n);

            alinear(1);
            if (logo && logo.length) { logo.forEach(function (x) { b.push(x); }); b.push(LF); }
            negrita(true); tamano(0x01); centrado(ticket.nombre); tamano(0); negrita(false);
            if (ticket.lema) centrado(ticket.lema);
            (ticket.negocio || []).forEach(centrado);

            alinear(0);
            separador();
            negrita(true); columnas(ticket.folio, ticket.fecha); negrita(false);
            (ticket.campos || []).forEach(function (c) { columnas(c[0], c[1]); });

            separador();
            (ticket.renglones || []).forEach(function (r) {
                negrita(true); envolver(r.nombre, cols).forEach(function (l) { linea(l); }); negrita(false);
                if (r.detalle) envolver(r.detalle, cols).forEach(function (l) { linea(l); });
                if (r.tec) linea(r.tec);
                columnas(r.cant_precio, r.importe);
            });
            if (!(ticket.renglones || []).length) { alinear(1); linea('Sin productos registrados.'); alinear(0); }

            separador();
            (ticket.totales || []).forEach(function (t) {
                if (t.grande) { negrita(true); tamano(0x01); columnas(t.etq, t.valor); tamano(0); negrita(false); }
                else if (t.fuerte) { negrita(true); columnas(t.etq, t.valor); negrita(false); }
                else columnas(t.etq, t.valor);
            });

            if (ticket.mensaje_final || (ticket.politicas || []).length) {
                separador();
                alinear(1);
                if (ticket.mensaje_final) centrado(ticket.mensaje_final);
                alinear(0);
                (ticket.politicas || []).forEach(function (p) { envolver(p, cols).forEach(function (l) { linea(l); }); });
            }

            if (ticket.qr_url) {
                alinear(1);
                b.push(LF);
                if (qrImagen && qrImagen.length) qrImagen.forEach(function (x) { b.push(x); });
                else qrNativo(ticket.qr_url, cols === 32 ? 5 : 6);
                b.push(LF);
                if (ticket.qr_texto) centrado(ticket.qr_texto);
                alinear(0);
            }

            bytes(LF, LF, LF, LF);
            if (cfg.cortar) bytes(GS, 0x56, 0x42, 0x00);         // avanzar y cortar
        }
        return new Uint8Array(b);
    }

    // Logo a 1 bit para GS v 0
    function logoRaster(url, anchoPx, nitido) {
        return new Promise(function (resolve, reject) {
            var img = new Image();
            img.onload = function () {
                var w = anchoPx - (anchoPx % 8);
                var h = Math.max(1, Math.round(img.naturalHeight * w / img.naturalWidth));
                var cv = document.createElement('canvas');
                cv.width = w; cv.height = h;
                var cx = cv.getContext('2d');
                cx.fillStyle = '#fff'; cx.fillRect(0, 0, w, h);
                if (nitido) cx.imageSmoothingEnabled = false;   // QR: sin suavizado
                cx.drawImage(img, 0, 0, w, h);
                var d = cx.getImageData(0, 0, w, h).data;
                var bw = w / 8;
                var out = new Uint8Array(8 + bw * h);
                out.set([GS, 0x76, 0x30, 0x00, bw & 0xFF, (bw >> 8) & 0xFF, h & 0xFF, (h >> 8) & 0xFF]);
                for (var y = 0; y < h; y++) {
                    for (var x = 0; x < w; x++) {
                        var i = (y * w + x) * 4;
                        var lum = 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2];
                        if (lum < 200) out[8 + y * bw + (x >> 3)] |= (0x80 >> (x & 7));
                    }
                }
                resolve(Array.from(out));
            };
            img.onerror = reject;
            img.src = url;
        });
    }

    function pausa(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

    // ── Bluetooth ──
    var dispositivoBT = null;

    function elegirBluetooth() {
        return navigator.bluetooth.requestDevice({ acceptAllDevices: true, optionalServices: SERVICIOS_BT })
            .then(function (dev) {
                dispositivoBT = dev;
                guardar({ bt_id: dev.id, bt_nombre: dev.name || 'Impresora Bluetooth' });
                return dev;
            });
    }

    function dispositivoBluetooth(puedePedir) {
        if (dispositivoBT) return Promise.resolve(dispositivoBT);
        var c = config();
        var buscar = (navigator.bluetooth.getDevices && c.bt_id)
            ? navigator.bluetooth.getDevices().then(function (lista) {
                return lista.find(function (d) { return d.id === c.bt_id; }) || null;
            })
            : Promise.resolve(null);
        return buscar.then(function (dev) {
            if (dev) return (dispositivoBT = dev);
            if (puedePedir) return elegirBluetooth();
            var e = new Error('Sin impresora Bluetooth vinculada'); e.name = 'SinImpresora'; throw e;
        });
    }

    function caracteristicaEscritura(dev) {
        var conectar = dev.gatt.connected ? Promise.resolve(dev.gatt) : dev.gatt.connect();
        return conectar.then(function (server) { return server.getPrimaryServices(); })
            .then(function (servicios) {
                var i = 0;
                function siguiente() {
                    if (i >= servicios.length) { var e = new Error('La impresora no acepta datos'); e.name = 'SinEscritura'; throw e; }
                    return servicios[i++].getCharacteristics().then(function (chars) {
                        var ch = chars.find(function (c) { return c.properties.write || c.properties.writeWithoutResponse; });
                        return ch || siguiente();
                    });
                }
                return siguiente();
            });
    }

    function enviarBluetooth(dev, datos) {
        return caracteristicaEscritura(dev).then(function (ch) {
            var sinRespuesta = ch.properties.writeWithoutResponse && ch.writeValueWithoutResponse;
            var i = 0;
            function bloque() {
                if (i >= datos.length) return Promise.resolve();
                var parte = datos.slice(i, i + 180);
                i += 180;
                var p = sinRespuesta ? ch.writeValueWithoutResponse(parte) : ch.writeValue(parte);
                return p.then(function () { return pausa(sinRespuesta ? 30 : 5); }).then(bloque);
            }
            return bloque();
        });
    }

    function olvidarBluetooth() {
        var dev = dispositivoBT;
        dispositivoBT = null;
        guardar({ bt_id: '', bt_nombre: '' });
        if (dev && dev.gatt && dev.gatt.connected) dev.gatt.disconnect();
        if (dev && dev.forget) return dev.forget().catch(function () {});
        return Promise.resolve();
    }

    // ── USB / Serial ──
    function nombrePuerto(p) {
        var info = p.getInfo ? p.getInfo() : {};
        if (info.usbVendorId) {
            var hex = function (n) { return ('0000' + n.toString(16).toUpperCase()).slice(-4); };
            return 'USB ' + hex(info.usbVendorId) + ':' + hex(info.usbProductId || 0);
        }
        return 'Puerto serial (Bluetooth o COM)';
    }

    function elegirSerial() {
        return navigator.serial.requestPort().then(function (p) {
            guardar({ serial_nombre: nombrePuerto(p) });
            return p;
        });
    }

    function puertoSerial(puedePedir) {
        return navigator.serial.getPorts().then(function (lista) {
            if (lista.length) return lista[0];
            if (puedePedir) return elegirSerial();
            var e = new Error('Sin puerto vinculado'); e.name = 'SinImpresora'; throw e;
        });
    }

    function enviarSerial(puerto, datos) {
        return puerto.open({ baudRate: config().baudios }).then(function () {
            var w = puerto.writable.getWriter();
            return w.write(datos).then(function () { return w.close(); }, function (e) { w.releaseLock(); throw e; });
        }).then(function () { return puerto.close(); }, function (e) {
            return puerto.close().catch(function () {}).then(function () { throw e; });
        });
    }

    function olvidarSerial() {
        guardar({ serial_nombre: '' });
        return navigator.serial.getPorts().then(function (lista) {
            return Promise.all(lista.map(function (p) { return p.forget ? p.forget() : null; }));
        }).catch(function () {});
    }

    // ── Imprimir ──
    function mensajeError(e, c) {
        var n = e && e.name;
        if (n === 'NotFoundError') return 'No se eligió ninguna impresora.';
        if (n === 'SinImpresora') return 'Este equipo no tiene impresora vinculada. Ve a Configuración → Impresora.';
        if (n === 'SinEscritura') return 'La impresora no aceptó la conexión. Revisa que sea una térmica ESC/POS.';
        if (n === 'InvalidStateError') return 'El puerto está ocupado por otro programa. Ciérralo y vuelve a intentar.';
        if (n === 'NetworkError' || n === 'SecurityError') {
            return c.conexion === 'bluetooth'
                ? 'No se pudo conectar con la impresora Bluetooth. Enciéndela, acércala y vuelve a intentar.'
                : 'No se pudo abrir el puerto de la impresora.';
        }
        return 'No se pudo imprimir el ticket. Intenta de nuevo.';
    }

    // Ticket HTML en un iframe oculto: imprime sin abrir pestaña (sirve para la impresión automática)
    function imprimirEnIframe(url) {
        var previo = document.getElementById('acry-ticket-iframe');
        if (previo) previo.remove();
        var f = document.createElement('iframe');
        f.id = 'acry-ticket-iframe';
        f.setAttribute('aria-hidden', 'true');
        f.style.cssText = 'position:fixed;width:0;height:0;border:0;right:0;bottom:0;visibility:hidden;';
        f.src = url;
        document.body.appendChild(f);
    }

    function imprimirDirecto(urlJson, c, puedePedir) {
        var destino = c.conexion === 'bluetooth' ? dispositivoBluetooth(puedePedir) : puertoSerial(puedePedir);
        return destino.then(function (dest) {
            aviso('Imprimiendo ticket…', 'info');
            return fetch(urlJson, { credentials: 'same-origin', headers: { 'Accept': 'application/json' } })
                .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
                .then(function (data) {
                    if (!data.ok) throw new Error('Sin datos');
                    var logo = (c.logo && data.ticket.logo_url)
                        ? logoRaster(data.ticket.logo_url, c.ancho === 58 ? 192 : 256).catch(function () { return null; })
                        : Promise.resolve(null);
                    var qr = (c.qr_imagen && data.ticket.qr_img)
                        ? logoRaster(data.ticket.qr_img, c.ancho === 58 ? 200 : 248, true).catch(function () { return null; })
                        : Promise.resolve(null);
                    return Promise.all([logo, qr]).then(function (r) {
                        var datos = escpos(data.ticket, c, r[0], r[1]);
                        return c.conexion === 'bluetooth' ? enviarBluetooth(dest, datos) : enviarSerial(dest, datos);
                    });
                });
        }).then(function () {
            aviso('Ticket enviado a la impresora.', 'success');
        }).catch(function (e) {
            console.error('[impresora]', e);
            aviso(mensajeError(e, c), 'error');
        });
    }

    // Cualquier ticket con el formato de _ticket_datos(): HTML para la impresora del
    // sistema y JSON para Bluetooth/USB. `query` son filtros extra (ej. el periodo).
    function imprimirTicket(urlHtml, urlJson, query, opciones) {
        opciones = opciones || {};
        var c = config();
        var extra = query ? '&' + query : '';
        if (c.conexion === 'sistema') {
            var url = urlHtml + '?ancho=' + c.ancho + '&copias=' + c.copias + extra;
            if (opciones.automatico) imprimirEnIframe(url + '&en_marco=1');
            else window.open(url, '_blank');
            return Promise.resolve();
        }
        return imprimirDirecto(urlJson + (query ? '?' + query : ''), c, !opciones.automatico);
    }

    function imprimirVenta(id, opciones) {
        var base = '/ventas/' + encodeURIComponent(id) + '/ticket';
        return imprimirTicket(base + '/', base + '.json', '', opciones);
    }

    function imprimirPrueba() {
        var c = config();
        var base = '/ajustes/ticket/muestra/';
        if (c.conexion === 'sistema') {
            window.open(base + '?ancho=' + c.ancho + '&copias=1', '_blank');
            return Promise.resolve();
        }
        return imprimirDirecto(base + '?formato=json', Object.assign({}, c, { copias: 1 }), true);
    }

    window.AcryImpresora = {
        config: config,
        guardar: guardar,
        soporta: soporta,
        escpos: escpos,
        codificar: codificar,
        imprimirVenta: imprimirVenta,
        imprimirTicket: imprimirTicket,
        imprimirPrueba: imprimirPrueba,
        elegirBluetooth: elegirBluetooth,
        olvidarBluetooth: olvidarBluetooth,
        elegirSerial: elegirSerial,
        olvidarSerial: olvidarSerial
    };
})();
