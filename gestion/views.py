import os
import uuid
import datetime
import json
import logging
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from django.shortcuts import render, redirect, get_object_or_404
from django.http import Http404, JsonResponse
from django.views.static import serve
from django.conf import settings
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Q
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.utils import timezone

from .models import (
    Materiales, Clientes, Cotizaciones, Productos,
    TabuladorCostos, Ventas, ConfiguracionPrecios, DetalleVenta
)

logger = logging.getLogger(__name__)


def _decimal(valor, default='0'):
    """Convierte lo que venga del navegador ('12,5', '', None) a Decimal."""
    texto = str(valor if valor not in (None, '') else default).replace(',', '.').strip()
    return Decimal(texto)


def _entero(valor, default=0):
    """Convierte a int lo que venga del formulario; lanza ValueError si no es número."""
    if valor in (None, ''):
        return default
    return int(str(valor).strip())


# --- VALIDACIONES DE SEGURIDAD ---
EXTENSIONES_PERMITIDAS = {'.jpg', '.jpeg', '.png', '.webp', '.gif'}
TAMANO_MAXIMO_MB = 5

def _obtener_tipo_real(archivo):
    """Lee los primeros bytes para descubrir el tipo real de la imagen."""
    cabecera = archivo.read(32)
    archivo.seek(0)  # 🔴 CRÍTICO: Regresar el puntero al inicio para que Django pueda guardar el archivo después
    
    if cabecera.startswith(b'\xff\xd8'):
        return 'jpeg'
    elif cabecera.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    elif cabecera.startswith(b'GIF87a') or cabecera.startswith(b'GIF89a'):
        return 'gif'
    elif cabecera.startswith(b'RIFF') and b'WEBP' in cabecera[:16]:
        return 'webp'
    return None

def _datos_producto(post):
    """Lee y valida utilidad y precio fijo del formulario de producto."""
    try:
        utilidad = _entero(post.get('porcentaje_utilidad'), 40)
        precio_fijo = _decimal(post.get('precio_fijo')) if post.get('precio_fijo') else None
    except (ValueError, ArithmeticError):
        raise ValueError('La utilidad y el precio fijo deben ser números.')
    if utilidad < 0 or (precio_fijo is not None and precio_fijo < 0):
        raise ValueError('La utilidad y el precio fijo no pueden ser negativos.')
    return utilidad, precio_fijo


def _validar_imagen(archivo):
    ext = os.path.splitext(archivo.name)[1].lower()
    if ext not in EXTENSIONES_PERMITIDAS:
        raise ValueError(f"Extensión no permitida: {ext}. Solo se aceptan imágenes.")
    
    tipo_real = _obtener_tipo_real(archivo)
    if not tipo_real:
        raise ValueError("El archivo no es una imagen válida o está corrupto.")
    
    if archivo.size > TAMANO_MAXIMO_MB * 1024 * 1024:
        raise ValueError(f"La imagen no puede superar {TAMANO_MAXIMO_MB} MB.")
    
    return ext

# ── Media (fotos de productos) ──────────────────────────────
def servir_media(request, path):
    """Sirve una foto desde el volume (MEDIA_ROOT) o, si no está, desde media/ del repo."""
    carpetas = [str(settings.MEDIA_ROOT), str(settings.BASE_DIR / 'media')]
    for carpeta in dict.fromkeys(carpetas):  # sin repetir si son la misma
        try:
            return serve(request, path, document_root=carpeta)
        except Http404:
            continue
    raise Http404('Foto no encontrada')


# ── Helpers de rol ──────────────────────────────────────────
def es_admin(user):
    return user.is_authenticated and (
        user.is_superuser or user.groups.filter(name='Administrador').exists()
    )

@login_required
def crear_producto_rapido(request):
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            nombre = data.get('nombre')
            utilidad = data.get('utilidad', 40)
            precio_fijo = data.get('precio_fijo')
            stock_actual = data.get('stock_actual', 0)
            stock_minimo = data.get('stock_minimo', 0)

            if not nombre:
                return JsonResponse({'ok': False, 'error': 'El nombre es obligatorio.'})

            try:
                precio_val = _decimal(precio_fijo) if precio_fijo else None
                utilidad_val = _entero(utilidad, 40)
                stock_val = _entero(stock_actual)
                stock_min_val = _entero(stock_minimo)
            except (ValueError, ArithmeticError):
                return JsonResponse({'ok': False, 'error': 'Precio, utilidad y stock deben ser números.'})
            if (precio_val is not None and precio_val < 0) or utilidad_val < 0 or stock_val < 0 or stock_min_val < 0:
                return JsonResponse({'ok': False, 'error': 'Los números no pueden ser negativos.'})

            # Crear el producto en la base de datos
            nuevo_prod = Productos.objects.create(
                nombre=nombre,
                detalle=data.get('descripcion', ''),
                porcentaje_utilidad=utilidad_val,
                precio_fijo=precio_val,
                stock_actual=stock_val,
                stock_minimo=stock_min_val,
            )

            return JsonResponse({
                'ok': True,
                'id': nuevo_prod.id_producto,
                'nombre': nuevo_prod.nombre,
                'precio_fijo': str(nuevo_prod.precio_fijo) if nuevo_prod.precio_fijo else '',
                'stock_actual': nuevo_prod.stock_actual
            })
        except Exception:
            logger.exception('Error al crear producto rápido')
            return JsonResponse({'ok': False, 'error': 'No se pudo crear el producto.'})
            
    return JsonResponse({'ok': False, 'error': 'Método no permitido'})

# ── Login / Logout ──────────────────────────────────────────
def login_view(request):
    error = None
    
    if request.user.is_authenticated:
         if es_admin(request.user):
            return redirect('dashboard')
         else:
             return redirect('lista_ventas')
    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')
        user = authenticate(request, username=username, password=password)
        if user:
            login(request, user)
            if es_admin(user):
                return redirect('dashboard')
            else:
                return redirect('lista_ventas')
        # Antes el mensaje se asignaba al abrir la página (GET) y nunca al fallar
        error = 'Usuario o contraseña incorrectos.'

    return render(request, 'gestion/login.html', {'error': error})

def logout_view(request):
    logout(request)
    request.session.flush()  # ← limpia toda la sesión
    return redirect('login')


def sin_permiso(request):
    return render(request, 'gestion/sin_permiso.html')

# ─────────────────────────────────────────
#  HELPERS
# ─────────────────────────────────────────

def _get_tarifa_laser():
    return ConfiguracionPrecios.get_config().tarifa_laser_minuto


def _calcular_monto(largo, ancho, espesor_mm, porcentaje_utilidad, minutos_laser=0, producto_id=None):
    largo = Decimal(str(largo or 0))
    ancho = Decimal(str(ancho or 0))
    minutos_laser = Decimal(str(minutos_laser or 0))
    porcentaje_utilidad = Decimal(str(porcentaje_utilidad or 40))

    area_cm2 = largo * ancho
    area_m2 = area_cm2 / Decimal('10000')

    if producto_id:
            prod = Productos.objects.filter(pk=producto_id).first()
            if prod and prod.precio_fijo:
                return {
                    'area': largo * ancho,
                    'area_m2': (largo * ancho) / Decimal('10000'),
                    'costo_material': Decimal('0.00'),
                    'utilidad': Decimal('0.00'),
                    'costo_laser': Decimal('0.00'),
                    'monto_total': prod.precio_fijo,
                }

    try:
        tabulador = TabuladorCostos.objects.get(espesor_mm=espesor_mm)
        factor = tabulador.factor_costo
    except TabuladorCostos.DoesNotExist:
        factor = Decimal('0.00')

    costo_material = area_m2 * factor
    utilidad = costo_material * (porcentaje_utilidad / Decimal('100'))
    costo_laser = minutos_laser * _get_tarifa_laser()
    
    monto_total = (costo_material + utilidad + costo_laser).quantize(
        Decimal('0.01'), rounding=ROUND_HALF_UP
    )

    return {
        'area': area_cm2,
        'area_m2': area_m2,
        'costo_material': costo_material.quantize(Decimal('0.01')),
        'utilidad': utilidad.quantize(Decimal('0.01')),
        'costo_laser': costo_laser.quantize(Decimal('0.01')),
        'monto_total': monto_total,
    }


# ─────────────────────────────────────────
#  CLIENTES
# ─────────────────────────────────────────

@login_required
def lista_clientes(request):
    query = request.GET.get('q', '')
    clientes = Clientes.objects.all()
    if query:
        clientes = clientes.filter(
            Q(nombre__icontains=query) |
            Q(telefono__icontains=query) |
            Q(email__icontains=query)
        )
    return render(request, 'gestion/clientes_list.html', {
        'clientes': clientes,
        'query': query
    })


@login_required
def crear_cliente(request):
    if request.method == 'POST':
        Clientes.objects.create(
            nombre=request.POST.get('nombre'),
            telefono=request.POST.get('telefono'),
            email=request.POST.get('email'),
            direccion=request.POST.get('direccion')
        )
        return redirect('lista_clientes')
    return render(request, 'gestion/cliente_form.html')

@login_required
@user_passes_test(es_admin, login_url='/sin-permiso/')
def eliminar_cliente(request, pk):
    cliente = get_object_or_404(Clientes, pk=pk)
    
    # 1. Contar si el cliente tiene historial para evitar errores de integridad
    ventas_count = Ventas.objects.filter(id_cliente=cliente).count()
    cot_count = Cotizaciones.objects.filter(id_cliente=cliente).count()
    tiene_refs = ventas_count + cot_count

    if request.method == 'POST':
        if tiene_refs > 0:
            messages.error(request, f'No se puede eliminar a "{cliente.nombre}" porque tiene {ventas_count} venta(s) y {cot_count} cotización(es) asociada(s).')
            return redirect('lista_clientes')
            
        try:
            cliente.delete()
            messages.success(request, f'Cliente "{cliente.nombre}" eliminado correctamente.')
        except Exception as e:
            messages.error(request, f'No se pudo eliminar el cliente: {e}')
            
        return redirect('lista_clientes')

    # Si es GET, mostramos la pantalla de confirmación
    return render(request, 'gestion/cliente_confirm_delete.html', {
        'cliente': cliente,
        'tiene_refs': tiene_refs,
        'ventas_count': ventas_count,
        'cot_count': cot_count,
    })


# ─────────────────────────────────────────
#  MATERIALES
# ─────────────────────────────────────────

@login_required
def lista_materiales(request):
    query = request.GET.get('q', '')
    materiales = Materiales.objects.all()
    if query:
        materiales = materiales.filter(descripcion__icontains=query)
    materiales_bajos = sum(1 for m in materiales if m.stock_actual <= m.stock_minimo)
    return render(request, 'gestion/materiales_list.html', {
        'materiales':      materiales,
        'query':           query,
        'materiales_bajos': materiales_bajos,
    })


@login_required
def crear_material(request):
    if request.method == 'POST':
        try:
            largo = _decimal(request.POST.get('largo')) if request.POST.get('largo') else None
            ancho = _decimal(request.POST.get('ancho')) if request.POST.get('ancho') else None
            stock_actual = _entero(request.POST.get('stock'))
            stock_minimo = _entero(request.POST.get('stock_minimo'))
            if stock_actual < 0 or stock_minimo < 0 or (largo is not None and largo < 0) or (ancho is not None and ancho < 0):
                raise ValueError
        except (ValueError, ArithmeticError):
            messages.error(request, 'Revisa las medidas y el stock: deben ser números positivos (el stock, entero).')
            return render(request, 'gestion/material_form.html')

        Materiales.objects.create(
            descripcion=request.POST.get('descripcion'),
            largo=largo,
            ancho=ancho,
            stock_actual=stock_actual,
            stock_minimo=stock_minimo,
        )
        return redirect('lista_materiales')
    return render(request, 'gestion/material_form.html')


@login_required
@user_passes_test(es_admin, login_url='/sin-permiso/')
def eliminar_material(request, id):
    material = get_object_or_404(Materiales, pk=id)

    # Contar referencias activas en cotizaciones y detalles de venta
    cot_count   = Cotizaciones.objects.filter(id_material=material).count()
    det_count   = DetalleVenta.objects.filter(id_material=material).count()
    tiene_refs  = cot_count + det_count

    if request.method == 'POST':
        if tiene_refs:
            messages.error(request,
                f'No se puede eliminar "{material.descripcion}": '
                f'tiene {cot_count} cotización(es) y {det_count} venta(s) asociadas.')
            return redirect('lista_materiales')
        try:
            material.delete()
            messages.success(request, f'Material "{material.descripcion}" eliminado correctamente.')
        except Exception as e:
            messages.error(request, f'No se pudo eliminar: {e}')
        return redirect('lista_materiales')

    # GET → pantalla de confirmación
    return render(request, 'gestion/material_confirm_delete.html', {
        'material':   material,
        'tiene_refs': tiene_refs,
        'cot_count':  cot_count,
        'det_count':  det_count,
    })


# ─────────────────────────────────────────
#  INVENTARIO (Productos con precio fijo)
# ─────────────────────────────────────────

@login_required
def inventario_productos(request):
    """Muestra productos que tienen precio_fijo definido, con información de stock."""
    query = request.GET.get('q', '')
    productos = Productos.objects.filter(precio_fijo__isnull=False)
    
    if query:
        productos = productos.filter(
            Q(nombre__icontains=query) | 
            Q(detalle__icontains=query)
        )
    
    # Contar productos con stock bajo
    productos_bajos = sum(1 for p in productos if p.stock_actual <= p.stock_minimo and p.stock_minimo > 0)
    
    return render(request, 'gestion/inventario_list.html', {
        'productos': productos,
        'query': query,
        'productos_bajos': productos_bajos,
    })


@login_required
def editar_stock_producto(request, pk):
    """Permite editar el stock de un producto específico."""
    producto = get_object_or_404(Productos, pk=pk)
    
    if request.method == 'POST':
        try:
            stock_actual = _entero(request.POST.get('stock_actual'))
            stock_minimo = _entero(request.POST.get('stock_minimo'))
            if stock_actual < 0 or stock_minimo < 0:
                raise ValueError
        except ValueError:
            messages.error(request, 'El stock debe ser un número entero positivo.')
            return render(request, 'gestion/editar_stock.html', {'producto': producto})
        producto.stock_actual = stock_actual
        producto.stock_minimo = stock_minimo
        producto.save()
        messages.success(request, f'Stock de "{producto.nombre}" actualizado correctamente.')
        return redirect('inventario_productos')
    
    return render(request, 'gestion/editar_stock.html', {
        'producto': producto,
    })


# ─────────────────────────────────────────
#  PRODUCTOS
# ─────────────────────────────────────────

@login_required
def lista_productos(request):
    query = request.GET.get('q', '')  # Captura el texto del buscador
    productos = Productos.objects.all()
    
    if query:
        # Filtra por nombre o detalle (ignora mayúsculas/minúsculas)
        productos = productos.filter(
            Q(nombre__icontains=query) | 
            Q(detalle__icontains=query)
        )
        
    return render(request, 'gestion/productos_list.html', {
        'productos': productos,
        'query': query
    })


@login_required
def crear_producto(request):
    if request.method == 'POST':
        try:
            utilidad, precio_fijo = _datos_producto(request.POST)
        except ValueError as e:
            messages.error(request, str(e))
            return render(request, 'gestion/producto_form.html', {'accion': 'Crear'})

        # 🔴 REVISA AMBOS BOTONES
        foto_archivo = request.FILES.get('foto') or request.FILES.get('foto_camara')
        foto_path = None
        
        if foto_archivo:
            try:
                ext = _validar_imagen(foto_archivo)
                foto_path = default_storage.save(f"productos/{uuid.uuid4().hex}{ext}", foto_archivo)
            except ValueError as e:
                messages.error(request, str(e))
                return render(request, 'gestion/producto_form.html', {'accion': 'Crear'})

        Productos.objects.create(
            nombre=request.POST.get('nombre'),
            detalle=request.POST.get('detalle'),
            porcentaje_utilidad=utilidad,
            precio_fijo=precio_fijo,
            foto=foto_path,
        )
        return redirect('lista_productos')
    return render(request, 'gestion/producto_form.html', {'accion': 'Crear'})


@login_required
@user_passes_test(es_admin, login_url='/sin-permiso/')
def editar_producto(request, pk):
    producto = get_object_or_404(Productos, pk=pk)
    if request.method == 'POST':
        try:
            utilidad, precio_fijo = _datos_producto(request.POST)
        except ValueError as e:
            messages.error(request, str(e))
            return render(request, 'gestion/producto_form.html', {'accion': 'Editar', 'producto': producto})
        producto.nombre = request.POST.get('nombre')
        producto.detalle = request.POST.get('detalle')
        producto.porcentaje_utilidad = utilidad
        producto.precio_fijo = precio_fijo
        
        # 🔴 REVISA AMBOS BOTONES
        foto_archivo = request.FILES.get('foto') or request.FILES.get('foto_camara')
        
        if foto_archivo:
            try:
                ext = _validar_imagen(foto_archivo)
                if producto.foto:
                    try:
                        default_storage.delete(producto.foto)
                    except Exception:
                        pass
                producto.foto = default_storage.save(f"productos/{uuid.uuid4().hex}{ext}", foto_archivo)
            except ValueError as e:
                messages.error(request, str(e))
                return render(request, 'gestion/producto_form.html', {'accion': 'Editar', 'producto': producto})
                
        producto.save()
        return redirect('lista_productos')
    return render(request, 'gestion/producto_form.html',
                  {'accion': 'Editar', 'producto': producto})


@login_required
@user_passes_test(es_admin, login_url='/sin-permiso/')
def eliminar_producto(request, pk):
    producto = get_object_or_404(Productos, pk=pk)
    # DetalleVenta.id_producto es CASCADE: borrar el producto borraría renglones de ventas
    ventas_count = DetalleVenta.objects.filter(id_producto=producto).count()
    cot_count = Cotizaciones.objects.filter(id_producto=producto).count()
    if request.method == 'POST':
        if ventas_count or cot_count:
            messages.error(request,
                f'No se puede eliminar "{producto.nombre}": aparece en {ventas_count} '
                f'renglón(es) de venta y {cot_count} cotización(es).')
            return redirect('lista_productos')
        if producto.foto:
            try:
                default_storage.delete(producto.foto)
            except Exception:
                pass
        producto.delete()
        return redirect('lista_productos')
    return render(request, 'gestion/producto_confirm_delete.html',
                  {'producto': producto})


# ─────────────────────────────────────────
#  MÓDULO UNIFICADO: NUEVO PEDIDO
# ─────────────────────────────────────────

@login_required
def nuevo_pedido(request):
    clientes = Clientes.objects.all()
    productos = Productos.objects.all()
    materiales_tabulador = TabuladorCostos.objects.order_by('espesor_mm')

    if request.method == 'POST':
        
        if request.headers.get('Content-Type') == 'application/json':
            try:
                data = json.loads(request.body)

                # ── Validaciones antes de guardar nada ──
                carrito = data.get('carrito') or []
                if not carrito:
                    raise ValueError('El pedido no tiene artículos.')

                estatus = data.get('estatus') or 'pendiente'
                if estatus not in dict(Ventas.ESTATUS_CHOICES):
                    raise ValueError('Estatus no válido.')

                descuento = _decimal(data.get('descuento_porcentaje'))
                if not (Decimal('0') <= descuento <= Decimal('100')):
                    raise ValueError('El descuento debe estar entre 0 y 100 %.')

                monto_abonado = _decimal(data.get('monto_abonado'))
                if monto_abonado < 0:
                    raise ValueError('El abono no puede ser negativo.')

                # 1. Buscar cliente (Si viene vacío, se queda como None para "Público General")
                cliente_id = data.get('cliente_id')
                cliente = Clientes.objects.filter(pk=cliente_id).first() if cliente_id else None

                alertas_stock = []

                # Todo o nada: si un renglón falla (p. ej. sin stock) no queda
                # la venta a medias ni stock descontado.
                with transaction.atomic():
                    venta = Ventas.objects.create(
                        id_cliente=cliente,
                        monto_abonado=monto_abonado,
                        estatus=estatus,
                        fecha_entrega=data.get('fecha_entrega') or None,
                        descuento_porcentaje=descuento,
                        incluye_iva=bool(data.get('incluye_iva', False)),
                        atendio=request.user,
                        forma_pago=_forma_pago_valida(data.get('forma_pago')),
                    )

                    subtotal_bruto = Decimal('0')
                    for item in carrito:
                        producto = (Productos.objects.select_for_update()
                                    .filter(pk=item.get('producto_id')).first())
                        if not producto:
                            raise ValueError('Uno de los productos del pedido ya no existe.')

                        cantidad = _entero(item.get('cantidad'), 1)
                        if cantidad < 1:
                            raise ValueError('La cantidad debe ser al menos 1.')

                        # El precio puede venir del cálculo, del precio fijo o del
                        # precio manual del cajero; solo se exige que no sea negativo.
                        subtotal = _decimal(item.get('subtotal')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                        if subtotal < 0:
                            raise ValueError(f'El precio de "{producto.nombre}" no puede ser negativo.')
                        subtotal_bruto += subtotal

                        # Validar stock del producto con precio fijo
                        if producto.precio_fijo is not None and producto.stock_actual < cantidad:
                            raise ValueError(
                                f'Stock insuficiente para "{producto.nombre}". '
                                f'Disponible: {producto.stock_actual}, solicitado: {cantidad}.')

                        DetalleVenta.objects.create(
                            id_venta=venta,
                            id_producto=producto,
                            cantidad=cantidad,
                            largo_pza=_decimal(item.get('largo')),
                            ancho_pza=_decimal(item.get('ancho')),
                            espesor_mm=_decimal(item.get('espesor')),
                            minutos_lazer=int(_decimal(item.get('minutos_laser'))),
                            subtotal=subtotal,
                        )

                        # 3. Descontar stock del producto si tiene precio fijo
                        if producto.precio_fijo is not None:
                            producto.stock_actual -= cantidad
                            producto.save(update_fields=['stock_actual'])

                            if producto.stock_actual <= producto.stock_minimo:
                                alertas_stock.append({
                                    'nombre': producto.nombre,
                                    'actual': producto.stock_actual,
                                    'minimo': producto.stock_minimo,
                                })

                    # El abono no puede pasar del total (se tolera la diferencia
                    # de centavos por redondeo del navegador)
                    total = _total_venta(venta)
                    if monto_abonado > total:
                        if monto_abonado - total > Decimal('1.00'):
                            raise ValueError(
                                f'El abono (${monto_abonado}) es mayor al total del pedido '
                                f'(${total.quantize(Decimal("0.01"))}).')
                        venta.monto_abonado = total.quantize(Decimal('0.01'))
                        venta.save(update_fields=['monto_abonado'])

                return JsonResponse({
                    'ok': True,
                    'venta_id': venta.id_venta,
                    'alertas_stock': alertas_stock,
                })
            except (ValueError, ArithmeticError) as e:
                return JsonResponse({'ok': False, 'error': str(e) or 'Datos no válidos en el pedido.'})
            except Exception:
                logger.exception('Error al guardar el pedido')
                return JsonResponse({'ok': False, 'error': 'No se pudo guardar el pedido. Intenta de nuevo.'})

    return render(request, 'gestion/venta_directa.html', {
        'clientes': clientes,
        'productos': productos,
        'materiales_tabulador': materiales_tabulador,
        'tarifa_laser': _get_tarifa_laser(),
    })


# ─────────────────────────────────────────
#  VENTAS
# ─────────────────────────────────────────

def _total_venta(venta):
    """Calcula el total de una venta sin importar si es POS o cotización."""
    if venta.id_cotizacion_id:
        return venta.id_cotizacion.monto_total or Decimal('0')
    
    subtotal = sum(d.subtotal for d in venta.detalles.all()) or Decimal('0')
    desc = subtotal * (venta.descuento_porcentaje / Decimal('100'))
    neto = subtotal - desc
    iva = neto * Decimal('0.16') if venta.incluye_iva else Decimal('0')
    
    return neto + iva

def _cliente_nombre(venta):
    """Resuelve nombre del cliente para POS (id_cliente) y cotización legacy."""
    if venta.id_cotizacion_id and venta.id_cotizacion.id_cliente:
        return venta.id_cotizacion.id_cliente.nombre
    if venta.id_cliente_id:
        return venta.id_cliente.nombre
    return '—'

def _producto_nombre(venta):
    """Resuelve nombre del producto (uno o varios del carrito)."""
    if venta.id_cotizacion_id and venta.id_cotizacion.id_producto:
        return venta.id_cotizacion.id_producto.nombre
    detalles = list(venta.detalles.all())
    if len(detalles) == 1:
        return detalles[0].id_producto.nombre
    elif len(detalles) > 1:
        return f'{detalles[0].id_producto.nombre} +{len(detalles)-1} más'
    return '—'

def _forma_pago_valida(valor):
    """Devuelve la forma de pago si es una opción válida; si no, cadena vacía."""
    validas = {clave for clave, _ in Ventas.FORMA_PAGO_CHOICES}
    return valor if valor in validas else ''


def _desglose_venta(venta):
    """Renglones y resumen (subtotal, descuento, IVA) para el ticket detallado."""
    def _linea(producto, material, cantidad, largo, ancho, espesor, minutos, importe):
        cantidad = cantidad or 1
        largo = Decimal(largo or 0)
        ancho = Decimal(ancho or 0)
        importe = Decimal(importe or 0)
        return {
            'nombre': producto.nombre if producto else '—',
            'detalle': producto.detalle if producto else '',
            'material': material.descripcion if material else '',
            'medidas': f'{largo.normalize():f} × {ancho.normalize():f} cm' if largo > 0 and ancho > 0 else '',
            'area_m2': format((largo * ancho / Decimal('10000')).quantize(Decimal('0.0001')).normalize(), 'f') if largo > 0 and ancho > 0 else '',
            'espesor': format(Decimal(espesor).normalize(), 'f') if espesor else '',
            'minutos': minutos or 0,
            'cantidad': cantidad,
            'precio_unitario': (importe / cantidad).quantize(Decimal('0.01')),
            'importe': importe,
        }

    if venta.id_cotizacion_id:
        c = venta.id_cotizacion
        lineas = [_linea(c.id_producto, c.id_material, 1, c.largo_pza, c.ancho_pza,
                         c.espesor_mm, c.minutos_lazer, c.monto_total)]
        subtotal = c.monto_total or Decimal('0')
        return lineas, {'subtotal': subtotal, 'descuento': Decimal('0'), 'iva': Decimal('0'),
                        'descuento_pct': '0', 'total': subtotal}

    lineas = [
        _linea(d.id_producto, d.id_material, d.cantidad, d.largo_pza, d.ancho_pza,
               d.espesor_mm, d.minutos_lazer, d.subtotal)
        for d in venta.detalles.all()
    ]
    subtotal = sum(d.subtotal for d in venta.detalles.all()) or Decimal('0')
    descuento = subtotal * (venta.descuento_porcentaje / Decimal('100'))
    neto = subtotal - descuento
    iva = neto * Decimal('0.16') if venta.incluye_iva else Decimal('0')
    return lineas, {'subtotal': subtotal, 'descuento': descuento, 'iva': iva,
                    'descuento_pct': format(venta.descuento_porcentaje.normalize(), 'f'), 'total': neto + iva}

@login_required
def lista_ventas(request):
    # La limpieza de cotizaciones vencidas ya no se hace al abrir esta página:
    # se corre con `python manage.py limpiar_cotizaciones`
    ventas = Ventas.objects.select_related(
        'id_cotizacion__id_cliente',
        'id_cotizacion__id_producto',
        'id_cliente',
    ).prefetch_related('detalles__id_producto').order_by('-fecha_venta', '-id_venta')

    ESTATUS_COBRADO = ('pagada', 'entregada')
    total_ingresos = sum(
        _total_venta(v)
        for v in ventas
        if v.estatus in ESTATUS_COBRADO
    )

    resumen = {
        'total_ventas':   ventas.count(),
        'total_ingresos': total_ingresos,
        'pendientes':     ventas.filter(estatus='pendiente').count(),
        'en_produccion':  ventas.filter(estatus='en_produccion').count(),
        'entregadas':     ventas.filter(estatus='entregada').count(),
    }

    for v in ventas:
        v.total_calculado = _total_venta(v)
        v.cliente_nombre  = _cliente_nombre(v)
        v.producto_nombre = _producto_nombre(v)

    return render(request, 'gestion/ventas_list.html',
                  {'ventas': ventas, 'resumen': resumen})


@login_required
def detalle_venta(request, pk):
    venta = get_object_or_404(
        Ventas.objects.select_related(
            'id_cotizacion__id_cliente',
            'id_cotizacion__id_producto',
            'id_cotizacion__id_material',
            'id_cliente',
        ).prefetch_related('detalles__id_producto', 'detalles__id_material'),
        pk=pk
    )
    # Datos resueltos para el template (híbrido POS + cotización)
    venta.cliente_nombre  = _cliente_nombre(venta)
    venta.producto_nombre = _producto_nombre(venta)
    venta.total_calculado = _total_venta(venta)

    # Teléfono del cliente (para WhatsApp)
    if venta.id_cotizacion_id and venta.id_cotizacion.id_cliente:
        cliente_tel = venta.id_cotizacion.id_cliente.telefono or ''
    elif venta.id_cliente_id:
        cliente_tel = venta.id_cliente.telefono or ''
    else:
        cliente_tel = ''

    # Stepper de progreso
    orden = ['cotizacion','pendiente', 'en_produccion', 'pagada', 'entregada']
    iconos = ['📝','⏳', '🔧', '💰', '✅']
    labels = ['Cotización', 'Pendiente', 'En producción', 'Pagada', 'Entregada']
    idx_actual = orden.index(venta.estatus) if venta.estatus in orden else 0

    class Etapa:
        def __init__(self, activo, linea):
            self.activo = activo
            self.linea  = linea

    progreso = [
        (Etapa(i <= idx_actual, i < idx_actual), icono, label)
        for i, (icono, label) in enumerate(zip(iconos, labels))
    ]

    lineas, resumen = _desglose_venta(venta)

    return render(request, 'gestion/venta_detalle.html', {
        'venta':        venta,
        'cliente_tel':  cliente_tel,
        'progreso':     progreso,
        'lineas':       lineas,
        'resumen':      resumen,
        'whatsapp_url': '#',  # se reemplaza en JS con el mensaje dinámico
    })


@login_required
def actualizar_estatus_venta(request, pk):
    venta = get_object_or_404(Ventas, pk=pk)
    if request.method == 'POST':
        nuevo = request.POST.get('estatus')
        if nuevo in ['cotizacion','pendiente','en_produccion', 'pagada', 'entregada']:
            venta.estatus = nuevo
        fecha = request.POST.get('fecha_entrega')
        if fecha:
            venta.fecha_entrega = fecha
        venta.save()
    return redirect('detalle_venta', pk=pk)

@login_required
def actualizar_abono_venta(request, pk):
    venta = get_object_or_404(Ventas, pk=pk)
    if request.method == 'POST':
        nuevo_abono_str = request.POST.get('monto_abonado')
        try:
            nuevo_abono = _decimal(nuevo_abono_str)
            total_pedido = _total_venta(venta) # Utilizamos tu helper que suma los detalles

            if nuevo_abono < 0:
                messages.error(request, 'El abono no puede ser negativo.')
            # Validación: El abono no puede superar el total
            elif nuevo_abono > total_pedido:
                messages.error(request, f'No se puede registrar un abono (${nuevo_abono}) mayor al total del pedido (${total_pedido}).')
            else:
                venta.monto_abonado = nuevo_abono
                if 'forma_pago' in request.POST:
                    venta.forma_pago = _forma_pago_valida(request.POST.get('forma_pago'))
                venta.save()
                messages.success(request, 'Monto abonado actualizado correctamente.')
                
        except (ValueError, ArithmeticError):
            messages.error(request, 'El abono debe ser un número.')

    return redirect('detalle_venta', pk=pk)

# ─────────────────────────────────────────
#  AJAX: CREAR CLIENTE DESDE POS
# ─────────────────────────────────────────

@login_required
def crear_cliente_ajax(request):
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            nombre = data.get('nombre')
            
            if not nombre:
                return JsonResponse({'ok': False, 'error': 'El nombre es obligatorio'})

            # Crear el cliente en la base de datos
            nuevo_cliente = Clientes.objects.create(
                nombre=nombre,
                telefono=data.get('telefono'),
                email=data.get('email'),
                direccion=data.get('direccion')
            )
            
            # Devolver el ID y el nombre para que el Select2 lo pueda mostrar
            return JsonResponse({
                'ok': True, 
                'id_cliente': nuevo_cliente.id_cliente,
                'nombre': nuevo_cliente.nombre,
                'telefono': nuevo_cliente.telefono
            })
        except Exception:
            logger.exception('Error al crear cliente desde el POS')
            return JsonResponse({'ok': False, 'error': 'No se pudo crear el cliente.'})
            
    return JsonResponse({'ok': False, 'error': 'Método no permitido'})

# ─────────────────────────────────────────
#  DASHBOARD
# ─────────────────────────────────────────

def _get_total_venta_val(venta):
    """Total real de una venta: usa cotizacion legacy O suma DetalleVenta."""
    return float(_total_venta(venta))

@login_required
@user_passes_test(es_admin, login_url='/sin-permiso/')
def dashboard(request):
    hoy = timezone.localdate()
    ESTATUS_INGRESO = ('pagada', 'entregada')   # ambos cuentan como cobrado

    # Traer TODAS las ventas con sus detalles (para el cálculo híbrido)
    todas_ventas = (Ventas.objects
                    .select_related('id_cotizacion__id_producto',
                                    'id_cotizacion__id_cliente')
                    .prefetch_related('detalles__id_producto')
                    .order_by('fecha_venta'))

    # ── Calcular totales por venta en Python (híbrido POS + cotización) ───
    meses_data   = defaultdict(float)   # key: (year, month)
    semanas_data = defaultdict(float)   # key: (year, iso_week, week_start_date)
    anios_data   = defaultdict(float)   # key: year

    for v in todas_ventas:
        if v.estatus not in ESTATUS_INGRESO:
            continue
        if not v.fecha_venta:
            continue
        total = _get_total_venta_val(v)
        y  = v.fecha_venta.year
        m  = v.fecha_venta.month
        iso_week = v.fecha_venta.isocalendar()[1]
        # Inicio de semana (lunes)
        week_start = v.fecha_venta - datetime.timedelta(days=v.fecha_venta.weekday())

        meses_data[(y, m)]              += total
        semanas_data[(y, iso_week, week_start)] += total
        anios_data[y]                   += total

    # ── Construir dicts para los pickers ─────────────────────────────────
    MESES_ES = ['Ene','Feb','Mar','Abr','May','Jun','Jul','Ago','Sep','Oct','Nov','Dic']

    meses_por_anio = {}
    for (y, m), total in sorted(meses_data.items()):
        key = str(y)
        if key not in meses_por_anio:
            meses_por_anio[key] = {'labels': [], 'data': []}
        label = f"{MESES_ES[m-1]} {y}"
        meses_por_anio[key]['labels'].append(label)
        meses_por_anio[key]['data'].append(round(total, 2))

    semanas_por_anio = {}
    for (y, wn, ws), total in sorted(semanas_data.items()):
        key = str(y)
        if key not in semanas_por_anio:
            semanas_por_anio[key] = {'labels': [], 'data': []}
        semanas_por_anio[key]['labels'].append(f"Semana {wn} ({ws.strftime('%d/%m')})")
        semanas_por_anio[key]['data'].append(round(total, 2))

    labels_anio = [str(y) for y in sorted(anios_data.keys())]
    data_anio   = [round(anios_data[int(y)], 2) for y in labels_anio]

    # ── KPIs ─────────────────────────────────────────────────────────────
    inicio_mes = hoy.replace(day=1)
    ingresos_mes   = sum(_get_total_venta_val(v) for v in todas_ventas
                         if v.estatus in ESTATUS_INGRESO and v.fecha_venta and v.fecha_venta >= inicio_mes)
    ingresos_total = sum(_get_total_venta_val(v) for v in todas_ventas
                         if v.estatus in ESTATUS_INGRESO)

    kpis = {
        'ingresos_mes':    Decimal(str(round(ingresos_mes, 2))),
        'ventas_mes':      sum(1 for v in todas_ventas if v.fecha_venta and v.fecha_venta >= inicio_mes),
        'ingresos_total':  Decimal(str(round(ingresos_total, 2))),
        'ventas_total':    todas_ventas.count(),
        'clientes_total':  Clientes.objects.count(),
        'cotizaciones_mes': Cotizaciones.objects.filter(fecha__gte=inicio_mes).count(),
    }

    # ── Pedidos activos (pendiente + en producción) ───────────────────────
    pedidos_activos_qs = (Ventas.objects
                          .filter(estatus__in=['pagada', 'en_produccion'])
                          .select_related('id_cotizacion__id_cliente',
                                          'id_cotizacion__id_producto',
                                          'id_cliente')
                          .prefetch_related('detalles__id_producto')
                          .order_by('fecha_entrega', 'id_venta'))

    # Enriquecer con nombre de cliente/producto usando helpers compartidos
    pedidos_activos = []
    for v in pedidos_activos_qs:
        v.cliente_nombre  = _cliente_nombre(v)
        v.producto_nombre = _producto_nombre(v)
        pedidos_activos.append(v)

    anio_actual = str(hoy.year)

    return render(request, 'gestion/dashboard.html', {
        'kpis':             kpis,
        'pedidos_activos':  pedidos_activos,
        'anio_actual':      anio_actual,
        'meses_por_anio':   json.dumps(meses_por_anio),
        'semanas_por_anio': json.dumps(semanas_por_anio),
        'labels_anio':      json.dumps(labels_anio),
        'data_anio':        json.dumps(data_anio),
    })


@login_required
def nueva_cotizacion(request):
    clientes = Clientes.objects.all()
    productos = Productos.objects.all()
    materiales_tabulador = TabuladorCostos.objects.order_by('espesor_mm') # Para el nuevo select
    
    return render(request, 'gestion/cotizacion_form.html', {
        'clientes': clientes,
        'productos': productos,
        'materiales_tabulador': materiales_tabulador,
        'tarifa_laser': _get_tarifa_laser(),
    })


# ─────────────────────────────────────────
#  CONFIGURACIÓN DE PRECIOS
# ─────────────────────────────────────────

@login_required
@user_passes_test(es_admin, login_url='/sin-permiso/')
def configuracion_precios(request):
    config = ConfiguracionPrecios.get_config()
    productos = Productos.objects.all()
    tabuladores = TabuladorCostos.objects.order_by('espesor_mm')

    if request.method == 'POST':
        accion = request.POST.get('accion')
        post = request.POST

        def numero(campo, entero=False):
            valor = _entero(post.get(campo), None) if entero else _decimal(post.get(campo), default='-1')
            if valor is None or valor < 0:
                raise ValueError
            return valor

        try:
            if accion == 'tarifa_laser':
                config.tarifa_laser_minuto = numero('tarifa_laser_minuto')
                config.save()
            elif accion == 'utilidad_producto':
                Productos.objects.filter(pk=post.get('producto_id')).update(
                    porcentaje_utilidad=numero('porcentaje_utilidad', entero=True))
            elif accion == 'factor_costo':
                TabuladorCostos.objects.filter(pk=post.get('tabulador_id')).update(
                    factor_costo=numero('factor_costo'))
            elif accion == 'nuevo_tabulador':
                TabuladorCostos.objects.create(
                    espesor_mm=numero('espesor_mm', entero=True),
                    factor_costo=numero('factor_costo_nuevo'))
            elif accion == 'eliminar_tabulador':
                TabuladorCostos.objects.filter(pk=post.get('tabulador_id')).delete()
                messages.success(request, 'Espesor eliminado correctamente.')
        except (ValueError, ArithmeticError):
            messages.error(request, 'Revisa los valores: deben ser números positivos.')

        return redirect('configuracion_precios')

    return render(request, 'gestion/configuracion_precios.html', {
        'config': config, 'productos': productos, 'tabuladores': tabuladores,
    })

@login_required
def pantalla_pendientes(request):
    # Traemos los mismos pedidos activos que el Dashboard
    pedidos_activos_qs = (Ventas.objects
                          .filter(estatus__in=['pagada', 'en_produccion'])
                          .select_related('id_cotizacion__id_cliente',
                                          'id_cotizacion__id_producto',
                                          'id_cliente')
                          .prefetch_related('detalles__id_producto')
                          .order_by('fecha_entrega', 'id_venta'))

    pedidos_activos = []
    for v in pedidos_activos_qs:
        v.cliente_nombre  = _cliente_nombre(v)
        v.producto_nombre = _producto_nombre(v)
        pedidos_activos.append(v)

    return render(request, 'gestion/pantalla_pendientes.html', {
        'pedidos_activos': pedidos_activos,
    })