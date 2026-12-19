from decimal import Decimal

from django.conf import settings
from django.db import models


class Clientes(models.Model):
    id_cliente = models.AutoField(primary_key=True)
    nombre = models.CharField(max_length=100, blank=True, null=True)
    telefono = models.CharField(max_length=100, blank=True, null=True)
    email = models.CharField(max_length=100, blank=True, null=True)
    direccion = models.TextField(blank=True, null=True)

    def __str__(self):
        return self.nombre or "Sin nombre"

    class Meta:
        managed = True
        db_table = 'clientes'
        verbose_name = "Cliente"
        verbose_name_plural = "Clientes"


class Cotizaciones(models.Model):
    id_cotizacion = models.AutoField(primary_key=True)
    id_cliente = models.ForeignKey(Clientes, models.DO_NOTHING, db_column='id_cliente', blank=True, null=True)
    id_producto = models.ForeignKey('Productos', models.DO_NOTHING, db_column='id_producto', blank=True, null=True)
    id_material = models.ForeignKey('Materiales', models.DO_NOTHING, db_column='id_material', blank=True, null=True)
    largo_pza = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True, verbose_name="Largo (cm)")
    ancho_pza = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True, verbose_name="Ancho (cm)")
    espesor_mm = models.IntegerField(blank=True, null=True, verbose_name="Espesor (mm)")
    porcentaje_utilidad = models.IntegerField(default=40, verbose_name="Utilidad (%)")
    minutos_lazer = models.IntegerField(blank=True, null=True)
    monto_total = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    fecha = models.DateField(blank=True, null=True)

    def calcular_monto(self):
        
        
        if self.id_producto and self.id_producto.precio_fijo:
            return self.id_producto.precio_fijo

        # 2. Obtener factor del tabulador (cm2)
        try:
            tabulador = TabuladorCostos.objects.get(espesor_mm=self.espesor_mm)
            factor = tabulador.factor_costo
        except TabuladorCostos.DoesNotExist:
            factor = Decimal('0.00')

        largo = Decimal(str(self.largo_pza or 0))
        ancho = Decimal(str(self.ancho_pza or 0))

        # 3. Cálculo de área y costo base
        area_cm2 = largo * ancho
        area_m2 = area_cm2 / Decimal('10000')  # convertir cm² a m²
        costo_base = area_m2 * factor

        # 4. Utilidad manual (40%, 70%, etc.)
        utilidad = costo_base * (Decimal(self.porcentaje_utilidad) / Decimal(100))

        # 5. Costo Láser
        config = ConfiguracionPrecios.get_config()
        costo_laser = Decimal(self.minutos_lazer or 0) * config.tarifa_laser_minuto

        return (costo_base + utilidad + costo_laser).quantize(Decimal('0.01'))

    def save(self, *args, **kwargs):
        # Calculamos el monto antes de guardar
        self.monto_total = self.calcular_monto()
        super().save(*args, **kwargs)

    class Meta:
        managed = True
        db_table = 'cotizaciones'
        verbose_name = "Cotizacion"
        verbose_name_plural = "Cotizaciones"

    def __str__(self):
        cliente = self.id_cliente.nombre if self.id_cliente else "Sin cliente"
        return f"Cotización #{self.id_cotizacion} - {cliente}"


class Materiales(models.Model):
    id_material = models.AutoField(primary_key=True)
    descripcion = models.CharField(max_length=100, blank=True, null=True)
    largo = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    ancho = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    stock_actual = models.IntegerField()
    stock_minimo = models.IntegerField()

    def __str__(self):
        return self.descripcion or "Sin descripción"

    class Meta:
        managed = True
        db_table = 'materiales'
        verbose_name = "Material"
        verbose_name_plural = "Materiales"


class Productos(models.Model):
    id_producto = models.AutoField(primary_key=True)
    nombre = models.CharField(max_length=100, blank=True, null=True)
    detalle = models.CharField(max_length=100, blank=True, null=True)
    precio_fijo = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True, verbose_name="Precio Fijo (Opcional)")
    porcentaje_utilidad = models.IntegerField(default=40)
    foto = models.CharField(max_length=255, blank=True, null=True)
    stock_actual = models.IntegerField(default=0, verbose_name="Stock Actual")
    stock_minimo = models.IntegerField(default=0, verbose_name="Stock Mínimo")

    def __str__(self):
        return self.nombre or "Sin nombre"

    class Meta:
        managed = True
        db_table = 'productos'
        verbose_name = "Producto"
        verbose_name_plural = "Productos"


class FotoProducto(models.Model):
    """Galería del producto (hasta 6). La primera es la principal y se copia en Productos.foto."""
    MAXIMO = 6
    id_foto = models.AutoField(primary_key=True)
    id_producto = models.ForeignKey(Productos, models.CASCADE, db_column='id_producto', related_name='fotos')
    archivo = models.CharField(max_length=255)  # ruta en el storage, igual que Productos.foto
    orden = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = 'foto_producto'
        ordering = ['orden', 'id_foto']
        verbose_name = 'Foto de producto'
        verbose_name_plural = 'Fotos de producto'

    def __str__(self):
        return self.archivo


class TabuladorCostos(models.Model):
    id_tabulador = models.AutoField(primary_key=True)
    espesor_mm = models.IntegerField()
    factor_costo = models.DecimalField(max_digits=10, decimal_places=4)

    def __str__(self):
        return f"{self.espesor_mm}mm - ${self.factor_costo}/cm²"

    class Meta:
        managed = True
        db_table = 'tabulador_costos'
        verbose_name = "Tabulador_Costo"
        verbose_name_plural = "Tabulador_Costos"


class Ventas(models.Model):
    ESTATUS_CHOICES = [
        ('cotizacion', 'Cotización'),
        ('en_produccion', 'En producción'),
        ('pagada', 'Pagada'),
        ('terminado', 'Terminado'),
        ('entregada', 'Entregada'),
    ]

    id_venta = models.AutoField(primary_key=True)
    id_cotizacion = models.ForeignKey(Cotizaciones, models.DO_NOTHING, db_column='id_cotizacion', blank=True, null=True)
    id_cliente = models.ForeignKey('Clientes', on_delete=models.SET_NULL, null=True, blank=True, db_column='id_cliente_directo')
    monto_abonado = models.DecimalField(max_digits=10, decimal_places=2, default=0.00, verbose_name="Anticipo/Abono")
    descuento_porcentaje = models.DecimalField(max_digits=5, decimal_places=2, default=0.00)
    incluye_iva = models.BooleanField(default=False)
    estatus = models.CharField(max_length=20, choices=ESTATUS_CHOICES, default='cotizacion')
    fecha_entrega = models.DateField(blank=True, null=True)
    fecha_venta = models.DateField(auto_now_add=True, null=True)

    # Datos del registro (ventas creadas a partir de esta versión)
    FORMA_PAGO_CHOICES = [
        ('efectivo', 'Efectivo'),
        ('tarjeta', 'Tarjeta'),
        ('transferencia', 'Transferencia'),
    ]
    creado_en = models.DateTimeField(auto_now_add=True, null=True, blank=True, verbose_name="Fecha y hora de registro")
    atendio = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='ventas_atendidas', verbose_name="Atendió")
    forma_pago = models.CharField(max_length=20, choices=FORMA_PAGO_CHOICES, blank=True, default='', verbose_name="Forma de pago")
    # Código secreto para la página pública del pedido (QR del ticket); se genera al usarse
    token_publico = models.CharField(max_length=32, blank=True, default='', db_index=True)

    def __str__(self):
        cliente = self.id_cliente.nombre if self.id_cliente else "Público"
        return f"VTA-{self.id_venta:04d} - {cliente}"

    @property
    def saldo_restante(self):
        if self.id_cotizacion:
            total_bruto = self.id_cotizacion.monto_total or Decimal('0.00')
        else:
            total_bruto = sum(detalle.subtotal for detalle in self.detalles.all()) or Decimal('0.00')
            
        
        descuento = total_bruto * (self.descuento_porcentaje / Decimal('100'))
        total_neto = total_bruto - descuento
        iva = total_neto * Decimal('0.16') if self.incluye_iva else Decimal('0.00')
        
        gran_total = total_neto + iva
        return gran_total - self.monto_abonado


class ConfiguracionPrecios(models.Model):
    """
    Tabla singleton — siempre existe solo 1 registro.
    Guarda la tarifa láser por minuto configurable.
    """
    tarifa_laser_minuto = models.DecimalField(
        max_digits=8, decimal_places=2, default=15.00,
        verbose_name="Tarifa láser por minuto ($)"
    )
    actualizado = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Tarifa láser: ${self.tarifa_laser_minuto}/min"

    class Meta:
        managed = True
        db_table = 'configuracion_precios'
        verbose_name = "Configuración de Precios"
        verbose_name_plural = "Configuración de Precios"

    @classmethod
    def get_config(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj
    
    # models.py

class DetalleVenta(models.Model):
    id_detalle = models.AutoField(primary_key=True)
    # Vinculamos muchos detalles a una sola venta maestra
    id_venta = models.ForeignKey('Ventas', on_delete=models.CASCADE, related_name='detalles')
    
    # Datos del producto específico
    id_producto = models.ForeignKey('Productos', on_delete=models.CASCADE)
    id_material = models.ForeignKey('Materiales', on_delete=models.SET_NULL, null=True, blank=True)
    
    cantidad = models.IntegerField(default=1)
    largo_pza = models.DecimalField(max_digits=10, decimal_places=2)
    ancho_pza = models.DecimalField(max_digits=10, decimal_places=2)
    espesor_mm = models.DecimalField(max_digits=5, decimal_places=2)
    minutos_lazer = models.IntegerField(default=0)
    
    # Precio de este renglón específico
    subtotal = models.DecimalField(max_digits=10, decimal_places=2)

    def __str__(self):
        producto = self.id_producto.nombre if self.id_producto else "Sin producto"
        return f"{producto} x{self.cantidad}"

    class Meta:
        db_table = 'detalle_venta'

# ── Permisos del sistema ──
class PermisoSistema(models.Model):
    """
    Sin tabla: solo declara los permisos extra que el administrador
    puede darle a un cajero desde el módulo Usuarios.
    """
    class Meta:
        managed = False
        default_permissions = ()
        verbose_name = "Permiso del sistema"
        verbose_name_plural = "Permisos del sistema"
        permissions = [
            ('ver_dashboard', 'Ver dashboard e ingresos totales'),
            ('configurar_precios', 'Configurar precios'),
            ('editar_productos', 'Editar productos'),
            ('eliminar_productos', 'Eliminar productos'),
            ('eliminar_clientes', 'Eliminar clientes'),
            ('eliminar_materiales', 'Eliminar materiales'),
        ]


# ── Configuración del ticket ──
class ConfiguracionTicket(models.Model):
    """
    Singleton (siempre 1 registro): qué datos y textos lleva el ticket.
    Aplica al ticket térmico y al del detalle de la venta (hoja y WhatsApp).
    Los m² y los minutos de láser nunca se muestran: son datos internos.
    """
    # Datos del negocio
    nombre_negocio = models.CharField(max_length=80, default='Acrylitec')
    lema = models.CharField(max_length=120, blank=True, default='Corte y grabado láser')
    direccion = models.CharField(max_length=200, blank=True, default='')
    telefono = models.CharField(max_length=40, blank=True, default='')
    whatsapp = models.CharField(max_length=40, blank=True, default='')
    correo = models.CharField(max_length=120, blank=True, default='')
    rfc = models.CharField(max_length=20, blank=True, default='')
    sitio_web = models.CharField(max_length=120, blank=True, default='')
    redes = models.CharField(max_length=160, blank=True, default='')

    # Textos
    encabezado_extra = models.CharField(max_length=200, blank=True, default='')
    mensaje_final = models.CharField(max_length=200, blank=True, default='¡Gracias por su preferencia!')
    politicas = models.TextField(max_length=1000, blank=True, default='')

    # Código QR al final del ticket
    QR_DESTINOS = [
        ('ninguno', 'Sin código QR'),
        ('whatsapp', 'WhatsApp del negocio'),
        ('pedido', 'Estado del pedido'),
        ('enlace', 'Enlace que yo elija'),
    ]
    QR_TIPOS = QR_DESTINOS + [('estatus', 'Según el estatus de la venta')]
    qr_tipo = models.CharField(max_length=10, choices=QR_TIPOS, default='ninguno')
    # Con qr_tipo = 'estatus': qué QR lleva el ticket en cada estatus de la venta
    qr_cotizacion = models.CharField(max_length=10, choices=QR_DESTINOS, default='whatsapp')
    qr_en_produccion = models.CharField(max_length=10, choices=QR_DESTINOS, default='pedido')
    qr_pagada = models.CharField(max_length=10, choices=QR_DESTINOS, default='pedido')
    qr_terminado = models.CharField(max_length=10, choices=QR_DESTINOS, default='pedido')
    qr_entregada = models.CharField(max_length=10, choices=QR_DESTINOS, default='enlace')
    qr_enlace = models.CharField(max_length=300, blank=True, default='')
    # Texto debajo del QR, uno por destino (vacío = texto sugerido)
    qr_texto_whatsapp = models.CharField(max_length=120, blank=True, default='')
    qr_texto_pedido = models.CharField(max_length=120, blank=True, default='')
    qr_texto_enlace = models.CharField(max_length=120, blank=True, default='')

    # Qué se muestra
    mostrar_logo = models.BooleanField(default=True)
    mostrar_cliente = models.BooleanField(default=True)
    mostrar_tel_cliente = models.BooleanField(default=True)
    mostrar_atendio = models.BooleanField(default=True)
    mostrar_estatus = models.BooleanField(default=True)
    mostrar_entrega = models.BooleanField(default=True)
    mostrar_detalle_producto = models.BooleanField(default=True)
    mostrar_medidas = models.BooleanField(default=True)
    mostrar_espesor = models.BooleanField(default=True)
    mostrar_precio_unitario = models.BooleanField(default=True)
    mostrar_abono_saldo = models.BooleanField(default=True)
    mostrar_forma_pago = models.BooleanField(default=True)

    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'configuracion_ticket'
        verbose_name = 'Configuración del ticket'
        verbose_name_plural = 'Configuración del ticket'

    def __str__(self):
        return f'Ticket de {self.nombre_negocio}'

    @classmethod
    def get_config(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


# ── Catálogo en línea ───────────────────────────────────────
# Lo que ve el cliente en /catalogo/<slug>/. No toca el POS ni el inventario:
# el pedido llega por WhatsApp y el equipo lo confirma y cobra como siempre.

class CategoriaCatalogo(models.Model):
    nombre = models.CharField(max_length=60)
    orden = models.PositiveIntegerField(default=0)
    # Foto del círculo de la categoría (vacía = la del primer producto con foto)
    foto = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        db_table = 'catalogo_categoria'
        ordering = ['orden', 'nombre']
        verbose_name = 'Categoría del catálogo'
        verbose_name_plural = 'Categorías del catálogo'

    def __str__(self):
        return self.nombre


class VarianteCatalogo(models.Model):
    """Lista general de colores/acabados y espesores; cada producto marca cuáles aplican."""
    TIPOS = [('color', 'Color / acabado'), ('espesor', 'Espesor')]
    tipo = models.CharField(max_length=10, choices=TIPOS)
    nombre = models.CharField(max_length=60)
    # Solo para espesores: se suma al precio por pieza (ej. 6 mm +$80)
    ajuste_precio = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0'))
    orden = models.PositiveIntegerField(default=0)
    activo = models.BooleanField(default=True)

    class Meta:
        db_table = 'catalogo_variante'
        ordering = ['tipo', 'orden', 'id']
        verbose_name = 'Variante del catálogo'
        verbose_name_plural = 'Variantes del catálogo'

    def __str__(self):
        return f'{self.get_tipo_display()}: {self.nombre}'


class ProductoCatalogo(models.Model):
    ETIQUETAS = [
        ('', 'Sin etiqueta'),
        ('nuevo', 'Nuevo'),
        ('mas_vendido', 'Más vendido'),
        ('bajo_pedido', 'Bajo pedido'),
        ('mayoreo', 'Mayoreo B2B'),
    ]
    producto = models.OneToOneField(Productos, on_delete=models.CASCADE, related_name='catalogo')
    publicado = models.BooleanField(default=False)
    destacado = models.BooleanField(default=False)
    # Precio solo para el catálogo (promoción o "desde"); vacío = precio fijo del POS
    precio_catalogo = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    etiqueta = models.CharField(max_length=15, choices=ETIQUETAS, blank=True, default='')
    categoria = models.ForeignKey(CategoriaCatalogo, on_delete=models.SET_NULL, null=True, blank=True)
    sku = models.CharField(max_length=40, blank=True, default='')
    descripcion = models.TextField(max_length=1000, blank=True, default='')
    medidas = models.CharField(max_length=80, blank=True, default='')
    variantes = models.ManyToManyField(VarianteCatalogo, blank=True)

    class Meta:
        db_table = 'catalogo_producto'
        verbose_name = 'Producto en el catálogo'
        verbose_name_plural = 'Productos en el catálogo'

    def __str__(self):
        return f'Catálogo: {self.producto}'


class ConfiguracionCatalogo(models.Model):
    """Singleton (siempre 1 registro)."""
    ACENTOS = [('obsidiana', 'Negro obsidiana'), ('dorado', 'Dorado'), ('plateado', 'Plateado')]
    PLANTILLA = (
        'Hola Acrylitec, quiero hacer el siguiente pedido desde su catálogo en línea:\n\n'
        'Cliente: {nombre_cliente}\n'
        'Tipo: {tipo_pedido}\n\n'
        '{lista_productos}\n\n'
        'Subtotal estimado: {subtotal_estimado}\n'
        'Notas: {notas}'
    )
    activo = models.BooleanField(default=False)
    slug = models.SlugField(max_length=40, default='acrylitec')
    titulo = models.CharField(max_length=80, default='Catálogo Acrylitec')
    descripcion = models.CharField(max_length=240, blank=True,
                                   default='Exhibidores, señalización y placas de acrílico a la medida.')
    banner = models.CharField(max_length=160, blank=True, default='')
    acento = models.CharField(max_length=10, choices=ACENTOS, default='dorado')
    logo = models.CharField(max_length=255, blank=True, default='')
    # Vacío = el WhatsApp de Configuración → Ticket
    whatsapp = models.CharField(max_length=40, blank=True, default='')
    plantilla_mensaje = models.TextField(max_length=1500, default=PLANTILLA)
    horario = models.CharField(max_length=120, blank=True, default='')
    tiempo_entrega = models.CharField(max_length=120, blank=True, default='Fabricación estimada: 3 a 5 días hábiles')
    aviso_anticipo = models.CharField(max_length=160, blank=True, default='Todo proyecto requiere el 50 % de anticipo.')
    mensaje_compartir = models.CharField(max_length=240, blank=True,
                                         default='Conoce nuestro catálogo de acrílico y arma tu pedido aquí:')
    mensaje_mantenimiento = models.CharField(max_length=240, blank=True,
                                             default='Estamos actualizando nuestro catálogo. Vuelve pronto o escríbenos por WhatsApp.')
    # Servicio de corte y grabado láser (se cotiza por WhatsApp)
    mostrar_laser = models.BooleanField(default=True)
    laser_titulo = models.CharField(max_length=80, default='Corte y grabado láser')
    laser_texto = models.CharField(
        max_length=300, blank=True,
        default='Cortamos y grabamos con láser tus diseños: logotipos, nombres, piezas y regalos personalizados. '
                'Cuéntanos tu idea o mándanos tu archivo y te cotizamos por WhatsApp.')
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'configuracion_catalogo'
        verbose_name = 'Configuración del catálogo'
        verbose_name_plural = 'Configuración del catálogo'

    def __str__(self):
        return self.titulo

    @classmethod
    def get_config(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class EventoCatalogo(models.Model):
    """Analítica básica: vistas, productos agregados, envíos a WhatsApp y medidas especiales."""
    TIPOS = [('vista', 'Vista'), ('agregar', 'Agregado al pedido'), ('envio', 'Pedido enviado'),
             ('medida', 'Medida especial'), ('laser', 'Cotización de corte/grabado láser')]
    tipo = models.CharField(max_length=10, choices=TIPOS)
    producto = models.ForeignKey(Productos, on_delete=models.SET_NULL, null=True, blank=True)
    creado_en = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = 'catalogo_evento'
        verbose_name = 'Evento del catálogo'
        verbose_name_plural = 'Eventos del catálogo'
