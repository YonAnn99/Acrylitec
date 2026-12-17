import json
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import DetalleVenta, Productos, Ventas


class NuevoPedidoTests(TestCase):
    def setUp(self):
        self.fijo = Productos.objects.create(nombre='Llavero', precio_fijo=Decimal('50.00'),
                                             stock_actual=10, stock_minimo=2)
        self.sin_stock = Productos.objects.create(nombre='Trofeo', precio_fijo=Decimal('300.00'),
                                                  stock_actual=0)
        self.medida = Productos.objects.create(nombre='Letrero')
        self.client.force_login(User.objects.create_user('cajero', password='x'))

    def _post(self, **payload):
        payload.setdefault('estatus', 'pendiente')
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
