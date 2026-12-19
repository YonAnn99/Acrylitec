# CLAUDE.md

Contexto del proyecto **Acrylitec** para Claude Code.

## Qué es

Sistema web interno de un taller de acrílico y corte láser: clientes, productos (con stock los de precio fijo), materiales, ventas/pedidos con varios renglones, descuento e IVA, abonos y forma de pago, estatus de producción, pantalla para el taller y dashboard financiero. Interfaz, código y comentarios en **español**.

## Antes de tocar código

- **Producción = `origin/main`** (GitHub `YonAnn99/Acrylitec`). Railway despliega automáticamente cada push a `main`. Otra persona también sube cambios: haz `git fetch` y compara antes de analizar o editar (`git rev-list --left-right --count main...origin/main`).
- El rediseño visual (tema, modo oscuro, dock móvil) está descrito en `.agents/CONTEXT.md`; CSS en `gestion/static/gestion/css/main.css`.

## Stack

| Capa | Tecnología |
|---|---|
| Backend | Django 6.0.3, proyecto `core`, app única `gestion` |
| Python | venv local 3.14 (usa siempre `venv\Scripts\python`); Railway usa Railpack con Python 3.13 |
| BD | SQLite local (`db.sqlite3`, no versionada) si no hay `DATABASE_URL`; PostgreSQL en Railway |
| Estáticos | WhiteNoise con `WHITENOISE_USE_FINDERS=True` (no depende de `collectstatic`) |
| Frontend | Plantillas Django + CDN (Bootstrap 5.3, Bootstrap Icons, jQuery, Select2, Chart.js) + `main.css`, `motion.js`, `morph-tabs.js`. Sin build. |

## Correr en local (Windows)

```powershell
# requiere un archivo .env (no versionado) con:  SECRET_KEY=<cualquier clave de desarrollo>
.\venv\Scripts\python manage.py migrate
.\venv\Scripts\python manage.py runserver     # http://127.0.0.1:8000/login/
.\venv\Scripts\python manage.py test gestion  # pruebas de ventas, permisos, usuarios y login
```

## Configuración (`core/settings.py`)

- `SECRET_KEY` obligatoria (variable de entorno; en local, `.env` vía python-dotenv).
- `DEBUG` se apaga si existe `RAILWAY_ENVIRONMENT_NAME`; se puede forzar con `DJANGO_DEBUG`.
- `ALLOWED_HOSTS` / `CSRF_TRUSTED_ORIGINS` incluyen `acrylitec.up.railway.app`.
- `TIME_ZONE='America/Mexico_City'`; usa `timezone.localdate()`, no `datetime.date.today()`.
- Fotos: `MEDIA_ROOT` sale de la variable `MEDIA_ROOT` (en Railway `/data/media`, dentro del volume montado en `/data`). `/media/` lo sirve `servir_media` en `views.py`: busca primero en `MEDIA_ROOT` y luego en `media/` del repositorio, donde quedaron las fotos subidas antes del volume.
- **App instalable (PWA)**: `/manifest.webmanifest`, `/sw.js` y `/offline/` son vistas públicas en `views.py`; el service worker es la plantilla `gestion/sw.js` y lo registra `static/gestion/js/pwa.js` (también el botón "Instalar app"). Las páginas nunca se guardan en caché; los estáticos propios van primero a la red. Si cambias `sw.js`, sube `VERSION`. Íconos en `static/gestion/img/pwa/`.
- Context processor `gestion.context_processors.rol` → `es_admin` y `puede` en todas las plantillas. Úsalos en lugar de revisar grupos en la plantilla.

## Modelos (`gestion/models.py`)

PK explícita `id_<nombre>`; las FK también se llaman `id_...` (son objetos, no enteros).

- **Clientes**, **Materiales** (descripcion, largo, ancho, stock; ya no se eligen en el POS y su stock no se descuenta automáticamente).
- **Productos**: nombre, detalle, `precio_fijo` opcional, porcentaje_utilidad, `foto` (ruta en CharField), `stock_actual`/`stock_minimo` (se descuentan al vender si tiene precio fijo).
- **FotoProducto**: galería de hasta 6 fotos por producto (`related_name='fotos'`, por `orden`). La primera es la principal y se copia en `Productos.foto`, que es la que usa el resto del sistema. En el formulario del producto cada foto pasa por un recorte cuadrado (Cropper.js, `static/gestion/js/fotos-producto.js`) y se guarda con `_guardar_galeria()` (campo `galeria` en JSON + `fotos_nuevas`); sin JavaScript se usa el campo `foto` de siempre. En el catálogo la ficha muestra todas en carrusel.
- **TabuladorCostos** (espesor_mm → factor_costo), **ConfiguracionPrecios** (singleton, `tarifa_laser_minuto`).
- **Ventas**: estatus `cotizacion|en_produccion|pagada|terminado|entregada` (orden en `ESTATUS_ORDEN`; "pendiente" se eliminó en la migración 0015 y esas ventas pasaron a cotización; las nuevas empiezan en cotización; `ESTATUS_COBRADO` = pagada, terminado, entregada; en la página pública del QR el cliente solo ve En producción → Listo para recoger → Entregado), `monto_abonado`, `descuento_porcentaje`, `incluye_iva` (16 %), `forma_pago`, `atendio`, `creado_en`. Total con `_total_venta()` en `views.py`.
- **DetalleVenta**: renglones (producto, cantidad, medidas, espesor, minutos láser, subtotal). `id_producto` es **CASCADE**: por eso no se permite borrar un producto que ya tiene ventas.
- **Cotizaciones**: modelo antiguo de 1 pieza, solo para ventas viejas.
- **PermisoSistema**: sin tabla (`managed=False`); solo declara los permisos extra que el admin le da a un cajero (`ver_dashboard`, `configurar_precios`, `editar_productos`, `eliminar_productos`, `eliminar_clientes`, `eliminar_materiales`).

## Reglas de negocio

- El POS (`venta_directa.html` → `nuevo_pedido`) manda el subtotal de cada renglón. Puede venir del cálculo por medidas, del precio fijo o del **precio manual** del cajero (función intencional); el servidor solo exige que no sea negativo.
- `nuevo_pedido` y `editar_venta` usan `_guardar_pedido()`: valida estatus, descuento 0–100 %, cantidad ≥ 1, abono entre 0 y el total, y stock; todo en `transaction.atomic()` (todo o nada).
- **Editar venta** (`/ventas/<pk>/editar/`, botón en el detalle): abre el mismo POS con el pedido cargado. Solo si no está `entregada` (`_venta_editable()`). Al guardar devuelve al inventario los renglones anteriores, los reemplaza por los nuevos y descuenta otra vez; `atendio` y `creado_en` no cambian.
- **Ticket**: el del detalle (pantalla, "Imprimir hoja" y WhatsApp) y el térmico (`/ventas/<pk>/ticket/?ancho=80|58`, plantilla `ticket_termico.html`, botón "Imprimir ticket") muestran medidas y espesor, **nunca m² ni minutos de láser** (datos internos). `?sin_imprimir=1` evita que se abra solo el diálogo de impresión.
- **Configuración** (solo admin, `/ajustes/impresora/` y `/ajustes/ticket/`): el ticket se configura en `ConfiguracionTicket` (singleton: datos del negocio, textos, qué se muestra) y `_ticket_datos()` lo arma igual para la plantilla térmica, el JSON (`/ventas/<pk>/ticket.json`) y la tarjeta del detalle. La impresora es **por equipo** (`localStorage` `acrylitec-impresora`), la maneja `static/gestion/js/impresora.js` (`AcryImpresora`, cargado en el `<head>`): impresora del sistema (diálogo), Bluetooth directo (Web Bluetooth) o USB/Serial (Web Serial) con ESC/POS propio; opción de imprimir solo al confirmar en el POS (`?imprimir=1` en el detalle). `ticket_venta` y `ticket_muestra` permiten iframe del mismo origen.
- **QR del ticket** (`ConfiguracionTicket.qr_tipo`: ninguno, whatsapp, enlace, pedido o **estatus**; con "estatus", `qr_<estatus>` dice qué QR lleva cada estatus de la venta y `_qr_tipo_para()` lo resuelve; textos en `qr_texto_<destino>`): `_qr_url()` arma el enlace y `_qr_imagen()` lo convierte en PNG con `segno`. En ESC/POS se usa el QR nativo de la impresora o, opcionalmente, la imagen. Con el tipo "pedido" cada venta recibe un `token_publico` secreto y `/pedido/<token>/` es **pública** (sin sesión, noindex): muestra estatus, entrega, productos y saldo, **nunca** el nombre, teléfono ni dirección del cliente.
- **Catálogo en línea** (`views_catalogo.py`; panel solo admin en `/ajustes/catalogo/`, página **pública** `/catalogo/<slug>/`): modelos `ConfiguracionCatalogo` (singleton, `activo`, slug, marca, WhatsApp —vacío usa el del ticket—, plantilla del mensaje), `ProductoCatalogo` (OneToOne con `Productos`: publicado, destacado, `precio_catalogo`, etiqueta, categoría, medidas, variantes), `CategoriaCatalogo` (con `foto` para los círculos de categoría en celular; sin foto usa la del primer producto), `VarianteCatalogo` (colores y espesores generales; el espesor suma `ajuste_precio`), servicio de **corte y grabado láser** (`mostrar_laser`, `laser_titulo`, `laser_texto`: tarjeta al final, junto a "¿Necesitas otra medida?", y formulario que cotiza por WhatsApp) y `aviso_anticipo` (sale bajo la fabricación estimada) y `EventoCatalogo` (vistas, agregados, envíos y medidas para los KPIs; no cuenta usuarios con sesión y tiene tope por sesión). El carrito vive en `localStorage` y el pedido se manda a `wa.me`: **no crea ventas ni toca el inventario ni el POS**. Precio al cliente: `precio_catalogo` o `precio_fijo`; sin precio fijo, "Desde" o "a cotizar" (no suman al subtotal). Nunca exponer costo, utilidad ni stock en lo público.
- Las cotizaciones vencidas **no** se borran al abrir `/ventas/`: `python manage.py limpiar_cotizaciones [--dias 15] [--simular]`.

## Roles

- **Administrador**: `is_superuser` o grupo `Administrador` (`es_admin()`). Tiene todos los permisos y es el único que entra al módulo **Usuarios** (`/usuarios/`): crea, edita, desactiva o elimina usuarios, les da rol y permisos extra, y genera o restablece contraseñas (se muestran una sola vez; nunca van en el código).
- **Cajero/operador**: cualquier otro usuario. Vende, crea y **edita clientes**, crea productos (con stock inicial), ve inventario y materiales. Lo demás solo con permisos extra de `PermisoSistema`.
- `puede(user, 'codename')` en `views.py` = admin o tiene el permiso; en plantillas, `{% if puede.codename %}` (context processor `rol`).
- **Regla:** toda vista nueva lleva `@login_required`; si muestra dinero/reportes o cambia precios, además `@requiere_permiso('<codename>')` (o `@user_passes_test(es_admin, login_url='/sin-permiso/')` si es solo del admin).

## Convenciones

- Español en código, mensajes e interfaz; separadores `# ── Sección ──`.
- Vistas basadas en funciones; plantillas extienden `gestion/base.html` (que ya muestra `messages`).
- Dinero con `Decimal`; convierte entradas con `_decimal()` / `_entero()` de `views.py`.
- AJAX responde `JsonResponse({'ok': bool, ...})`; errores inesperados van al log (`logger.exception`), al usuario un mensaje genérico.
- Los archivos usan finales de línea CRLF.
