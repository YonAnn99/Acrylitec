import json
from decimal import Decimal

from django.contrib.auth.models import Group, Permission, User
from django.test import TestCase
from django.urls import reverse

from .models import Clientes, ConfiguracionTicket, DetalleVenta, Productos, Ventas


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
