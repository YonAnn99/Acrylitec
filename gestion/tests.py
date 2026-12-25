import json
from decimal import Decimal

from django.contrib.auth.models import Group, Permission, User
from django.test import TestCase
from django.urls import reverse

from .models import (
    CategoriaCatalogo, Clientes, FotoProducto, ConfiguracionCatalogo, ConfiguracionTicket, DetalleVenta, EventoCatalogo,
    MaquinaLaser, PiezaLaser, ProductoCatalogo, Productos, RegistroLaser, TarifaLaser,
    VarianteCatalogo, Ventas,
)


class NuevoPedidoTests(TestCase):
    def setUp(self):
        self.fijo = Productos.objects.create(nombre='Llavero', precio_fijo=Decimal('50.00'),
                                             stock_actual=10, stock_minimo=2)
        self.sin_stock = Productos.objects.create(nombre='Trofeo', precio_fijo=Decimal('300.00'),
                                                  stock_actual=0)
        self.medida = Productos.objects.create(nombre='Letrero')
        self.client.force_login(User.objects.create_user('cajero', password='x'))

    def _post(self, **payload):
        payload.setdefault('estatus', 'en_produccion')
        return self.client.post(reverse('nuevo_pedido'), data=json.dumps(payload),
                                content_type='application/json').json()

    def test_venta_normal_descuenta_stock(self):
        data = self._post(carrito=[{'producto_id': self.fijo.pk, 'cantidad': 3, 'subtotal': 150}],
                          monto_abonado='150')
        self.assertTrue(data['ok'], data)
        self.fijo.refresh_from_db()
        self.assertEqual(self.fijo.stock_actual, 7)
        venta = Ventas.objects.get(pk=data['venta_id'])
        self.assertEqual(venta.monto_abonado, Decimal('150.00'))

    def test_sin_stock_no_deja_venta_a_medias(self):
        data = self._post(carrito=[
            {'producto_id': self.fijo.pk, 'cantidad': 5, 'subtotal': 250},
            {'producto_id': self.sin_stock.pk, 'cantidad': 1, 'subtotal': 300},
        ])
        self.assertFalse(data['ok'])
        self.assertIn('Stock insuficiente', data['error'])
        self.assertEqual(Ventas.objects.count(), 0)
        self.fijo.refresh_from_db()
        self.assertEqual(self.fijo.stock_actual, 10)

    def test_rechaza_datos_invalidos(self):
        renglon = {'producto_id': self.medida.pk, 'cantidad': 1, 'subtotal': 100}
        casos = [
            dict(estatus='regalada', carrito=[renglon]),
            dict(descuento_porcentaje=150, carrito=[renglon]),
            dict(carrito=[dict(renglon, subtotal=-500)]),
            dict(carrito=[dict(renglon, cantidad=0)]),
            dict(monto_abonado='-10', carrito=[renglon]),
            dict(monto_abonado='5000', carrito=[renglon]),
            dict(carrito=[]),
        ]
        for caso in casos:
            self.assertFalse(self._post(**caso)['ok'], caso)
        self.assertEqual(Ventas.objects.count(), 0)

    def test_precio_manual_se_respeta(self):
        data = self._post(carrito=[{'producto_id': self.medida.pk, 'cantidad': 2, 'subtotal': '199.90'}])
        self.assertTrue(data['ok'], data)
        self.assertEqual(DetalleVenta.objects.get().subtotal, Decimal('199.90'))

    def test_abono_con_centavos_de_mas_se_ajusta_al_total(self):
        data = self._post(carrito=[{'producto_id': self.medida.pk, 'cantidad': 1, 'subtotal': 100}],
                          incluye_iva=True, monto_abonado='116.004')
        self.assertTrue(data['ok'], data)
        self.assertEqual(Ventas.objects.get().monto_abonado, Decimal('116.00'))


class PermisosTests(TestCase):
    def setUp(self):
        self.producto = Productos.objects.create(nombre='Llavero')
        self.client.force_login(User.objects.create_user('cajero', password='x'))

    def test_cajero_no_entra_a_vistas_de_admin(self):
        urls = [reverse('dashboard'), reverse('configuracion_precios'),
                reverse('editar_producto', args=[self.producto.pk]),
                reverse('eliminar_producto', args=[self.producto.pk])]
        for url in urls:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 302, url)
            self.assertTrue(resp.url.startswith('/sin-permiso/'), url)

    def test_cajero_puede_vender_y_crear_productos(self):
        self.assertEqual(self.client.get(reverse('nuevo_pedido')).status_code, 200)
        self.assertEqual(self.client.get(reverse('crear_producto')).status_code, 200)
        resp = self.client.get(reverse('lista_ventas'))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, 'Ingresos totales')


class LoginTests(TestCase):
    def test_mensaje_solo_al_fallar(self):
        self.assertNotContains(self.client.get(reverse('login')), 'incorrectos')
        resp = self.client.post(reverse('login'), {'username': 'nadie', 'password': 'mal'})
        self.assertContains(resp, 'Usuario o contraseña incorrectos.')
        self.assertContains(resp, 'value="nadie"')  # el usuario se conserva al fallar

    def test_entrar_con_correo_y_recordar(self):
        User.objects.create_user('diego', email='Diego@Taller.mx', password='Clave-segura-1')
        resp = self.client.post(reverse('login'), {'username': 'diego@taller.mx', 'password': 'Clave-segura-1', 'recordar': '1'})
        self.assertRedirects(resp, reverse('lista_ventas'), fetch_redirect_response=False)
        self.assertFalse(self.client.session.get_expire_at_browser_close())
        self.client.logout()
        # Sin "Recordar sesión" la sesión termina al cerrar el navegador
        self.client.post(reverse('login'), {'username': 'diego', 'password': 'Clave-segura-1'})
        self.assertTrue(self.client.session.get_expire_at_browser_close())

    def test_correo_repetido_no_entra(self):
        User.objects.create_user('a1', email='mismo@x.mx', password='Clave-segura-1')
        User.objects.create_user('a2', email='mismo@x.mx', password='Clave-segura-1')
        resp = self.client.post(reverse('login'), {'username': 'mismo@x.mx', 'password': 'Clave-segura-1'})
        self.assertContains(resp, 'Usuario o contraseña incorrectos.')


class EliminarProductoTests(TestCase):
    def test_no_borra_producto_con_ventas(self):
        self.client.force_login(User.objects.create_superuser('admin', password='x'))
        producto = Productos.objects.create(nombre='Letrero')
        venta = Ventas.objects.create()
        DetalleVenta.objects.create(id_venta=venta, id_producto=producto, largo_pza=1,
                                    ancho_pza=1, espesor_mm=3, subtotal=Decimal('10'))
        self.client.post(reverse('eliminar_producto', args=[producto.pk]))
        self.assertTrue(Productos.objects.filter(pk=producto.pk).exists())
        self.assertEqual(DetalleVenta.objects.count(), 1)


class ListaVentasTests(TestCase):
    def test_abrir_ventas_no_borra_cotizaciones(self):
        self.client.force_login(User.objects.create_user('cajero', password='x'))
        venta = Ventas.objects.create(estatus='cotizacion')
        Ventas.objects.filter(pk=venta.pk).update(fecha_venta='2020-01-01')
        self.client.get(reverse('lista_ventas'))
        self.assertTrue(Ventas.objects.filter(pk=venta.pk).exists())


class MediaTests(TestCase):
    def test_busca_en_volume_y_luego_en_repo(self):
        import os
        import tempfile
        from django.conf import settings
        from django.test import override_settings

        with tempfile.TemporaryDirectory() as volume:
            os.makedirs(os.path.join(volume, 'productos'))
            with open(os.path.join(volume, 'productos', 'nueva.jpg'), 'wb') as f:
                f.write(b'\xff\xd8foto')
            en_repo = next(n for n in os.listdir(settings.BASE_DIR / 'media' / 'productos')
                           if n.endswith('.jpg'))
            with override_settings(MEDIA_ROOT=volume):
                for url, esperado in [('/media/productos/nueva.jpg', 200),
                                      (f'/media/productos/{en_repo}', 200),
                                      ('/media/productos/no-existe.jpg', 404)]:
                    resp = self.client.get(url)
                    self.assertEqual(resp.status_code, esperado, url)
                    resp.close()  # en Windows el archivo queda abierto si no se cierra


class CrearProductoStockTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_user('cajero', password='x'))

    def test_guarda_stock_al_crear(self):
        self.client.post(reverse('crear_producto'), {'nombre': 'Llavero', 'precio_fijo': '50',
                                                    'porcentaje_utilidad': '40',
                                                    'stock_actual': '10', 'stock_minimo': '2'})
        producto = Productos.objects.get(nombre='Llavero')
        self.assertEqual((producto.stock_actual, producto.stock_minimo), (10, 2))

    def test_rechaza_stock_negativo_y_conserva_lo_escrito(self):
        resp = self.client.post(reverse('crear_producto'), {'nombre': 'Llavero', 'stock_actual': '-1'})
        self.assertFalse(Productos.objects.exists())
        self.assertContains(resp, 'value="Llavero"')


class EditarClienteTests(TestCase):
    def test_cajero_edita_cliente(self):
        self.client.force_login(User.objects.create_user('cajero', password='x'))
        cliente = Clientes.objects.create(nombre='Ana', telefono='111')
        resp = self.client.post(reverse('editar_cliente', args=[cliente.pk]),
                                {'nombre': 'Ana López', 'telefono': '222', 'email': '', 'direccion': ''})
        self.assertRedirects(resp, reverse('lista_clientes'))
        cliente.refresh_from_db()
        self.assertEqual((cliente.nombre, cliente.telefono), ('Ana López', '222'))


class PermisosExtraTests(TestCase):
    def setUp(self):
        self.cajero = User.objects.create_user('cajero', password='x')
        self.client.force_login(self.cajero)
        self.cliente = Clientes.objects.create(nombre='Ana')

    def test_sin_permiso_no_elimina_clientes_ni_ve_dashboard(self):
        for url in [reverse('dashboard'), reverse('eliminar_cliente', args=[self.cliente.pk])]:
            resp = self.client.get(url)
            self.assertTrue(resp.url.startswith('/sin-permiso/'), url)

    def test_con_permiso_si_puede(self):
        self.cajero.user_permissions.add(Permission.objects.get(codename='eliminar_clientes'))
        self.client.post(reverse('eliminar_cliente', args=[self.cliente.pk]))
        self.assertFalse(Clientes.objects.exists())
        # Los demás permisos siguen cerrados
        self.assertTrue(self.client.get(reverse('dashboard')).url.startswith('/sin-permiso/'))


class UsuariosTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user('jefe', password='x')
        self.admin.groups.add(Group.objects.create(name='Administrador'))
        self.client.force_login(self.admin)

    def test_cajero_no_entra_a_usuarios(self):
        self.client.force_login(User.objects.create_user('cajero', password='x'))
        for url in [reverse('lista_usuarios'), reverse('crear_usuario')]:
            self.assertTrue(self.client.get(url).url.startswith('/sin-permiso/'), url)

    def test_crea_usuario_con_contrasena_generada_y_puede_entrar(self):
        resp = self.client.post(reverse('crear_usuario'), {
            'username': 'maria', 'first_name': 'María', 'rol': 'cajero', 'activo': 'on',
            'password': '', 'permisos': ['ver_dashboard', 'no_existe'],
        })
        contrasena = resp.context['contrasena']
        self.assertEqual(len(contrasena), 12)
        maria = User.objects.get(username='maria')
        self.assertNotEqual(maria.password, contrasena)  # guardada con hash
        self.assertEqual([p.codename for p in maria.user_permissions.all()], ['ver_dashboard'])
        self.client.logout()
        resp = self.client.post(reverse('login'), {'username': 'maria', 'password': contrasena})
        self.assertRedirects(resp, reverse('dashboard'))

    def test_contrasena_escrita_debe_ser_segura(self):
        self.client.post(reverse('crear_usuario'), {'username': 'maria', 'first_name': 'María', 'rol': 'cajero',
                                                   'activo': 'on', 'password': '123'})
        self.assertFalse(User.objects.filter(username='maria').exists())

    def test_usuario_repetido(self):
        self.client.post(reverse('crear_usuario'), {'username': 'JEFE', 'first_name': 'Otro', 'rol': 'cajero', 'activo': 'on'})
        self.assertEqual(User.objects.count(), 1)

    def test_nombre_obligatorio(self):
        self.client.post(reverse('crear_usuario'), {'username': 'maria', 'rol': 'cajero', 'activo': 'on'})
        self.assertFalse(User.objects.filter(username='maria').exists())

    def test_no_se_elimina_ni_se_quita_admin_a_si_mismo(self):
        self.client.post(reverse('eliminar_usuario', args=[self.admin.pk]))
        self.assertTrue(User.objects.filter(pk=self.admin.pk).exists())
        self.client.post(reverse('editar_usuario', args=[self.admin.pk]),
                         {'username': 'jefe', 'first_name': 'Jefe', 'rol': 'cajero', 'activo': 'on'})
        self.assertTrue(self.admin.groups.filter(name='Administrador').exists())

    def test_restablecer_contrasena(self):
        cajero = User.objects.create_user('cajero', password='vieja-123-xyz')
        resp = self.client.post(reverse('restablecer_contrasena', args=[cajero.pk]), {'password': ''})
        cajero.refresh_from_db()
        self.assertTrue(cajero.check_password(resp.context['contrasena']))
        self.assertFalse(cajero.check_password('vieja-123-xyz'))


class EditarVentaTests(TestCase):
    def setUp(self):
        self.vendedor = User.objects.create_user('vendedor', password='x')
        self.client.force_login(self.vendedor)
        self.fijo = Productos.objects.create(nombre='Llavero', precio_fijo=Decimal('50.00'), stock_actual=10)
        self.medida = Productos.objects.create(nombre='Letrero')
        data = self._post(reverse('nuevo_pedido'),
                          carrito=[{'producto_id': self.fijo.pk, 'cantidad': 4, 'subtotal': 200}],
                          monto_abonado='100')
        self.venta = Ventas.objects.get(pk=data['venta_id'])

    def _post(self, url, **payload):
        payload.setdefault('estatus', 'en_produccion')
        return self.client.post(url, data=json.dumps(payload), content_type='application/json').json()

    def test_editar_reemplaza_renglones_y_ajusta_stock(self):
        self.fijo.refresh_from_db()
        self.assertEqual(self.fijo.stock_actual, 6)
        # Otro usuario edita: "Atendió" no cambia
        self.client.force_login(User.objects.create_user('otro', password='x'))
        data = self._post(reverse('editar_venta', args=[self.venta.pk]), estatus='en_produccion',
                          monto_abonado='150', carrito=[
                              {'producto_id': self.fijo.pk, 'cantidad': 1, 'subtotal': 50},
                              {'producto_id': self.medida.pk, 'cantidad': 1, 'subtotal': 120},
                          ])
        self.assertTrue(data['ok'], data)
        self.assertEqual(data['venta_id'], self.venta.pk)
        self.fijo.refresh_from_db()
        self.assertEqual(self.fijo.stock_actual, 9)  # devolvió 4 y descontó 1
        self.venta.refresh_from_db()
        self.assertEqual(self.venta.detalles.count(), 2)
        self.assertEqual(self.venta.estatus, 'en_produccion')
        self.assertEqual(self.venta.monto_abonado, Decimal('150.00'))
        self.assertEqual(self.venta.atendio, self.vendedor)
        self.assertEqual(Ventas.objects.count(), 1)

    def test_puede_usar_el_stock_que_ya_tenia_la_venta(self):
        # Hay 6 libres + 4 de esta venta = 10
        data = self._post(reverse('editar_venta', args=[self.venta.pk]),
                          carrito=[{'producto_id': self.fijo.pk, 'cantidad': 10, 'subtotal': 500}])
        self.assertTrue(data['ok'], data)
        self.fijo.refresh_from_db()
        self.assertEqual(self.fijo.stock_actual, 0)

    def test_error_no_cambia_nada(self):
        data = self._post(reverse('editar_venta', args=[self.venta.pk]),
                          carrito=[{'producto_id': self.fijo.pk, 'cantidad': 11, 'subtotal': 550}])
        self.assertFalse(data['ok'])
        self.fijo.refresh_from_db()
        self.assertEqual(self.fijo.stock_actual, 6)
        self.assertEqual(self.venta.detalles.get().cantidad, 4)

    def test_entregada_no_se_edita(self):
        Ventas.objects.filter(pk=self.venta.pk).update(estatus='entregada')
        resp = self.client.get(reverse('editar_venta', args=[self.venta.pk]))
        self.assertRedirects(resp, reverse('detalle_venta', args=[self.venta.pk]))
        data = self._post(reverse('editar_venta', args=[self.venta.pk]),
                          carrito=[{'producto_id': self.fijo.pk, 'cantidad': 1, 'subtotal': 50}])
        self.assertFalse(data['ok'])
        self.assertNotContains(self.client.get(reverse('detalle_venta', args=[self.venta.pk])), 'Editar venta')

    def test_pos_abre_con_el_pedido_cargado(self):
        resp = self.client.get(reverse('editar_venta', args=[self.venta.pk]))
        self.assertContains(resp, 'Editar venta VTA-')
        self.assertContains(resp, 'id="pedido-inicial"')
        self.assertContains(resp, 'data-stock-actual="10"')  # 6 libres + 4 de esta venta


class PWATests(TestCase):
    def test_manifest_publico(self):
        resp = self.client.get('/manifest.webmanifest')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/manifest+json')
        datos = resp.json()
        self.assertEqual(datos['display'], 'standalone')
        self.assertEqual({i['sizes'] for i in datos['icons']}, {'192x192', '512x512'})

    def test_service_worker_desde_la_raiz(self):
        resp = self.client.get('/sw.js')
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp['Content-Type'].startswith('application/javascript'))
        self.assertIn('no-cache', resp['Cache-Control'])
        self.assertContains(resp, "OFFLINE_URL = '/offline/'")

    def test_offline_publico(self):
        self.assertContains(self.client.get('/offline/'), 'Sin conexión')

    def test_paginas_enlazan_manifest(self):
        self.assertContains(self.client.get(reverse('login')), 'rel="manifest"')
        self.client.force_login(User.objects.create_user('cajero', password='x'))
        resp = self.client.get(reverse('lista_ventas'))
        self.assertContains(resp, 'rel="manifest"')
        self.assertContains(resp, 'data-instalar-app')


class TicketTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_user('cajero', password='x', first_name='Ana'))
        producto = Productos.objects.create(nombre='Letrero')
        self.venta = Ventas.objects.create(monto_abonado=Decimal('100'))
        DetalleVenta.objects.create(id_venta=self.venta, id_producto=producto, cantidad=1,
                                    largo_pza=20, ancho_pza=10, espesor_mm=3, minutos_lazer=15,
                                    subtotal=Decimal('250'))

    def test_detalle_sin_m2_ni_minutos(self):
        resp = self.client.get(reverse('detalle_venta', args=[self.venta.pk]))
        self.assertContains(resp, '20 × 10 cm')
        self.assertNotContains(resp, 'm²')
        self.assertNotContains(resp, 'min láser')
        self.assertContains(resp, 'Imprimir ticket')
        self.assertContains(resp, 'Imprimir hoja')

    def test_ticket_termico(self):
        url = reverse('ticket_venta', args=[self.venta.pk])
        resp = self.client.get(url)
        self.assertContains(resp, f'VTA-{self.venta.pk:04d}')
        self.assertContains(resp, '$250.00')
        self.assertContains(resp, 'size: 80mm auto')
        self.assertContains(resp, 'window.print()')
        self.assertNotContains(resp, 'm²')
        self.assertContains(self.client.get(url + '?ancho=58'), 'size: 58mm auto')
        self.assertContains(self.client.get(url + '?ancho=999'), 'size: 80mm auto')
        self.assertContains(resp, 'if ("1" === \'1\')')
        self.assertContains(self.client.get(url + '?sin_imprimir=1'), 'if ("" === \'1\')')

    def test_ticket_exige_sesion(self):
        self.client.logout()
        resp = self.client.get(reverse('ticket_venta', args=[self.venta.pk]))
        self.assertEqual(resp.status_code, 302)


class ConfiguracionTicketTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('jefe', password='x', first_name='Jefa')
        self.cajero = User.objects.create_user('caja', password='x', first_name='Luis')
        producto = Productos.objects.create(nombre='Letrero', detalle='Con grabado')
        self.venta = Ventas.objects.create(monto_abonado=Decimal('100'), atendio=self.cajero)
        DetalleVenta.objects.create(id_venta=self.venta, id_producto=producto, cantidad=2,
                                    largo_pza=20, ancho_pza=10, espesor_mm=3, minutos_lazer=15,
                                    subtotal=Decimal('250'))

    def _datos_post(self, **cambios):
        datos = {'nombre_negocio': 'Acrylitec', 'lema': 'Corte láser', 'mensaje_final': 'Gracias',
                 'politicas': 'Sin devoluciones', 'direccion': 'Calle 1'}
        for nombre in ['mostrar_logo', 'mostrar_cliente', 'mostrar_tel_cliente', 'mostrar_estatus',
                       'mostrar_entrega', 'mostrar_detalle_producto', 'mostrar_medidas', 'mostrar_espesor',
                       'mostrar_precio_unitario', 'mostrar_abono_saldo', 'mostrar_forma_pago']:
            datos[nombre] = 'on'   # mostrar_atendio no se manda → apagado
        datos.update(cambios)
        return datos

    def test_solo_admin(self):
        self.client.force_login(self.cajero)
        for nombre in ['configuracion_ticket', 'configuracion_impresora', 'ticket_muestra']:
            self.assertEqual(self.client.get(reverse(nombre)).status_code, 302)
        self.client.force_login(self.admin)
        for nombre in ['configuracion_ticket', 'configuracion_impresora']:
            self.assertEqual(self.client.get(reverse(nombre)).status_code, 200)

    def test_guardar_aplica_a_los_tickets(self):
        self.client.force_login(self.admin)
        resp = self.client.post(reverse('configuracion_ticket'), self._datos_post())
        self.assertRedirects(resp, reverse('configuracion_ticket'))
        cfg = ConfiguracionTicket.get_config()
        self.assertFalse(cfg.mostrar_atendio)
        self.assertEqual(cfg.direccion, 'Calle 1')

        termico = self.client.get(reverse('ticket_venta', args=[self.venta.pk])).content.decode()
        self.assertIn('Calle 1', termico)
        self.assertIn('Sin devoluciones', termico)
        self.assertNotIn('Atendió', termico)

        detalle = self.client.get(reverse('detalle_venta', args=[self.venta.pk])).content.decode()
        self.assertIn('Calle 1', detalle)
        self.assertNotIn('>Atendió<', detalle)

        datos = self.client.get(reverse('ticket_venta_json', args=[self.venta.pk])).json()['ticket']
        self.assertIn('Calle 1', datos['negocio'])
        self.assertNotIn('Atendió', [c[0] for c in datos['campos']])
        self.assertEqual(datos['renglones'][0]['cant_precio'], '2 × $125.00')

    def test_nombre_obligatorio(self):
        self.client.force_login(self.admin)
        resp = self.client.post(reverse('configuracion_ticket'), self._datos_post(nombre_negocio=''))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(ConfiguracionTicket.get_config().nombre_negocio, 'Acrylitec')

    def test_muestra_sin_ventas(self):
        Ventas.objects.all().delete()
        self.client.force_login(self.admin)
        resp = self.client.get(reverse('ticket_muestra') + '?vista_previa=1')
        self.assertContains(resp, 'Cliente de ejemplo')
        self.assertNotContains(resp, 'class="barra"')
        datos = self.client.get(reverse('ticket_muestra') + '?formato=json').json()
        self.assertTrue(datos['ok'])

    def test_json_exige_sesion_y_oculta_datos_internos(self):
        url = reverse('ticket_venta_json', args=[self.venta.pk])
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.cajero)
        texto = self.client.get(url).content.decode()
        self.assertNotIn('m²', texto)
        self.assertNotIn('minutos', texto)
        self.assertNotIn('15 min', texto)
        self.assertIn('20 \\u00d7 10 cm', texto)


class TicketQRTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('jefe', password='x', first_name='Jefa')
        cliente = Clientes.objects.create(nombre='Cliente Secreto', telefono='5599998888')
        producto = Productos.objects.create(nombre='Letrero')
        self.venta = Ventas.objects.create(id_cliente=cliente, monto_abonado=Decimal('100'), estatus='en_produccion')
        DetalleVenta.objects.create(id_venta=self.venta, id_producto=producto, cantidad=1,
                                    largo_pza=20, ancho_pza=10, espesor_mm=3, subtotal=Decimal('250'))
        self.client.force_login(self.admin)

    def _guardar(self, **datos):
        base = {'nombre_negocio': 'Acrylitec', 'qr_tipo': 'ninguno'}
        base.update(datos)
        return self.client.post(reverse('configuracion_ticket'), base)

    def _json(self):
        return self.client.get(reverse('ticket_venta_json', args=[self.venta.pk])).json()['ticket']

    def test_sin_qr_por_defecto(self):
        self.assertEqual(self._json()['qr_url'], '')
        self.assertNotContains(self.client.get(reverse('ticket_venta', args=[self.venta.pk])), 'Código QR')

    def test_qr_whatsapp(self):
        self.assertRedirects(self._guardar(qr_tipo='whatsapp', whatsapp='55 1234 5678'), reverse('configuracion_ticket'))
        datos = self._json()
        self.assertTrue(datos['qr_url'].startswith('https://wa.me/525512345678?text='))
        self.assertIn(f'VTA-{self.venta.pk:04d}', datos['qr_url'].replace('%20', ' '))
        self.assertTrue(datos['qr_img'].startswith('data:image/png;base64,'))
        self.assertContains(self.client.get(reverse('ticket_venta', args=[self.venta.pk])), 'data:image/png;base64,')
        self.assertContains(self.client.get(reverse('detalle_venta', args=[self.venta.pk])), 'data:image/png;base64,')

    def test_qr_whatsapp_sin_numero_no_guarda(self):
        resp = self._guardar(qr_tipo='whatsapp')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(ConfiguracionTicket.get_config().qr_tipo, 'ninguno')

    def test_qr_enlace(self):
        self._guardar(qr_tipo='enlace', qr_enlace='www.instagram.com/acrylitec', qr_texto_enlace='Síguenos')
        cfg = ConfiguracionTicket.get_config()
        self.assertEqual(cfg.qr_enlace, 'https://www.instagram.com/acrylitec')
        datos = self._json()
        self.assertEqual(datos['qr_url'], 'https://www.instagram.com/acrylitec')
        self.assertEqual(datos['qr_texto'], 'Síguenos')

    def test_qr_enlace_peligroso_rechazado(self):
        resp = self._guardar(qr_tipo='enlace', qr_enlace='javascript:alert(1)')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(ConfiguracionTicket.get_config().qr_tipo, 'ninguno')

    def test_qr_estado_del_pedido(self):
        self._guardar(qr_tipo='pedido')
        datos = self._json()
        self.venta.refresh_from_db()
        token = self.venta.token_publico
        self.assertGreaterEqual(len(token), 16)
        self.assertTrue(datos['qr_url'].endswith(reverse('pedido_publico', args=[token])))
        # El token no cambia en la siguiente impresión
        self._json()
        self.venta.refresh_from_db()
        self.assertEqual(self.venta.token_publico, token)

        # Página pública: sin sesión, sin teléfono ni nombre del cliente
        self.client.logout()
        resp = self.client.get(reverse('pedido_publico', args=[token]))
        self.assertContains(resp, f'VTA-{self.venta.pk:04d}')
        self.assertContains(resp, 'En producción')
        self.assertContains(resp, '20 × 10 cm')
        self.assertNotContains(resp, '5599998888')
        self.assertNotContains(resp, 'Cliente Secreto')
        self.assertEqual(resp['X-Robots-Tag'], 'noindex, nofollow')
        self.assertEqual(self.client.get(reverse('pedido_publico', args=['x' * 22])).status_code, 404)
        self.assertEqual(self.client.get(reverse('pedido_publico', args=['corto'])).status_code, 404)

    def test_muestra_con_qr(self):
        self._guardar(qr_tipo='pedido')
        datos = self.client.get(reverse('ticket_muestra') + '?formato=json').json()['ticket']
        self.assertIn('/pedido/ejemplo/', datos['qr_url'])
        self.venta.refresh_from_db()
        self.assertEqual(self.venta.token_publico, '')

    # ── QR según el estatus de la venta ──
    def _qr_con_estatus(self, estatus):
        self.venta.estatus = estatus
        self.venta.save(update_fields=['estatus'])
        return self._json()

    def test_qr_segun_estatus(self):
        resp = self._guardar(qr_tipo='estatus', whatsapp='55 1234 5678', qr_enlace='g.page/acrylitec/review',
                             qr_cotizacion='whatsapp', qr_terminado='pedido', qr_en_produccion='pedido',
                             qr_pagada='pedido', qr_entregada='enlace', qr_texto_enlace='Déjanos tu reseña')
        self.assertRedirects(resp, reverse('configuracion_ticket'))

        for estatus in ('cotizacion',):
            datos = self._qr_con_estatus(estatus)
            self.assertTrue(datos['qr_url'].startswith('https://wa.me/525512345678'), estatus)
            self.assertEqual(datos['qr_texto'], 'Escríbenos por WhatsApp')
        self.venta.refresh_from_db()
        self.assertEqual(self.venta.token_publico, '')

        datos = self._qr_con_estatus('entregada')
        self.assertEqual(datos['qr_url'], 'https://g.page/acrylitec/review')
        self.assertEqual(datos['qr_texto'], 'Déjanos tu reseña')
        self.venta.refresh_from_db()
        self.assertEqual(self.venta.token_publico, '')

        for estatus in ('en_produccion', 'pagada', 'terminado'):
            datos = self._qr_con_estatus(estatus)
            self.venta.refresh_from_db()
            self.assertTrue(datos['qr_url'].endswith(reverse('pedido_publico', args=[self.venta.token_publico])), estatus)
            self.assertEqual(datos['qr_texto'], 'Consulta el estado de tu pedido')

    def test_qr_segun_estatus_valida_lo_que_se_usa(self):
        # Entregada usa enlace y no hay enlace → no se guarda
        resp = self._guardar(qr_tipo='estatus', whatsapp='5512345678', qr_cotizacion='whatsapp',
                             qr_terminado='pedido', qr_en_produccion='pedido', qr_pagada='pedido',
                             qr_entregada='enlace')
        self.assertContains(resp, 'Entregada')
        self.assertEqual(ConfiguracionTicket.get_config().qr_tipo, 'ninguno')
        # Cotización usa WhatsApp y no hay número → no se guarda
        resp = self._guardar(qr_tipo='estatus', qr_enlace='www.acrylitec.mx', qr_cotizacion='whatsapp',
                             qr_terminado='pedido', qr_en_produccion='pedido', qr_pagada='pedido',
                             qr_entregada='enlace')
        self.assertContains(resp, 'Cotización')
        self.assertEqual(ConfiguracionTicket.get_config().qr_tipo, 'ninguno')
        # Si nadie usa WhatsApp ni enlace, no se piden
        resp = self._guardar(qr_tipo='estatus', qr_cotizacion='ninguno', qr_terminado='pedido',
                             qr_en_produccion='pedido', qr_pagada='pedido', qr_entregada='ninguno')
        self.assertRedirects(resp, reverse('configuracion_ticket'))
        self.assertEqual(self._qr_con_estatus('entregada')['qr_url'], '')

    def test_vista_previa_por_estatus(self):
        self._guardar(qr_tipo='estatus', whatsapp='5512345678', qr_enlace='www.acrylitec.mx',
                      qr_cotizacion='whatsapp', qr_terminado='pedido', qr_en_produccion='pedido',
                      qr_pagada='pedido', qr_entregada='enlace')
        url = reverse('ticket_muestra') + '?formato=json&estatus='
        self.assertEqual(self.client.get(url + 'entregada').json()['ticket']['qr_url'], 'https://www.acrylitec.mx')
        self.assertIn('wa.me', self.client.get(url + 'cotizacion').json()['ticket']['qr_url'])
        self.assertIn('/pedido/ejemplo/', self.client.get(url + 'basura').json()['ticket']['qr_url'])


class EstatusTests(TestCase):
    """Estatus: sin "Pendiente", con "Terminado" entre Pagada y Entregada."""
    def setUp(self):
        self.client.force_login(User.objects.create_superuser('jefe', password='x', first_name='Jefa'))
        self.producto = Productos.objects.create(nombre='Letrero')

    def _venta(self, estatus='cotizacion'):
        venta = Ventas.objects.create(estatus=estatus, monto_abonado=Decimal('0'))
        DetalleVenta.objects.create(id_venta=venta, id_producto=self.producto, cantidad=1, largo_pza=20,
                                    ancho_pza=10, espesor_mm=3, subtotal=Decimal('100'))
        return venta

    def test_estatus_disponibles(self):
        claves = [c for c, _ in Ventas.ESTATUS_CHOICES]
        self.assertEqual(claves, ['cotizacion', 'en_produccion', 'pagada', 'terminado', 'entregada'])
        self.assertEqual(Ventas._meta.get_field('estatus').default, 'cotizacion')

    def test_venta_nueva_sin_estatus_es_cotizacion(self):
        data = self.client.post(reverse('nuevo_pedido'), data=json.dumps(
            {'carrito': [{'producto_id': self.producto.pk, 'cantidad': 1, 'subtotal': 100}]}),
            content_type='application/json').json()
        self.assertTrue(data['ok'], data)
        self.assertEqual(Ventas.objects.get(pk=data['venta_id']).estatus, 'cotizacion')

    def test_actualizar_estatus(self):
        venta = self._venta('pagada')
        self.client.post(reverse('actualizar_estatus_venta', args=[venta.pk]), {'estatus': 'terminado'})
        venta.refresh_from_db()
        self.assertEqual(venta.estatus, 'terminado')
        self.client.post(reverse('actualizar_estatus_venta', args=[venta.pk]), {'estatus': 'pendiente'})
        venta.refresh_from_db()
        self.assertEqual(venta.estatus, 'terminado')

    def test_migracion_pendiente_a_cotizacion(self):
        from importlib import import_module
        from django.apps import apps
        migracion = import_module('gestion.migrations.0015_estatus_terminado')
        venta = self._venta('en_produccion')
        Ventas.objects.filter(pk=venta.pk).update(estatus='pendiente')
        migracion.pendiente_a_cotizacion(apps, None)
        venta.refresh_from_db()
        self.assertEqual(venta.estatus, 'cotizacion')

    def test_terminado_en_listas_y_detalle(self):
        venta = self._venta('terminado')
        self.assertContains(self.client.get(reverse('detalle_venta', args=[venta.pk])), 'tag-terminado')
        resp = self.client.get(reverse('lista_ventas'))
        self.assertContains(resp, 'data-tab="terminado"')
        self.assertNotContains(resp, 'data-tab="pendiente"')
        self.assertEqual(resp.context['resumen']['terminadas'], 1)

    def _pagina_publica(self, estatus):
        venta = self._venta(estatus)
        venta.token_publico = f'token-de-prueba-{estatus}-1234567890'
        venta.save(update_fields=['token_publico'])
        self.client.logout()
        resp = self.client.get(reverse('pedido_publico', args=[venta.token_publico]))
        return resp, resp.context['pasos']

    def test_pagina_publica_tres_pasos(self):
        casos = {'en_produccion': 0, 'pagada': 0, 'terminado': 1, 'entregada': 2}
        for estatus, actual in casos.items():
            resp, pasos = self._pagina_publica(estatus)
            self.assertEqual([p['nombre'] for p in pasos], ['En producción', 'Listo para recoger', 'Entregado'])
            self.assertEqual([i for i, p in enumerate(pasos) if p['actual']], [actual], estatus)
            self.assertNotContains(resp, 'Pagada')
            self.assertNotContains(resp, 'aún no entra a producción')
            self.client.force_login(User.objects.get(username='jefe'))

    def test_pagina_publica_cotizacion(self):
        resp, pasos = self._pagina_publica('cotizacion')
        self.assertFalse(any(p['hecho'] for p in pasos))
        self.assertContains(resp, 'Tu pedido aún no entra a producción.')
        self.assertNotContains(resp, 'Cotización')


class CatalogoTests(TestCase):
    """Catálogo en línea: panel solo admin, página pública, precios, eventos y QR."""
    def setUp(self):
        self.admin = User.objects.create_superuser('jefe', password='x', first_name='Jefa')
        self.client.force_login(self.admin)
        self.cfg = ConfiguracionCatalogo.get_config()
        self.cfg.activo = True
        self.cfg.whatsapp = '55 1234 5678'
        self.cfg.save()
        self.fijo = Productos.objects.create(nombre='Exhibidor con tapa', precio_fijo=Decimal('450'), stock_actual=7,
                                             porcentaje_utilidad=40)
        self.medida = Productos.objects.create(nombre='Placa a la medida')
        self.oculto = Productos.objects.create(nombre='Producto secreto', precio_fijo=Decimal('99'))
        ProductoCatalogo.objects.create(producto=self.fijo, publicado=True, destacado=True, medidas='20 × 20 × 25 cm')
        ProductoCatalogo.objects.create(producto=self.medida, publicado=True)
        ProductoCatalogo.objects.create(producto=self.oculto, publicado=False)
        self.url = reverse('catalogo_publico', args=['acrylitec'])

    def _guardar(self, producto, **datos):
        return self.client.post(reverse('catalogo_producto_guardar', args=[producto.pk]),
                                data=json.dumps(datos), content_type='application/json')

    def _publico(self):
        self.client.logout()
        return self.client.get(self.url)

    def test_datos_iniciales_de_la_migracion(self):
        self.assertTrue(CategoriaCatalogo.objects.filter(nombre='Exhibidores').exists())
        self.assertEqual(VarianteCatalogo.objects.filter(tipo='espesor').count(), 3)
        self.assertTrue(VarianteCatalogo.objects.filter(tipo='color', nombre='Blanco opal').exists())

    def test_panel_solo_admin(self):
        self.assertEqual(self.client.get(reverse('catalogo_admin')).status_code, 200)
        self.client.force_login(User.objects.create_user('cajero', password='x'))
        resp = self.client.get(reverse('catalogo_admin'))
        self.assertRedirects(resp, '/sin-permiso/?next=' + reverse('catalogo_admin'), fetch_redirect_response=False)
        self.assertEqual(self._guardar(self.fijo, publicado=False).status_code, 302)

    def test_publico_solo_publicados_y_sin_datos_internos(self):
        resp = self._publico()
        self.assertEqual(resp.status_code, 200)
        nombres = [p['nombre'] for p in resp.context['productos']]
        self.assertEqual(nombres, ['Exhibidor con tapa', 'Placa a la medida'])  # destacado primero
        self.assertNotContains(resp, 'Producto secreto')
        datos = resp.context['productos'][0]
        for interno in ('stock_actual', 'porcentaje_utilidad', 'precio_fijo'):
            self.assertNotIn(interno, datos)
        self.assertIn('csrftoken', resp.cookies)

    def test_precios(self):
        datos = {p['nombre']: p for p in self._publico().context['productos']}
        self.assertEqual((datos['Exhibidor con tapa']['precio'], datos['Exhibidor con tapa']['modo']), ('450.00', 'fijo'))
        self.assertEqual((datos['Placa a la medida']['precio'], datos['Placa a la medida']['modo']), (None, 'cotizar'))
        self.client.force_login(self.admin)
        self.assertTrue(self._guardar(self.fijo, precio_catalogo='399.5').json()['ok'])
        j = self._guardar(self.medida, precio_catalogo='380').json()
        self.assertEqual((j['precio'], j['modo']), ('380.00', 'desde'))
        datos = {p['nombre']: p for p in self._publico().context['productos']}
        self.assertEqual(datos['Exhibidor con tapa']['precio'], '399.50')
        self.assertEqual(datos['Placa a la medida']['modo'], 'desde')
        self.fijo.refresh_from_db()
        self.assertEqual(self.fijo.precio_fijo, Decimal('450'))  # el POS no cambia

    def test_guardar_valida(self):
        self.assertEqual(self._guardar(self.fijo, precio_catalogo='-5').status_code, 400)
        self.assertEqual(self._guardar(self.fijo, precio_catalogo='abc').status_code, 400)
        self.assertEqual(self._guardar(self.fijo, etiqueta='gratis').status_code, 400)
        self.assertEqual(self._guardar(self.fijo, variantes=[999999]).status_code, 400)
        self.assertEqual(self._guardar(self.fijo, categoria=999999).status_code, 400)
        color = VarianteCatalogo.objects.get(tipo='color', nombre='Negro brillante')
        espesor = VarianteCatalogo.objects.get(tipo='espesor', nombre='6 mm')
        espesor.ajuste_precio = Decimal('80')
        espesor.save()
        cat = CategoriaCatalogo.objects.get(nombre='Exhibidores')
        j = self._guardar(self.oculto, publicado=True, destacado=True, etiqueta='nuevo', categoria=cat.pk,
                          sku='EXH-01', variantes=[color.pk, espesor.pk]).json()
        self.assertTrue(j['ok'] and j['publicado'] and j['destacado'])
        datos = {p['nombre']: p for p in self._publico().context['productos']}
        secreto = datos['Producto secreto']
        self.assertEqual(secreto['etiqueta'], 'Nuevo')
        self.assertEqual(secreto['colores'], [{'id': color.pk, 'nombre': 'Negro brillante'}])
        self.assertEqual(secreto['espesores'], [{'id': espesor.pk, 'nombre': '6 mm', 'ajuste': '80.00'}])
        self.assertEqual(secreto['categoria_nombre'], 'Exhibidores')

    def test_producto_nuevo_crea_ficha(self):
        nuevo = Productos.objects.create(nombre='Llavero')
        self.assertTrue(self._guardar(nuevo, publicado=True).json()['ok'])
        self.assertTrue(ProductoCatalogo.objects.get(producto=nuevo).publicado)

    def test_inactivo_muestra_mantenimiento(self):
        self.client.post(reverse('catalogo_estado'), {'activo': '0'})
        self.assertFalse(ConfiguracionCatalogo.get_config().activo)
        resp = self.client.get(self.url + '?vista_previa=1')  # el admin sí lo ve
        self.assertTemplateUsed(resp, 'gestion/catalogo_publico.html')
        resp = self._publico()
        self.assertTemplateUsed(resp, 'gestion/catalogo_mantenimiento.html')
        self.assertNotContains(resp, 'Exhibidor con tapa')
        self.assertEqual(resp['X-Robots-Tag'], 'noindex, nofollow')

    def test_slug_equivocado_y_raiz(self):
        self.assertEqual(self.client.get(reverse('catalogo_publico', args=['otro'])).status_code, 404)
        self.assertRedirects(self.client.get(reverse('catalogo_raiz')), self.url)

    def test_vistas_una_por_sesion_y_no_en_vista_previa(self):
        self.client.get(self.url + '?vista_previa=1')
        self.assertEqual(EventoCatalogo.objects.filter(tipo='vista').count(), 0)
        self.client.logout()
        self.client.get(self.url)
        self.client.get(self.url)
        self.assertEqual(EventoCatalogo.objects.filter(tipo='vista').count(), 1)

    def _evento(self, **datos):
        return self.client.post(reverse('catalogo_evento', args=['acrylitec']), data=json.dumps(datos),
                                content_type='application/json')

    def test_eventos_y_kpis(self):
        self.client.logout()
        self.client.get(self.url)
        self.assertTrue(self._evento(tipo='agregar', producto=self.fijo.pk).json()['ok'])
        self._evento(tipo='agregar', producto=self.fijo.pk)
        self._evento(tipo='agregar', producto=self.medida.pk)
        self.assertEqual(self._evento(tipo='agregar', producto=self.oculto.pk).status_code, 400)
        self.assertEqual(self._evento(tipo='vista').status_code, 400)
        self.assertEqual(self._evento(tipo='borrar').status_code, 400)
        self._evento(tipo='envio')
        self._evento(tipo='medida')
        self.client.force_login(self.admin)
        kpis = self.client.get(reverse('catalogo_admin')).context['kpis']
        self.assertEqual((kpis['vistas'], kpis['envios'], kpis['medidas']), (1, 1, 1))
        self.assertEqual(kpis['top'], [{'nombre': 'Exhibidor con tapa', 'n': 2}, {'nombre': 'Placa a la medida', 'n': 1}])

    def test_tope_de_eventos_por_sesion(self):
        from . import views_catalogo
        self.client.logout()
        for _ in range(views_catalogo.TOPE_EVENTOS_SESION + 5):
            self._evento(tipo='envio')
        self.assertEqual(EventoCatalogo.objects.count(), views_catalogo.TOPE_EVENTOS_SESION)

    def test_eventos_con_catalogo_apagado(self):
        self.cfg.activo = False
        self.cfg.save()
        self.assertEqual(self._evento(tipo='envio').status_code, 404)
        self.assertEqual(EventoCatalogo.objects.count(), 0)

    def test_qr_descargable(self):
        for formato, tipo in (('png', 'image/png'), ('svg', 'image/svg+xml')):
            resp = self.client.get(reverse('catalogo_qr', args=[formato]))
            self.assertEqual(resp['Content-Type'], tipo)
            self.assertIn('attachment', resp['Content-Disposition'])
        self.assertEqual(self.client.get(reverse('catalogo_qr', args=['exe'])).status_code, 404)

    def _personalizar(self, **cambios):
        datos = {'accion': 'personalizar', 'titulo': 'Catálogo Acrylitec', 'slug': 'acrylitec', 'acento': 'dorado',
                 'whatsapp': '5512345678', 'plantilla_mensaje': 'Hola {lista_productos}'}
        datos.update(cambios)
        return self.client.post(reverse('catalogo_admin'), datos)

    def test_personalizar_whatsapp(self):
        self._personalizar(whatsapp='123')
        self.assertEqual(ConfiguracionCatalogo.get_config().whatsapp, '55 1234 5678')  # no se guardó
        self._personalizar(whatsapp='')
        ticket = ConfiguracionTicket.get_config()
        ticket.whatsapp = '5598765432'
        ticket.save()
        self.assertEqual(self._publico().context['whatsapp'], '525598765432')
        self.client.force_login(self.admin)
        self._personalizar(whatsapp='+52 55 1111 2222', slug='Mi Catálogo')
        cfg = ConfiguracionCatalogo.get_config()
        self.assertEqual(cfg.slug, 'mi-catalogo')
        self.assertEqual(self.client.get(reverse('catalogo_publico', args=['mi-catalogo'])).context['whatsapp'], '525511112222')

    def test_personalizar_plantilla_requiere_lista(self):
        self._personalizar(plantilla_mensaje='Hola sin lista')
        self.assertIn('{lista_productos}', ConfiguracionCatalogo.get_config().plantilla_mensaje)
        self.assertNotEqual(ConfiguracionCatalogo.get_config().plantilla_mensaje, 'Hola sin lista')

    def test_listas_categorias_y_variantes(self):
        self.client.post(reverse('catalogo_admin'), {'accion': 'categoria_nueva', 'nombre': 'Trofeos'})
        cat = CategoriaCatalogo.objects.get(nombre='Trofeos')
        ficha = ProductoCatalogo.objects.get(producto=self.fijo)
        ficha.categoria = cat
        ficha.save()
        self.client.post(reverse('catalogo_admin'), {'accion': 'categoria_borrar', 'id': cat.pk})
        ficha.refresh_from_db()
        self.assertIsNone(ficha.categoria)
        self.client.post(reverse('catalogo_admin'), {'accion': 'variante_nueva', 'tipo': 'espesor', 'nombre': '9 mm', 'ajuste_precio': '120'})
        self.assertEqual(VarianteCatalogo.objects.get(nombre='9 mm').ajuste_precio, Decimal('120'))
        self.client.post(reverse('catalogo_admin'), {'accion': 'variante_nueva', 'tipo': 'espesor', 'nombre': '12 mm', 'ajuste_precio': '-1'})
        self.assertFalse(VarianteCatalogo.objects.filter(nombre='12 mm').exists())

    def test_imprimir(self):
        resp = self._publico()
        resp = self.client.get(reverse('catalogo_imprimir', args=['acrylitec']))
        self.assertContains(resp, 'Exhibidor con tapa')
        self.assertContains(resp, 'Precio a cotizar')
        self.assertNotContains(resp, 'Producto secreto')
        self.cfg.activo = False
        self.cfg.save()
        self.assertEqual(self.client.get(reverse('catalogo_imprimir', args=['acrylitec'])).status_code, 404)

    def test_no_toca_inventario(self):
        self._publico()
        self._evento(tipo='agregar', producto=self.fijo.pk)
        self._evento(tipo='envio')
        self.fijo.refresh_from_db()
        self.assertEqual(self.fijo.stock_actual, 7)
        self.assertEqual(Ventas.objects.count(), 0)

    def test_servicio_laser(self):
        resp = self._publico()
        self.assertContains(resp, 'data-abrir-laser')
        self.assertContains(resp, 'id="formLaser"')
        self.assertContains(resp, 'Corte y grabado láser')
        self.assertTrue(self._evento(tipo='laser').json()['ok'])
        self.assertEqual(EventoCatalogo.objects.filter(tipo='laser').count(), 1)
        self.assertContains(self.client.get(reverse('catalogo_imprimir', args=['acrylitec'])), 'Corte y grabado láser')
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse('catalogo_admin')).context['kpis']['laser'], 1)
        self._personalizar(laser_titulo='Grabado láser personalizado', laser_texto='Te cotizamos tu diseño.',
                           mostrar_laser='on')
        resp = self._publico()
        self.assertContains(resp, 'Grabado láser personalizado')
        self.assertContains(resp, 'Te cotizamos tu diseño.')
        self.client.force_login(self.admin)
        self._personalizar()  # sin mostrar_laser = apagado
        resp = self._publico()
        self.assertNotContains(resp, 'data-abrir-laser')
        self.assertNotContains(resp, 'id="formLaser"')

    def test_aviso_anticipo_y_servicios_abajo(self):
        resp = self._publico()
        html = resp.content.decode()
        self.assertEqual(html.count('Todo proyecto requiere el 50 % de anticipo.'), 2)  # pie y pedido
        self.assertGreater(html.index('class="servicios"'), html.index('id="productos"'))
        self.assertNotIn('laser-chip', html)
        self.assertContains(self.client.get(reverse('catalogo_imprimir', args=['acrylitec'])), '50 % de anticipo')
        self.client.force_login(self.admin)
        self._personalizar(aviso_anticipo='')
        self.assertNotContains(self._publico(), 'anticipo')

    def test_encabezado_y_popularidad(self):
        self.client.logout()
        self.client.get(self.url)
        for _ in range(3):
            self._evento(tipo='agregar', producto=self.medida.pk)
        self._evento(tipo='agregar', producto=self.fijo.pk)
        resp = self.client.get(self.url)
        self.assertNotContains(resp, 'carrito-flotante')  # el pedido solo se ve desde el carrito de arriba
        self.assertNotContains(resp, 'id="miPedidoBarra"')  # el pedido flotante es el botón "Ver pedido" de abajo
        for marca in ('id="miPedido"', 'id="ordenar"', 'class="btn-medida" data-abrir-medida', 'Catálogo en línea (Público)',
                      'Pedido directo por WhatsApp'):
            self.assertContains(resp, marca)
        popularidad = {p['nombre']: p['popularidad'] for p in resp.context['productos']}
        self.assertEqual(popularidad, {'Exhibidor con tapa': 1, 'Placa a la medida': 3})

    def test_panel_con_vista_previa_al_lado(self):
        resp = self.client.get(reverse('catalogo_admin'))
        self.assertNotContains(resp, 'data-tab="vista-previa"')
        self.assertContains(resp, 'class="cat-vista"')
        self.assertContains(resp, 'class="cat-trabajo" data-tab="productos"')  # en Productos se oculta la vista previa
        self.assertContains(resp, 'id="catPreview"')
        # Los enlaces viejos a la pestaña de vista previa abren Productos
        resp = self.client.get(reverse('catalogo_admin') + '?tab=vista-previa')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['tab'], 'productos')

    def test_publica_marca_textos_para_la_vista_previa(self):
        self.cfg.banner = ''
        self.cfg.save()
        # En la vista previa del panel los textos vacíos vienen ocultos para poder escribirlos en vivo
        resp = self.client.get(self.url + '?vista_previa=1')
        for marca in ('data-vp="titulo"', 'data-vp="descripcion"', 'data-vp="aviso_anticipo"', 'data-vp-logo'):
            self.assertContains(resp, marca)
        self.assertContains(resp, 'data-vp="banner" hidden')
        # Al público no le llegan los vacíos
        self.assertNotContains(self._publico(), 'data-vp="banner"')

    def test_diseno_movil(self):
        """Aviso de medidas, círculos de categorías, filtros y barra del pedido (solo celular)."""
        resp = self._publico()
        for marca in ('class="promo-medida" data-abrir-medida', 'id="catCirculos"', 'id="abrirFiltros"',
                      'id="filtroEspesor"', 'id="hojaFiltros"', 'id="barraPedido"', '<strong>Ver pedido</strong>', 'class="cab-wa"'):
            self.assertContains(resp, marca)

    def test_foto_de_categoria(self):
        import io, shutil, tempfile
        import segno
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        carpeta = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, carpeta, ignore_errors=True)
        buf = io.BytesIO()
        segno.make('x').save(buf, kind='png')
        with override_settings(MEDIA_ROOT=carpeta):
            self.client.post(reverse('catalogo_admin'), {'accion': 'categoria_nueva', 'nombre': 'Llaveros',
                             'foto': SimpleUploadedFile('a.png', buf.getvalue(), content_type='image/png')})
            cat = CategoriaCatalogo.objects.get(nombre='Llaveros')
            self.assertTrue(cat.foto.startswith('catalogo/categorias/'))
            # Un archivo que no es imagen no se guarda
            resp = self.client.post(reverse('catalogo_admin'), {'accion': 'categoria_guardar', 'id': cat.pk, 'nombre': 'Llaveros',
                                    'foto': SimpleUploadedFile('b.png', b'no soy imagen', content_type='image/png')}, follow=True)
            self.assertContains(resp, 'imagen')
            foto = CategoriaCatalogo.objects.get(pk=cat.pk).foto
            self.assertEqual(foto, cat.foto)
            # La foto llega a la página pública cuando la categoría tiene productos
            ProductoCatalogo.objects.filter(producto=self.fijo).update(categoria=cat)
            datos = {c['nombre']: c['foto'] for c in self._publico().context['datos']['categorias']}
            self.assertEqual(datos['Llaveros'], f'/media/{foto}')


class FotosProductoTests(TestCase):
    """Galería de hasta 6 fotos por producto; la primera es la principal (Productos.foto)."""
    def setUp(self):
        import shutil, tempfile
        from django.test import override_settings
        self.carpeta = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.carpeta, ignore_errors=True)
        ajuste = override_settings(MEDIA_ROOT=self.carpeta)
        ajuste.enable()
        self.addCleanup(ajuste.disable)
        self.client.force_login(User.objects.create_superuser('jefe', password='x'))

    def _png(self, nombre='a.jpg', texto='x'):
        import io, segno
        from django.core.files.uploadedfile import SimpleUploadedFile
        buf = io.BytesIO()
        segno.make(texto).save(buf, kind='png')
        return SimpleUploadedFile(nombre, buf.getvalue(), content_type='image/png')

    def _crear(self, galeria, nuevas):
        return self.client.post(reverse('crear_producto'), {
            'nombre': 'Caja ZZ', 'precio_fijo': '100', 'stock_actual': '0', 'stock_minimo': '0',
            'galeria': json.dumps(galeria), 'fotos_nuevas': nuevas,
        })

    def test_crear_con_galeria_en_orden(self):
        a, b = self._png('a.png', 'a'), self._png('b.png', 'b')
        resp = self._crear([{'nueva': 1}, {'nueva': 0}], [a, b])
        self.assertRedirects(resp, reverse('lista_productos'), fetch_redirect_response=False)
        p = Productos.objects.get(nombre='Caja ZZ')
        fotos = list(p.fotos.all())
        self.assertEqual(len(fotos), 2)
        self.assertEqual(p.foto, fotos[0].archivo)
        self.assertEqual([f.orden for f in fotos], [0, 1])

    def test_editar_reordena_quita_y_agrega(self):
        from django.core.files.storage import default_storage
        self._crear([{'nueva': 0}, {'nueva': 1}], [self._png('a.png', 'a'), self._png('b.png', 'b')])
        p = Productos.objects.get(nombre='Caja ZZ')
        primera, segunda = list(p.fotos.all())
        resp = self.client.post(reverse('editar_producto', args=[p.pk]), {
            'nombre': 'Caja ZZ', 'precio_fijo': '100',
            'galeria': json.dumps([{'nueva': 0}, {'id': segunda.pk}]),
            'fotos_nuevas': [self._png('c.png', 'c')],
        })
        self.assertRedirects(resp, reverse('lista_productos'), fetch_redirect_response=False)
        p.refresh_from_db()
        fotos = list(p.fotos.all())
        self.assertEqual(len(fotos), 2)
        self.assertEqual(fotos[1].pk, segunda.pk)
        self.assertEqual(p.foto, fotos[0].archivo)
        self.assertFalse(FotoProducto.objects.filter(pk=primera.pk).exists())
        self.assertFalse(default_storage.exists(primera.archivo))  # el archivo quitado se borra

    def test_errores_no_cambian_nada(self):
        self._crear([{'nueva': 0}], [self._png()])
        p = Productos.objects.get(nombre='Caja ZZ')
        foto = p.fotos.get()
        otro = Productos.objects.create(nombre='Otro')
        ajena = FotoProducto.objects.create(id_producto=otro, archivo='productos/ajena.jpg')
        casos = [
            {'galeria': json.dumps([{'id': foto.pk}] + [{'nueva': 0}] * 6), 'fotos_nuevas': [self._png()]},  # más de 6
            {'galeria': json.dumps([{'id': ajena.pk}])},                                                      # foto de otro producto
            {'galeria': json.dumps([{'nueva': 0}]), 'fotos_nuevas': [self._png('mala.png', 'x')]},
        ]
        from django.core.files.uploadedfile import SimpleUploadedFile
        casos[2]['fotos_nuevas'] = [SimpleUploadedFile('mala.png', b'no soy imagen', content_type='image/png')]
        for datos in casos:
            resp = self.client.post(reverse('editar_producto', args=[p.pk]),
                                    {'nombre': 'Nombre nuevo', 'precio_fijo': '100', **datos})
            self.assertEqual(resp.status_code, 200)
            p.refresh_from_db()
            self.assertEqual(p.nombre, 'Caja ZZ')
            self.assertEqual(list(p.fotos.values_list('pk', flat=True)), [foto.pk])
            self.assertEqual(p.foto, foto.archivo)

    def test_formulario_sin_javascript(self):
        resp = self.client.post(reverse('crear_producto'), {'nombre': 'Caja ZZ', 'foto': self._png()})
        self.assertRedirects(resp, reverse('lista_productos'), fetch_redirect_response=False)
        p = Productos.objects.get(nombre='Caja ZZ')
        self.assertEqual(p.fotos.get().archivo, p.foto)

    def test_catalogo_trae_las_fotos_y_borrar_las_quita(self):
        self._crear([{'nueva': 0}, {'nueva': 1}], [self._png('a.png', 'a'), self._png('b.png', 'b')])
        p = Productos.objects.get(nombre='Caja ZZ')
        ProductoCatalogo.objects.create(producto=p, publicado=True)
        cfg = ConfiguracionCatalogo.get_config()
        cfg.activo = True
        cfg.save()
        datos = self.client.get(reverse('catalogo_publico', args=[cfg.slug])).context['productos']
        self.assertEqual(datos[0]['fotos'], [f'/media/{f.archivo}' for f in p.fotos.all()])
        self.client.post(reverse('eliminar_producto', args=[p.pk]))
        self.assertFalse(FotoProducto.objects.exists())


class AltoArticuloTests(TestCase):
    """Alto opcional del renglón: vacío = placa; con valor = caja (sale en detalle y ticket)."""
    def setUp(self):
        self.medida = Productos.objects.create(nombre='Caja a medida')
        self.client.force_login(User.objects.create_superuser('jefe', password='x'))

    def _post(self, url=None, **renglon):
        base = {'producto_id': self.medida.pk, 'cantidad': 1, 'largo': 20, 'ancho': 20,
                'espesor': 3, 'minutos_laser': 7, 'subtotal': 500}
        base.update(renglon)
        return self.client.post(url or reverse('nuevo_pedido'), content_type='application/json',
                                data=json.dumps({'estatus': 'en_produccion', 'carrito': [base]})).json()

    def test_guarda_alto_y_lo_muestra_en_detalle_y_ticket(self):
        data = self._post(alto=25)
        self.assertTrue(data['ok'], data)
        venta = Ventas.objects.get(pk=data['venta_id'])
        self.assertEqual(venta.detalles.get().alto_pza, Decimal('25'))
        self.assertContains(self.client.get(reverse('detalle_venta', args=[venta.pk])), '20 × 20 × 25 cm')
        ticket = self.client.get(reverse('ticket_venta', args=[venta.pk]), {'sin_imprimir': 1})
        self.assertContains(ticket, '20 × 20 × 25 cm')
        texto = ticket.content.decode()
        for interno in ('Tramo', 'tramo', 'm²', '7 min'):
            self.assertNotIn(interno, texto)
        # Al editar, el POS recibe el alto
        resp = self.client.get(reverse('editar_venta', args=[venta.pk]))
        self.assertEqual(resp.context['pedido_inicial']['carrito'][0]['alto'], 25.0)

    def test_sin_alto_es_placa(self):
        data = self._post(ancho=10)
        venta = Ventas.objects.get(pk=data['venta_id'])
        self.assertIsNone(venta.detalles.get().alto_pza)
        self.assertContains(self.client.get(reverse('detalle_venta', args=[venta.pk])), '20 × 10 cm')

    def test_alto_negativo_no_crea_venta(self):
        data = self._post(alto=-5)
        self.assertFalse(data['ok'])
        self.assertFalse(Ventas.objects.exists())


class ControlLaserTests(TestCase):
    """Control Láser: el cajero registra sin ver dinero; el admin ve montos y cortes."""
    def setUp(self):
        TarifaLaser.objects.all().delete()
        MaquinaLaser.objects.all().delete()
        self.tarifa = TarifaLaser.objects.create(nombre='Estándar', precio_minuto=Decimal('15.00'), predeterminada=True)
        self.cara = TarifaLaser.objects.create(nombre='Grabado detallado', precio_minuto=Decimal('40.00'))
        self.maquina = MaquinaLaser.objects.create(nombre='Láser 1')
        self.pieza = PiezaLaser.objects.create(nombre='Llavero 5cm', precio_unitario=Decimal('25.37'), segundos_estimados=30)
        self.admin = User.objects.create_superuser('jefe', password='x')
        self.cajero = User.objects.create_user('cajero', password='x')

    def _registrar(self, **datos):
        base = {'modalidad': 'tiempo', 'maquina': self.maquina.pk, 'descripcion': 'Letras 3mm',
                'cantidad': 100, 'tiempo': 45, 'unidad': 'seg'}
        base.update(datos)
        return self.client.post(reverse('laser_registrar'), json.dumps(base), content_type='application/json').json()

    def test_calculo_por_tiempo_y_fijo(self):
        self.client.force_login(self.admin)
        data = self._registrar()
        self.assertTrue(data['ok'], data)
        r = RegistroLaser.objects.get()
        self.assertEqual(r.segundos_totales, Decimal('4500'))
        self.assertEqual(r.total, Decimal('1125.00'))
        self.assertEqual(data['registro']['total'], '$1,125.00')
        self.assertIn('75.00 min (1 h 15 min)', data['registro']['tiempo'])
        self._registrar(tiempo='1.5', unidad='min', cantidad=2)
        self.assertEqual(RegistroLaser.objects.latest('id_registro').segundos_por_pieza, Decimal('90'))
        self._registrar(modalidad='fijo', pieza=self.pieza.pk, cantidad=100)
        fijo = RegistroLaser.objects.get(modalidad='fijo')
        self.assertEqual(fijo.total, Decimal('2537.00'))
        self.assertEqual(fijo.descripcion, 'Llavero 5cm')

    def test_cajero_no_ve_ni_elige_montos(self):
        self.client.force_login(self.cajero)
        data = self._registrar(tarifa=self.cara.pk, creado_en='2020-01-01T10:00')
        self.assertTrue(data['ok'], data)
        for clave in ('total', 'precio_aplicado', 'tarifa'):
            self.assertNotIn(clave, data['registro'])
        r = RegistroLaser.objects.get()
        self.assertEqual(r.tarifa, self.tarifa)        # se ignora la tarifa que manda
        self.assertEqual(r.creado_en.year, timezone_hoy().year)  # y la fecha
        self.assertEqual(r.creado_por, self.cajero)
        pagina = self.client.get(reverse('laser_registro'))
        self.assertContains(pagina, 'Llavero 5cm')
        for monto in ('25.37', '15.00', '40.00', '1,125', 'laser-precios', 'Costo total'):
            self.assertNotContains(pagina, monto)
        self.assertEqual(pagina.context['piezas_lista'], [{'id': self.pieza.pk, 'nombre': 'Llavero 5cm', 'segundos': 30}])
        self.assertNotContains(pagina, 'data-modo')  # un solo formulario, sin pestañas

    def test_cajero_sin_acceso_a_admin(self):
        resp = self.client.post(reverse('laser_registrar'), '{}', content_type='application/json')
        self.assertEqual(resp.status_code, 302)  # sin sesión: al login
        self.assertFalse(RegistroLaser.objects.exists())
        self.client.force_login(self.admin)
        self._registrar()
        r = RegistroLaser.objects.get()
        self.client.force_login(self.cajero)
        for url in (reverse('laser_historial'), reverse('laser_ajustes'), reverse('laser_reporte'),
                    reverse('laser_ticket'), reverse('laser_ticket_json'), reverse('laser_editar', args=[r.pk])):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 302, url)
            self.assertTrue(resp.url.startswith('/sin-permiso/'), url)
        self.client.post(reverse('laser_eliminar', args=[r.pk]))
        self.assertTrue(RegistroLaser.objects.exists())
        # El cajero solo ve lo suyo de hoy en su lista
        self.assertEqual(self.client.get(reverse('laser_registro')).context['hoy'], [])

    def test_historial_kpis_editar_eliminar_y_corte(self):
        from datetime import timedelta
        from django.utils import timezone
        self.client.force_login(self.admin)
        self._registrar()                                                    # $1,125 hoy
        self._registrar(modalidad='fijo', pieza=self.pieza.pk, cantidad=10)  # $253.70 hoy
        viejo = self._registrar(creado_en=(timezone.localtime() - timedelta(days=40)).strftime('%Y-%m-%dT%H:%M'))
        self.assertTrue(viejo['ok'])
        ctx = self.client.get(reverse('laser_historial'), {'periodo': 'hoy'}).context
        self.assertEqual(ctx['resumen']['general']['total'], Decimal('1378.70'))
        self.assertEqual(ctx['resumen']['tiempo']['total'], Decimal('1125.00'))
        self.assertEqual(ctx['resumen']['general']['piezas'], 110)
        solo_fijo = self.client.get(reverse('laser_historial'), {'periodo': 'hoy', 'modalidad': 'fijo'}).context
        self.assertEqual(solo_fijo['resumen']['general']['total'], Decimal('253.70'))
        hoy = timezone.localdate()
        rango = self.client.get(reverse('laser_historial'), {
            'periodo': 'rango', 'desde': (hoy - timedelta(days=60)).isoformat(), 'hasta': hoy.isoformat()}).context
        self.assertEqual(rango['resumen']['general']['n'], 3)

        # Editar con otra tarifa vuelve a calcular
        r = RegistroLaser.objects.filter(modalidad='tiempo').first()
        r.segundos_por_pieza = Decimal('60.00')
        r.save()
        self.assertEqual(self.client.get(reverse('laser_editar', args=[r.pk])).context['inicial']['tiempo'], '60')
        resp = self.client.post(reverse('laser_editar', args=[r.pk]), json.dumps({
            'modalidad': 'tiempo', 'maquina': self.maquina.pk, 'descripcion': 'Letras', 'cantidad': 100,
            'tiempo': 45, 'unidad': 'seg', 'tarifa': self.cara.pk}), content_type='application/json').json()
        self.assertTrue(resp['ok'], resp)
        r.refresh_from_db()
        self.assertEqual(r.total, Decimal('3000.00'))

        # Corte: hoja y ticket
        self.assertContains(self.client.get(reverse('laser_reporte'), {'periodo': 'mes'}), 'TOTAL')
        ticket = self.client.get(reverse('laser_ticket_json'), {'periodo': 'hoy'}).json()['ticket']
        self.assertEqual(ticket['totales'][-1]['valor'], self.client.get(
            reverse('laser_historial'), {'periodo': 'hoy'}).context['resumen']['general']['total_texto'])
        self.assertEqual(self.client.get(reverse('laser_ticket'), {'periodo': 'hoy', 'sin_imprimir': 1}).status_code, 200)

        self.client.post(reverse('laser_eliminar', args=[r.pk]))
        self.assertFalse(RegistroLaser.objects.filter(pk=r.pk).exists())

    def test_una_sola_predeterminada_y_ajustes(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('laser_ajustes'), {'tipo': 'tarifa', 'id': self.cara.pk, 'accion': 'predeterminada'})
        self.assertEqual(list(TarifaLaser.objects.filter(predeterminada=True)), [self.cara])
        self.client.post(reverse('laser_ajustes'), {'tipo': 'tarifa', 'id': self.cara.pk, 'accion': 'activar'})
        self.cara.refresh_from_db()
        self.assertTrue(self.cara.activa)  # la predeterminada no se desactiva
        self.client.post(reverse('laser_ajustes'), {'tipo': 'pieza', 'nombre': 'Base trofeo', 'precio_unitario': '80'})
        self.assertTrue(PiezaLaser.objects.filter(nombre='Base trofeo', precio_unitario=Decimal('80.00')).exists())
        self.client.post(reverse('laser_ajustes'), {'tipo': 'maquina', 'nombre': 'Láser 3'})
        self.assertTrue(MaquinaLaser.objects.filter(nombre='Láser 3').exists())

    def test_validacion_no_guarda(self):
        self.client.force_login(self.admin)
        self.pieza.activa = False
        self.pieza.save()
        for datos in ({'cantidad': 0}, {'tiempo': 0}, {'cantidad': '2.5'}, {'descripcion': ''},
                      {'modalidad': 'fijo', 'pieza': self.pieza.pk}, {'maquina': 999}):
            self.assertFalse(self._registrar(**datos)['ok'], datos)
        self.assertFalse(RegistroLaser.objects.exists())


class MercadoLibreTests(TestCase):
    """Paquetes de Mercado Libre: precio de la lista en el servidor, montos solo con permiso."""
    def setUp(self):
        self.llavero = Productos.objects.create(nombre='Llavero', precio_fijo=Decimal('50.00'), stock_actual=10,
                                                en_mercado_libre=True, precio_ml=Decimal('79.90'), sku_ml='LLV-01')
        self.letrero = Productos.objects.create(nombre='Letrero', precio_ml=Decimal('450.00'), en_mercado_libre=True)
        self.normal = Productos.objects.create(nombre='Trofeo', precio_fijo=Decimal('300.00'), stock_actual=5)
        self.admin = User.objects.create_superuser('jefe', password='x')
        self.cajero = User.objects.create_user('cajero', password='x')

    def _paquete(self, url=None, **datos):
        base = {'referencia': 'COMPRADOR_23', 'hora_limite': '16:00', 'notas': 'Doble burbuja',
                'renglones': [{'producto_id': self.llavero.pk, 'cantidad': 3},
                              {'producto_id': self.letrero.pk, 'cantidad': 1}]}
        base.update(datos)
        return self.client.post(url or reverse('paquete_ml'), json.dumps(base), content_type='application/json').json()

    def test_paquete_usa_precio_ml_y_congela(self):
        self.client.force_login(self.cajero)
        data = self._paquete(renglones=[{'producto_id': self.llavero.pk, 'cantidad': 3, 'subtotal': '1'}])
        self.assertTrue(data['ok'], data)
        v = Ventas.objects.get(pk=data['venta_id'])
        self.assertEqual((v.canal, v.estatus, v.estado_envio, v.forma_pago), ('mercado_libre', 'pagada', 'pendiente_empaque', 'mercado_libre'))
        self.assertEqual(v.detalles.get().subtotal, Decimal('239.70'))   # el servidor ignora el subtotal enviado
        self.assertEqual(v.monto_abonado, Decimal('239.70'))
        self.assertEqual(v.ml_notas, 'Doble burbuja')
        from django.utils import timezone
        limite = timezone.localtime(v.ml_limite_envio)
        self.assertEqual((limite.date(), limite.hour), (timezone.localdate(), 16))
        self.llavero.refresh_from_db()
        self.assertEqual(self.llavero.stock_actual, 7)
        # Cambiar la lista después no cambia el historial
        self.llavero.precio_ml = Decimal('99.00')
        self.llavero.save()
        self.assertEqual(v.detalles.get().subtotal, Decimal('239.70'))

    def test_validaciones(self):
        self.client.force_login(self.cajero)
        self.assertFalse(self._paquete(hora_limite='')['ok'])
        self.assertFalse(self._paquete(renglones=[])['ok'])
        sin_precio = Productos.objects.create(nombre='Caja a medida')
        self.assertIn('precio de Mercado Libre', self._paquete(renglones=[{'producto_id': sin_precio.pk, 'cantidad': 1}])['error'])
        self.assertFalse(self._paquete(renglones=[{'producto_id': self.llavero.pk, 'cantidad': 11}])['ok'])
        self.assertEqual(Ventas.objects.count(), 0)

    def test_cajero_no_ve_montos(self):
        self.client.force_login(self.cajero)
        resp = self.client.get(reverse('paquete_ml'))
        self.assertNotContains(resp, '79.90')
        self.assertNotContains(resp, 'mlTotal')
        v = Ventas.objects.get(pk=self._paquete()['venta_id'])
        detalle = self.client.get(reverse('detalle_venta', args=[v.pk]))
        self.assertTemplateUsed(detalle, 'gestion/ml_hoja_empaque.html')
        self.assertNotContains(detalle, '689.70')
        self.assertContains(detalle, 'Doble burbuja')
        self.assertEqual(self.client.get(reverse('ticket_venta', args=[v.pk])).status_code, 302)
        self.assertEqual(self.client.get(reverse('ticket_venta_json', args=[v.pk])).status_code, 403)
        lista = self.client.get(reverse('lista_ventas') + '?canal=mercado_libre')
        self.assertNotContains(lista, '689.70')
        self.assertIsNone(lista.context['resumen_ml'])
        self.assertEqual(self.client.get(reverse('lista_precios_ml')).status_code, 302)
        self.assertEqual(self.client.get(reverse('exportar_ml')).status_code, 302)
        # El abono y el estatus de un paquete no se cambian a mano
        self.client.post(reverse('actualizar_abono_venta', args=[v.pk]), {'monto_abonado': '0'})
        v.refresh_from_db()
        self.assertEqual(v.monto_abonado, Decimal('689.70'))

    def test_permiso_ve_montos_y_reportes(self):
        self.cajero.user_permissions.add(Permission.objects.get(codename='ver_mercado_libre'))
        self.client.force_login(self.cajero)
        self.assertContains(self.client.get(reverse('paquete_ml')), '79.90')
        self._paquete()
        self.client.force_login(self.admin)
        self._paquete(renglones=[{'producto_id': self.llavero.pk, 'cantidad': 1}])
        Ventas.objects.create(estatus='pagada')   # venta directa: no entra al resumen ML
        lista = self.client.get(reverse('lista_ventas') + '?canal=mercado_libre&periodo=hoy')
        r = lista.context['resumen_ml']
        self.assertEqual((r['paquetes'], r['unidades'], r['total'], r['promedio']), (2, 5, Decimal('769.60'), Decimal('384.80')))
        self.assertEqual(len(lista.context['ventas']), 2)
        directas = self.client.get(reverse('lista_ventas') + '?canal=directo')
        self.assertEqual(len(directas.context['ventas']), 1)
        csv_resp = self.client.get(reverse('exportar_ml') + '?formato=csv')
        contenido = csv_resp.content.decode('utf-8-sig')
        self.assertIn('LLV-01', contenido)
        self.assertIn('79.90', contenido)
        self.assertContains(self.client.get(reverse('exportar_ml')), '769.60')

    def test_lista_de_precios(self):
        self.client.force_login(self.admin)
        pk = self.normal.pk
        resp = self.client.post(reverse('lista_precios_ml'), {
            'ids': [pk], f'activo_{pk}': '1', f'precio_{pk}': '349.5', f'sku_{pk}': 'TRF-9'})
        self.assertEqual(resp.status_code, 302)
        self.normal.refresh_from_db()
        self.assertEqual((self.normal.en_mercado_libre, self.normal.precio_ml, self.normal.sku_ml), (True, Decimal('349.50'), 'TRF-9'))
        # Activar sin precio no se permite y no cambia nada
        self.client.post(reverse('lista_precios_ml'), {'ids': [pk], f'activo_{pk}': '1', f'precio_{pk}': ''})
        self.normal.refresh_from_db()
        self.assertEqual(self.normal.precio_ml, Decimal('349.50'))

    def test_monitor_y_envio(self):
        self.client.force_login(self.cajero)
        v = Ventas.objects.get(pk=self._paquete(hora_limite='00:01')['venta_id'])
        monitor = self.client.get(reverse('pantalla_pendientes'))
        self.assertContains(monitor, 'ENVIAR ANTES DE')
        self.assertContains(monitor, 'is-vencido')
        self.assertNotContains(monitor, '689.70')
        self.assertNotContains(monitor, f'VTA-{v.pk:04d}')
        self.assertEqual(len(monitor.context['pedidos_activos']), 0)  # no sale en la lista de producción
        self.client.post(reverse('cambiar_envio', args=[v.pk]), {'estado': 'empaquetado', 'volver': '/pantalla-taller/'})
        v.refresh_from_db()
        self.assertEqual((v.estado_envio, v.estatus), ('empaquetado', 'pagada'))
        self.client.post(reverse('cambiar_envio', args=[v.pk]), {'estado': 'enviado'})
        v.refresh_from_db()
        self.assertEqual((v.estado_envio, v.estatus), ('enviado', 'entregada'))
        self.assertEqual(len(self.client.get(reverse('pantalla_pendientes')).context['paquetes_ml']), 0)
        # Ya enviado no se edita
        self.assertFalse(self._paquete(url=reverse('editar_paquete_ml', args=[v.pk]))['ok'])

    def test_editar_paquete(self):
        self.client.force_login(self.cajero)
        v = Ventas.objects.get(pk=self._paquete()['venta_id'])
        self.assertRedirects(self.client.get(reverse('editar_venta', args=[v.pk])), reverse('editar_paquete_ml', args=[v.pk]))
        data = self._paquete(url=reverse('editar_paquete_ml', args=[v.pk]),
                             renglones=[{'producto_id': self.llavero.pk, 'cantidad': 1}], hora_limite='12:00')
        self.assertTrue(data['ok'], data)
        v.refresh_from_db()
        self.assertEqual(v.monto_abonado, Decimal('79.90'))
        self.llavero.refresh_from_db()
        self.assertEqual(self.llavero.stock_actual, 9)
        self.assertEqual(Ventas.objects.count(), 1)


def timezone_hoy():
    from django.utils import timezone
    return timezone.localdate()

