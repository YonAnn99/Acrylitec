from django.urls import path, re_path
from django.conf import settings
from . import views, views_catalogo, views_laser, views_ml

urlpatterns = [
    # ── Dashboard ───────────────────────────────────────────
    path('', views.login_view, name='home'),
    path('dashboard/', views.dashboard, name='dashboard'),

    # ── Inventario (Productos con precio fijo) ───────────────
    path('inventario/', views.inventario_productos, name='inventario_productos'),
    path('inventario/<int:pk>/stock/', views.editar_stock_producto, name='editar_stock_producto'),

    # ── Materiales (mantener por compatibilidad) ────────────
    path('materiales/', views.lista_materiales, name='lista_materiales'),
    path('materiales/nuevo/', views.crear_material, name='crear_material'),
    path('materiales/eliminar/<int:id>/', views.eliminar_material, name='eliminar_material'),

    # ── Clientes ────────────────────────────────────────────
    path('clientes/', views.lista_clientes, name='lista_clientes'),
    path('clientes/nuevo/', views.crear_cliente, name='crear_cliente'),
    path('clientes/<int:pk>/eliminar/', views.eliminar_cliente, name='eliminar_cliente'),
    path('clientes/<int:pk>/editar/', views.editar_cliente, name='editar_cliente'),

    # ── Productos ───────────────────────────────────────────
    path('productos/', views.lista_productos, name='lista_productos'),
    path('productos/nuevo/', views.crear_producto, name='crear_producto'),
    path('productos/<int:pk>/editar/', views.editar_producto, name='editar_producto'),
    path('productos/<int:pk>/eliminar/', views.eliminar_producto, name='eliminar_producto'),
    path('api/productos/crear-rapido/', views.crear_producto_rapido, name='crear_producto_rapido'),

    # ── Ventas ──────────────────────────────────────────────
    path('ventas/', views.lista_ventas, name='lista_ventas'),
    path('ventas/<int:pk>/', views.detalle_venta, name='detalle_venta'),
    path('ventas/<int:pk>/estatus/', views.actualizar_estatus_venta, name='actualizar_estatus_venta'),
    path('ventas/<int:pk>/abono/', views.actualizar_abono_venta, name='actualizar_abono_venta'),
    path('ventas/<int:pk>/editar/', views.editar_venta, name='editar_venta'),
    path('ventas/<int:pk>/ticket/', views.ticket_venta, name='ticket_venta'),
    path('ventas/<int:pk>/ticket.json', views.ticket_venta_json, name='ticket_venta_json'),
    path('ajustes/impresora/', views.configuracion_impresora, name='configuracion_impresora'),
    path('ajustes/ticket/', views.configuracion_ticket, name='configuracion_ticket'),
    path('ajustes/ticket/muestra/', views.ticket_muestra, name='ticket_muestra'),
    path('pedido/<str:token>/', views.pedido_publico, name='pedido_publico'),
    path('pedidos/nuevo/', views.nuevo_pedido, name='nuevo_pedido'),
    path('pantalla-taller/', views.pantalla_pendientes, name='pantalla_pendientes'),

    # ── Configuración de Precios ────────────────────────────
    path('configuracion/', views.configuracion_precios, name='configuracion_precios'),

    # ── Usuarios (solo administrador) ───────────────────────
    path('usuarios/', views.lista_usuarios, name='lista_usuarios'),
    path('usuarios/nuevo/', views.crear_usuario, name='crear_usuario'),
    path('usuarios/<int:pk>/editar/', views.editar_usuario, name='editar_usuario'),
    path('usuarios/<int:pk>/contrasena/', views.restablecer_contrasena, name='restablecer_contrasena'),
    path('usuarios/<int:pk>/eliminar/', views.eliminar_usuario, name='eliminar_usuario'),

    # ── AJAX ────────────────────────────────────────────────
    path('ajax/crear-cliente/', views.crear_cliente_ajax, name='crear_cliente_ajax'),


    # ── App instalable (PWA) ────────────────────────────────
    path('manifest.webmanifest', views.manifest, name='manifest'),
    path('sw.js', views.service_worker, name='service_worker'),
    path('offline/', views.offline, name='offline'),

    # ── Catálogo en línea ───────────────────────────────────
    # ── Mercado Libre ───────────────────────────────────────
    path('productos/mercado-libre/', views_ml.lista_precios_ml, name='lista_precios_ml'),
    path('pedidos/mercado-libre/', views_ml.paquete_ml, name='paquete_ml'),
    path('pedidos/mercado-libre/<int:pk>/editar/', views_ml.editar_paquete_ml, name='editar_paquete_ml'),
    path('ventas/<int:pk>/envio/', views_ml.cambiar_envio, name='cambiar_envio'),
    path('ventas/mercado-libre/reporte/', views_ml.exportar_ml, name='exportar_ml'),

    # ── Control Láser (producción interna) ──────────────────
    path('laser/', views_laser.laser_registro, name='laser_registro'),
    path('laser/registrar/', views_laser.laser_registrar, name='laser_registrar'),
    path('laser/historial/', views_laser.laser_historial, name='laser_historial'),
    path('laser/<int:pk>/editar/', views_laser.laser_editar, name='laser_editar'),
    path('laser/<int:pk>/eliminar/', views_laser.laser_eliminar, name='laser_eliminar'),
    path('laser/ajustes/', views_laser.laser_ajustes, name='laser_ajustes'),
    path('laser/reporte/', views_laser.laser_reporte, name='laser_reporte'),
    path('laser/reporte/ticket/', views_laser.laser_ticket, name='laser_ticket'),
    path('laser/reporte/ticket.json', views_laser.laser_ticket_json, name='laser_ticket_json'),

    path('ajustes/catalogo/', views_catalogo.catalogo_admin, name='catalogo_admin'),
    path('ajustes/catalogo/estado/', views_catalogo.catalogo_estado, name='catalogo_estado'),
    path('ajustes/catalogo/producto/<int:pk>/', views_catalogo.catalogo_producto_guardar, name='catalogo_producto_guardar'),
    path('ajustes/catalogo/qr.<str:formato>', views_catalogo.catalogo_qr, name='catalogo_qr'),
    path('catalogo/', views_catalogo.catalogo_raiz, name='catalogo_raiz'),
    path('catalogo/<slug:slug>/', views_catalogo.catalogo_publico, name='catalogo_publico'),
    path('catalogo/<slug:slug>/imprimir/', views_catalogo.catalogo_imprimir, name='catalogo_imprimir'),
    path('catalogo/<slug:slug>/evento/', views_catalogo.catalogo_evento, name='catalogo_evento'),

    # ── LOGIN ────────────────────────────────────────────────
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('sin-permiso/', views.sin_permiso, name='sin_permiso'),
]



# ── Media (fotos de productos) ──────────────────────────────
# Se sirven también en producción (antes solo con DEBUG y en Railway no se veían).
# Busca primero en MEDIA_ROOT (volume de Railway) y luego en la carpeta media/
# del repositorio, donde están las fotos subidas antes de tener volume.
urlpatterns += [
    re_path(r'^media/(?P<path>.*)$', views.servir_media, name='servir_media'),
]