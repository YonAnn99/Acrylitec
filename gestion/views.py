import os
import re
import secrets
import uuid
import datetime
import json
import logging
from types import SimpleNamespace
from urllib.parse import quote, urlparse
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from django.shortcuts import render, redirect, get_object_or_404
from django.http import Http404, JsonResponse
from django.views.static import serve
from django.templatetags.static import static
from django.views.decorators.cache import cache_control
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.conf import settings
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import F, Q
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import Group, Permission, User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.urls import reverse
from django.utils import timezone
from django.utils.dateformat import format as formato_fecha

from .models import (
    Materiales, Clientes, Cotizaciones, Productos, FotoProducto,
    TabuladorCostos, Ventas, ConfiguracionPrecios, DetalleVenta, PermisoSistema,
    ConfiguracionTicket,
)

logger = logging.getLogger(__name__)


# ── Estatus de las ventas ──
ESTATUS_ORDEN = [clave for clave, _ in Ventas.ESTATUS_CHOICES]
# Ventas que ya cuentan como cobradas (Terminado va después de Pagada)
ESTATUS_COBRADO = ('pagada', 'terminado', 'entregada')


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


# ── App instalable (PWA) ────────────────────────────────────
# Públicas a propósito: no muestran datos, y el navegador las pide sin sesión.
def manifest(request):
    iconos = [
        {'src': static('gestion/img/pwa/icon-192.png'), 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any'},
        {'src': static('gestion/img/pwa/icon-512.png'), 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any'},
        {'src': static('gestion/img/pwa/icon-maskable-512.png'), 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
    ]
    datos = {
        'name': 'Acrylitec — Gestión',
        'short_name': 'Acrylitec',
        'description': 'Ventas, pedidos e inventario del taller Acrylitec.',
        'lang': 'es-MX',
        'id': '/',
        'start_url': '/',
        'scope': '/',
        'display': 'standalone',
        'background_color': '#000000',  # pantalla de arranque, igual que el ícono
        'theme_color': '#F7F6F3',
        'icons': iconos,
        'shortcuts': [
            {'name': 'Nueva venta', 'url': '/pedidos/nuevo/', 'icons': iconos[:1]},
            {'name': 'Ventas', 'url': '/ventas/', 'icons': iconos[:1]},
        ],
    }
    return JsonResponse(datos, content_type='application/manifest+json',
                        json_dumps_params={'ensure_ascii': False})


@cache_control(no_cache=True)
def service_worker(request):
    # Servido desde la raíz para que controle todo el sitio
    return render(request, 'gestion/sw.js', {
        'iconos': [static(f'gestion/img/pwa/{n}') for n in ('icon-192.png', 'icon-512.png', 'favicon-32.png')],
    }, content_type='application/javascript')


def offline(request):
    return render(request, 'gestion/offline.html')


# ── Helpers de rol ──────────────────────────────────────────
def es_admin(user):
    return user.is_authenticated and (
        user.is_superuser or user.groups.filter(name='Administrador').exists()
    )


# Permisos extra que el admin puede darle a un cajero (ver PermisoSistema)
PERMISOS_SISTEMA = [codigo for codigo, _ in PermisoSistema._meta.permissions]


def puede(user, permiso):
    """El administrador puede todo; el cajero, solo los permisos extra que se le dieron."""
    return es_admin(user) or (user.is_authenticated and user.has_perm(f'gestion.{permiso}'))


def requiere_permiso(permiso):
    return user_passes_test(lambda u: puede(u, permiso), login_url='/sin-permiso/')


def oculta_montos(user, venta):
    """Los montos de un paquete de Mercado Libre solo los ve quien tiene el permiso."""
    return venta.canal == 'mercado_libre' and not puede(user, 'ver_mercado_libre')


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
         if puede(request.user, 'ver_dashboard'):
            return redirect('dashboard')
         else:
             return redirect('lista_ventas')
    if request.method == 'POST':
        username = (request.POST.get('username') or '').strip()
        password = request.POST.get('password')
        user = authenticate(request, username=username, password=password)
        if user is None and '@' in username:
            # También se puede entrar con el correo, si es de un solo usuario
            cuentas = list(User.objects.filter(email__iexact=username)[:2])
            if len(cuentas) == 1:
                user = authenticate(request, username=cuentas[0].username, password=password)
        if user:
            login(request, user)
            if not request.POST.get('recordar'):
                request.session.set_expiry(0)  # la sesión termina al cerrar el navegador
            if puede(user, 'ver_dashboard'):
                return redirect('dashboard')
            else:
                return redirect('lista_ventas')
        # Antes el mensaje se asignaba al abrir la página (GET) y nunca al fallar
        error = 'Usuario o contraseña incorrectos.'

    return render(request, 'gestion/login.html', {
        'error': error,
        'usuario': (request.POST.get('username') or '').strip()[:150] if request.method == 'POST' else '',
        'anio': timezone.localdate().year,
    })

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
    return render(request, 'gestion/cliente_form.html', {'accion': 'Crear'})


@login_required
def editar_cliente(request, pk):
    cliente = get_object_or_404(Clientes, pk=pk)
    if request.method == 'POST':
        nombre = (request.POST.get('nombre') or '').strip()
        if not nombre:
            messages.error(request, 'El nombre del cliente es obligatorio.')
            return render(request, 'gestion/cliente_form.html', {'accion': 'Editar', 'cliente': cliente})
        cliente.nombre = nombre
        cliente.telefono = request.POST.get('telefono')
        cliente.email = request.POST.get('email')
        cliente.direccion = request.POST.get('direccion')
        cliente.save()
        messages.success(request, f'Cliente "{cliente.nombre}" actualizado correctamente.')
        return redirect('lista_clientes')
    return render(request, 'gestion/cliente_form.html', {'accion': 'Editar', 'cliente': cliente})

@login_required
@requiere_permiso('eliminar_clientes')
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
@requiere_permiso('eliminar_materiales')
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


# ── Fotos del producto (galería) ──
def _borrar_archivo(ruta):
    if not ruta:
        return
    try:
        default_storage.delete(ruta)
    except Exception:
        logger.warning('No se pudo borrar la foto %s', ruta)


def _guardar_galeria(request, producto):
    """Aplica el orden que manda el formulario (campo "galeria", JSON) con las fotos nuevas.

    galeria = [{"id": 12}, {"nueva": 0}, ...]; la primera es la principal.
    Lanza ValueError si algo no es válido; en ese caso no cambia nada.
    """
    try:
        orden = json.loads(request.POST.get('galeria') or '[]')
        if not isinstance(orden, list):
            raise ValueError
    except ValueError:
        raise ValueError('No se pudieron leer las fotos. Intenta de nuevo.')
    if len(orden) > FotoProducto.MAXIMO:
        raise ValueError(f'Máximo {FotoProducto.MAXIMO} fotos por producto.')

    nuevas = request.FILES.getlist('fotos_nuevas')
    existentes = {f.pk: f for f in producto.fotos.all()} if producto.pk else {}
    usadas, plan = set(), []
    for item in orden:
        if not isinstance(item, dict):
            raise ValueError('No se pudieron leer las fotos. Intenta de nuevo.')
        if 'id' in item:
            foto = existentes.get(item['id']) if isinstance(item['id'], int) else None
            if foto is None or foto.pk in usadas:
                raise ValueError('Una de las fotos ya no existe. Recarga la página.')
            usadas.add(foto.pk)
            plan.append(foto)
        elif 'nueva' in item:
            i = item['nueva']
            if not isinstance(i, int) or not 0 <= i < len(nuevas):
                raise ValueError('Falta una de las fotos nuevas. Vuelve a agregarla.')
            _validar_imagen(nuevas[i])
            plan.append(nuevas[i])
        else:
            raise ValueError('No se pudieron leer las fotos. Intenta de nuevo.')

    guardadas = []  # archivos nuevos ya escritos, para limpiarlos si algo falla
    try:
        with transaction.atomic():
            if not producto.pk:
                producto.save()
            quedan = []
            for n, cosa in enumerate(plan):
                if isinstance(cosa, FotoProducto):
                    cosa.orden = n
                    cosa.save(update_fields=['orden'])
                    quedan.append(cosa)
                else:
                    ext = os.path.splitext(cosa.name)[1].lower() or '.jpg'
                    ruta = default_storage.save(f"productos/{uuid.uuid4().hex}{ext}", cosa)
                    guardadas.append(ruta)
                    quedan.append(FotoProducto.objects.create(id_producto=producto, archivo=ruta, orden=n))
            quitadas = [f for pk, f in existentes.items() if pk not in usadas]
            FotoProducto.objects.filter(pk__in=[f.pk for f in quitadas]).delete()
            producto.foto = quedan[0].archivo if quedan else None
            producto.save()
    except Exception:
        for ruta in guardadas:
            _borrar_archivo(ruta)
        raise
    # Los archivos de las fotos quitadas se borran hasta que todo quedó guardado
    for f in quitadas:
        if not FotoProducto.objects.filter(archivo=f.archivo).exists():
            _borrar_archivo(f.archivo)


def _guardar_foto_unica(request, producto):
    """Formulario sin JavaScript: la foto subida reemplaza a la principal."""
    archivo = request.FILES.get('foto') or request.FILES.get('foto_camara')
    if not archivo:
        if not producto.pk:
            producto.save()
        return
    ext = _validar_imagen(archivo)
    anterior = producto.foto
    producto.foto = default_storage.save(f"productos/{uuid.uuid4().hex}{ext}", archivo)
    producto.save()
    principal = producto.fotos.first()
    if principal:
        principal.archivo = producto.foto
        principal.save(update_fields=['archivo'])
    else:
        FotoProducto.objects.create(id_producto=producto, archivo=producto.foto, orden=0)
    if anterior and anterior != producto.foto:
        _borrar_archivo(anterior)


def _guardar_fotos(request, producto):
    if 'galeria' in request.POST:
        _guardar_galeria(request, producto)
    else:
        _guardar_foto_unica(request, producto)


def _contexto_producto(accion, producto=None, datos=None):
    return {
        'accion': accion, 'producto': producto, 'datos': datos,
        'fotos': list(producto.fotos.all()) if producto and producto.pk else [],
        'max_fotos': FotoProducto.MAXIMO,
    }


@login_required
def crear_producto(request):
    if request.method == 'POST':
        # Si algo falla, el formulario vuelve con lo que ya se había escrito
        contexto_error = _contexto_producto('Crear', datos=request.POST)
        try:
            utilidad, precio_fijo = _datos_producto(request.POST)
        except ValueError as e:
            messages.error(request, str(e))
            return render(request, 'gestion/producto_form.html', contexto_error)
        try:
            stock_actual = _entero(request.POST.get('stock_actual'))
            stock_minimo = _entero(request.POST.get('stock_minimo'))
            if stock_actual < 0 or stock_minimo < 0:
                raise ValueError
        except ValueError:
            messages.error(request, 'El stock debe ser un número entero positivo.')
            return render(request, 'gestion/producto_form.html', contexto_error)

        producto = Productos(
            nombre=request.POST.get('nombre'),
            detalle=request.POST.get('detalle'),
            porcentaje_utilidad=utilidad,
            precio_fijo=precio_fijo,
            stock_actual=stock_actual,
            stock_minimo=stock_minimo,
        )
        try:
            with transaction.atomic():
                _guardar_fotos(request, producto)
        except ValueError as e:
            messages.error(request, str(e))
            return render(request, 'gestion/producto_form.html', contexto_error)
        return redirect('lista_productos')
    return render(request, 'gestion/producto_form.html', _contexto_producto('Crear'))


@login_required
@requiere_permiso('editar_productos')
def editar_producto(request, pk):
    producto = get_object_or_404(Productos, pk=pk)
    if request.method == 'POST':
        try:
            utilidad, precio_fijo = _datos_producto(request.POST)
        except ValueError as e:
            messages.error(request, str(e))
            return render(request, 'gestion/producto_form.html', _contexto_producto('Editar', producto))
        producto.nombre = request.POST.get('nombre')
        producto.detalle = request.POST.get('detalle')
        producto.porcentaje_utilidad = utilidad
        producto.precio_fijo = precio_fijo
        
        try:
            with transaction.atomic():
                producto.save()
                _guardar_fotos(request, producto)
        except ValueError as e:
            messages.error(request, str(e))
            producto.refresh_from_db()
            return render(request, 'gestion/producto_form.html', _contexto_producto('Editar', producto))
        return redirect('lista_productos')
    return render(request, 'gestion/producto_form.html', _contexto_producto('Editar', producto))


@login_required
@requiere_permiso('eliminar_productos')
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
        archivos = {producto.foto, *producto.fotos.values_list('archivo', flat=True)} - {None, ''}
        producto.delete()
        for ruta in archivos:
            _borrar_archivo(ruta)
        return redirect('lista_productos')
    return render(request, 'gestion/producto_confirm_delete.html',
                  {'producto': producto})


# ─────────────────────────────────────────
#  MÓDULO UNIFICADO: NUEVO PEDIDO
# ─────────────────────────────────────────

def _venta_editable(venta):
    """Se puede editar en el POS si no está entregada y tiene renglones (no es del modelo viejo)."""
    return venta.estatus != 'entregada' and (venta.detalles.exists() or not venta.id_cotizacion_id)


def _guardar_pedido(request, data, venta=None):
    """
    Crea la venta (venta=None) o reemplaza la que se está editando.
    Todo o nada: si un renglón falla (p. ej. sin stock) no queda la venta
    a medias ni stock movido. Lanza ValueError con un mensaje para el usuario.
    """
    # ── Validaciones antes de guardar nada ──
    carrito = data.get('carrito') or []
    if not carrito:
        raise ValueError('El pedido no tiene artículos.')

    estatus = data.get('estatus') or 'cotizacion'
    if estatus not in dict(Ventas.ESTATUS_CHOICES):
        raise ValueError('Estatus no válido.')

    descuento = _decimal(data.get('descuento_porcentaje'))
    if not (Decimal('0') <= descuento <= Decimal('100')):
        raise ValueError('El descuento debe estar entre 0 y 100 %.')

    monto_abonado = _decimal(data.get('monto_abonado'))
    if monto_abonado < 0:
        raise ValueError('El abono no puede ser negativo.')

    # Si viene vacío, se queda como None para "Público General"
    cliente_id = data.get('cliente_id')
    cliente = Clientes.objects.filter(pk=cliente_id).first() if cliente_id else None

    alertas_stock = []

    with transaction.atomic():
        campos = dict(
            id_cliente=cliente,
            monto_abonado=monto_abonado,
            estatus=estatus,
            fecha_entrega=data.get('fecha_entrega') or None,
            descuento_porcentaje=descuento,
            incluye_iva=bool(data.get('incluye_iva', False)),
            forma_pago=_forma_pago_valida(data.get('forma_pago')),
        )
        if venta is None:
            venta = Ventas.objects.create(atendio=request.user, **campos)
        else:
            # Se vuelve a leer bloqueada para que nadie la cambie a la vez
            venta = Ventas.objects.select_for_update().get(pk=venta.pk)
            if not _venta_editable(venta):
                raise ValueError('Esta venta ya fue entregada y no se puede editar.')
            # Devolver al inventario lo que tenía la venta antes de editarla
            for det in venta.detalles.all():
                producto = Productos.objects.select_for_update().filter(pk=det.id_producto_id).first()
                if producto and producto.precio_fijo is not None:
                    producto.stock_actual += det.cantidad
                    producto.save(update_fields=['stock_actual'])
            venta.detalles.all().delete()
            for campo, valor in campos.items():
                setattr(venta, campo, valor)
            venta.save()  # "Atendió" y la fecha de registro no cambian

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

            # Validar stock del producto con precio fijo
            if producto.precio_fijo is not None and producto.stock_actual < cantidad:
                raise ValueError(
                    f'Stock insuficiente para "{producto.nombre}". '
                    f'Disponible: {producto.stock_actual}, solicitado: {cantidad}.')

            alto = _decimal(item.get('alto') or 0)
            if alto < 0:
                raise ValueError('El alto no puede ser negativo.')

            DetalleVenta.objects.create(
                id_venta=venta,
                id_producto=producto,
                cantidad=cantidad,
                largo_pza=_decimal(item.get('largo')),
                ancho_pza=_decimal(item.get('ancho')),
                alto_pza=alto if alto > 0 else None,
                espesor_mm=_decimal(item.get('espesor')),
                minutos_lazer=int(_decimal(item.get('minutos_laser'))),
                subtotal=subtotal,
            )

            # Descontar stock del producto si tiene precio fijo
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

    return venta, alertas_stock


def _respuesta_pedido(request, venta=None):
    """Recibe el JSON del POS y responde {'ok': ...} (nuevo pedido o edición)."""
    try:
        data = json.loads(request.body)
        venta, alertas_stock = _guardar_pedido(request, data, venta)
        return JsonResponse({'ok': True, 'venta_id': venta.id_venta, 'alertas_stock': alertas_stock})
    except (ValueError, ArithmeticError) as e:
        return JsonResponse({'ok': False, 'error': str(e) or 'Datos no válidos en el pedido.'})
    except Exception:
        logger.exception('Error al guardar el pedido')
        return JsonResponse({'ok': False, 'error': 'No se pudo guardar el pedido. Intenta de nuevo.'})


def _contexto_pos(venta=None):
    productos = list(Productos.objects.all())
    # Al editar, las piezas que ya tiene la venta también están disponibles
    reservado = defaultdict(int)
    if venta is not None:
        for det in venta.detalles.all():
            reservado[det.id_producto_id] += det.cantidad
    for p in productos:
        p.stock_pos = p.stock_actual + reservado[p.pk]
    return {
        'clientes': Clientes.objects.all(),
        'productos': productos,
        'materiales_tabulador': TabuladorCostos.objects.order_by('espesor_mm'),
        'tarifa_laser': _get_tarifa_laser(),
    }


@login_required
def nuevo_pedido(request):
    if request.method == 'POST' and request.headers.get('Content-Type') == 'application/json':
        return _respuesta_pedido(request)
    return render(request, 'gestion/venta_directa.html', _contexto_pos())


@login_required
def editar_venta(request, pk):
    """Abre la venta en el punto de venta para cambiarla (mientras no esté entregada)."""
    venta = get_object_or_404(Ventas, pk=pk)
    if venta.canal == 'mercado_libre':
        if request.method == 'POST':
            return JsonResponse({'ok': False, 'error': 'Este paquete de Mercado Libre se edita en su propia pantalla.'})
        return redirect('editar_paquete_ml', pk=pk)
    if not _venta_editable(venta):
        msg = ('Esta venta ya fue entregada y no se puede editar.' if venta.estatus == 'entregada'
               else 'Esta venta es del formato anterior y no se puede editar en el punto de venta.')
        if request.method == 'POST':
            return JsonResponse({'ok': False, 'error': msg})
        messages.error(request, msg)
        return redirect('detalle_venta', pk=pk)

    if request.method == 'POST' and request.headers.get('Content-Type') == 'application/json':
        return _respuesta_pedido(request, venta)

    carrito = [{
        'producto_id': det.id_producto_id,
        'producto_nombre': det.id_producto.nombre,
        'producto_detalle': det.id_producto.detalle or '',
        'largo': float(det.largo_pza or 0),
        'ancho': float(det.ancho_pza or 0),
        'alto': float(det.alto_pza or 0),
        'espesor': float(det.espesor_mm or 0),
        'minutos_laser': det.minutos_lazer or 0,
        'cantidad': det.cantidad,
        'subtotal': float(det.subtotal),
    } for det in venta.detalles.select_related('id_producto').order_by('id_detalle')]

    contexto = _contexto_pos(venta)
    contexto.update({
        'venta_edicion': venta,
        'pedido_inicial': {
            'carrito': carrito,
            'cliente_id': venta.id_cliente_id or '',
            'monto_abonado': str(venta.monto_abonado or 0),
            'forma_pago': venta.forma_pago or 'efectivo',
            'estatus': venta.estatus,
            'fecha_entrega': venta.fecha_entrega.isoformat() if venta.fecha_entrega else '',
            'descuento_porcentaje': str(venta.descuento_porcentaje or 0),
            'incluye_iva': bool(venta.incluye_iva),
        },
    })
    return render(request, 'gestion/venta_directa.html', contexto)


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
    def _linea(producto, material, cantidad, largo, ancho, espesor, minutos, importe, alto=None):
        cantidad = cantidad or 1
        largo = Decimal(largo or 0)
        ancho = Decimal(ancho or 0)
        alto = Decimal(alto or 0)
        medidas = ''
        if largo > 0 and ancho > 0:
            medidas = f'{largo.normalize():f} × {ancho.normalize():f}'
            if alto > 0:
                medidas += f' × {alto.normalize():f}'
            medidas += ' cm'
        importe = Decimal(importe or 0)
        return {
            'nombre': producto.nombre if producto else '—',
            'detalle': producto.detalle if producto else '',
            'material': material.descripcion if material else '',
            'medidas': medidas,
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
               d.espesor_mm, d.minutos_lazer, d.subtotal, d.alto_pza)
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
    from .views_ml import CANALES_FILTRO, PERIODOS, filtrar_ventas, resumen_ml
    ventas, filtros = filtrar_ventas(request, ventas)
    ve_ml = puede(request.user, 'ver_mercado_libre')

    total_ingresos = sum(
        _total_venta(v)
        for v in ventas
        if v.estatus in ESTATUS_COBRADO and (ve_ml or v.canal != 'mercado_libre')
    )

    resumen = {
        'total_ventas':   ventas.count(),
        'total_ingresos': total_ingresos,
        'terminadas':     ventas.filter(estatus='terminado').count(),
        'en_produccion':  ventas.filter(estatus='en_produccion').count(),
        'entregadas':     ventas.filter(estatus='entregada').count(),
    }

    for v in ventas:
        v.total_calculado = _total_venta(v)
        v.cliente_nombre  = _cliente_nombre(v)
        v.producto_nombre = _producto_nombre(v)
        v.sin_montos = v.canal == 'mercado_libre' and not ve_ml

    return render(request, 'gestion/ventas_list.html', {
        'ventas': ventas, 'resumen': resumen, 'filtros': filtros,
        'periodos': PERIODOS, 'canales': CANALES_FILTRO, 'estados_envio': Ventas.ESTADOS_ENVIO,
        'resumen_ml': resumen_ml(ventas) if ve_ml and filtros['canal'] == 'mercado_libre' else None,
    })


def _venta_con_ticket(pk):
    """Venta con lo que necesitan el detalle y el ticket térmico (híbrido POS + cotización)."""
    venta = get_object_or_404(
        Ventas.objects.select_related(
            'id_cotizacion__id_cliente',
            'id_cotizacion__id_producto',
            'id_cotizacion__id_material',
            'id_cliente',
            'atendio',
        ).prefetch_related('detalles__id_producto', 'detalles__id_material'),
        pk=pk
    )
    venta.cliente_nombre  = _cliente_nombre(venta)
    venta.producto_nombre = _producto_nombre(venta)
    venta.total_calculado = _total_venta(venta)

    # Teléfono del cliente (para WhatsApp y el ticket)
    if venta.id_cotizacion_id and venta.id_cotizacion.id_cliente:
        cliente_tel = venta.id_cotizacion.id_cliente.telefono or ''
    elif venta.id_cliente_id:
        cliente_tel = venta.id_cliente.telefono or ''
    else:
        cliente_tel = ''
    return venta, cliente_tel


def _dinero(valor):
    return f'${Decimal(valor or 0):,.2f}'


QR_TEXTO_PREDETERMINADO = {
    'whatsapp': 'Escríbenos por WhatsApp',
    'enlace': 'Escanéame',
    'pedido': 'Consulta el estado de tu pedido',
}


def _whatsapp_negocio(cfg):
    """Número para wa.me: solo dígitos; a 10 dígitos (México) se le antepone 52."""
    digitos = re.sub(r'\D', '', cfg.whatsapp or cfg.telefono or '')
    if len(digitos) == 10:
        digitos = '52' + digitos
    return digitos


def _normalizar_enlace(texto):
    """Agrega https:// si falta; devuelve '' si no es un enlace web válido."""
    texto = (texto or '').strip()
    if not texto:
        return ''
    if '://' not in texto:
        texto = 'https://' + texto
    partes = urlparse(texto)
    if partes.scheme not in ('http', 'https') or '.' not in partes.netloc:
        return ''
    return texto


def _token_venta(venta):
    """Código secreto de la venta para su página pública; se crea la primera vez."""
    if not venta.token_publico:
        venta.token_publico = secrets.token_urlsafe(16)
        Ventas.objects.filter(pk=venta.pk).update(token_publico=venta.token_publico)
    return venta.token_publico


QR_ESTATUS = Ventas.ESTATUS_CHOICES


def _qr_tipo_para(venta, cfg):
    """Qué QR lleva el ticket de esta venta: fijo o según su estatus."""
    if cfg.qr_tipo == 'estatus':
        return getattr(cfg, f'qr_{venta.estatus}', 'ninguno')
    return cfg.qr_tipo


def _qr_tipos_usados(cfg):
    """Destinos de QR que realmente se usan con la configuración (para validar)."""
    if cfg.qr_tipo == 'estatus':
        return {getattr(cfg, f'qr_{e}') for e, _ in QR_ESTATUS}
    return {cfg.qr_tipo}


def _qr_url(request, venta, cfg, token=None):
    """Lo que abre el QR del ticket, según Configuración → Ticket ('' = sin QR)."""
    tipo = _qr_tipo_para(venta, cfg)
    if tipo == 'whatsapp':
        numero = _whatsapp_negocio(cfg)
        if not numero:
            return ''
        texto = f'Hola, mi pedido es VTA-{venta.id_venta:04d}'
        return f'https://wa.me/{numero}?text={quote(texto)}'
    if tipo == 'enlace':
        return _normalizar_enlace(cfg.qr_enlace)
    if tipo == 'pedido':
        token = token or _token_venta(venta)
        return request.build_absolute_uri(reverse('pedido_publico', args=[token]))
    return ''


def _qr_texto(venta, cfg):
    tipo = _qr_tipo_para(venta, cfg)
    return getattr(cfg, f'qr_texto_{tipo}', '') or QR_TEXTO_PREDETERMINADO.get(tipo, '')


def _qr_imagen(url):
    """PNG del QR como data URI (sirve para pantalla, impresión y la imagen de WhatsApp)."""
    if not url:
        return ''
    import segno
    return segno.make(url, error='m').png_data_uri(scale=8, border=2)


def _ticket_datos(venta, cliente_tel, lineas, resumen, cfg, qr_url=''):
    """
    Ticket ya armado según ConfiguracionTicket. Lo usan la plantilla térmica
    y el JSON de la impresión directa (Bluetooth/USB), para que salgan iguales.
    Nunca incluye m² ni minutos de láser.
    """
    negocio = [
        cfg.direccion,
        f'Tel. {cfg.telefono}' if cfg.telefono else '',
        f'WhatsApp {cfg.whatsapp}' if cfg.whatsapp else '',
        cfg.correo,
        f'RFC {cfg.rfc}' if cfg.rfc else '',
        cfg.sitio_web,
        cfg.redes,
        cfg.encabezado_extra,
    ]

    if venta.creado_en:
        fecha = formato_fecha(timezone.localtime(venta.creado_en), 'd/m/Y g:i a')
    else:
        fecha = formato_fecha(venta.fecha_venta, 'd/m/Y') if venta.fecha_venta else ''

    campos = []
    if cfg.mostrar_cliente:
        campos.append(['Cliente', venta.cliente_nombre or 'Público en general'])
    if cfg.mostrar_tel_cliente and cliente_tel:
        campos.append(['Tel.', cliente_tel])
    if cfg.mostrar_atendio and venta.atendio:
        campos.append(['Atendió', venta.atendio.get_full_name() or venta.atendio.username])
    if cfg.mostrar_estatus:
        campos.append(['Estatus', venta.get_estatus_display()])
    if cfg.mostrar_entrega:
        campos.append(['Entrega', formato_fecha(venta.fecha_entrega, 'd/m/Y') if venta.fecha_entrega else 'Por definir'])

    renglones = []
    for l in lineas:
        tec = []
        if cfg.mostrar_medidas and l.get('medidas'):
            tec.append(l['medidas'])
        if cfg.mostrar_espesor and l.get('espesor'):
            tec.append(f"{l['espesor']} mm")
        cantidad = l['cantidad']
        if cfg.mostrar_precio_unitario:
            cant_precio = f"{cantidad} × {_dinero(l['precio_unitario'])}"
        else:
            cant_precio = f"{cantidad} pza{'s' if cantidad != 1 else ''}"
        renglones.append({
            'nombre': l['nombre'],
            'detalle': (l.get('detalle') or '') if cfg.mostrar_detalle_producto else '',
            'tec': ' · '.join(tec),
            'cant_precio': cant_precio,
            'importe': _dinero(l['importe']),
        })

    totales = [{'etq': 'Subtotal', 'valor': _dinero(resumen['subtotal'])}]
    if resumen['descuento']:
        totales.append({'etq': f"Descuento {resumen['descuento_pct']}%", 'valor': '-' + _dinero(resumen['descuento'])})
    if resumen['iva']:
        totales.append({'etq': 'IVA 16%', 'valor': '+' + _dinero(resumen['iva'])})
    totales.append({'etq': 'TOTAL', 'valor': _dinero(venta.total_calculado), 'grande': True})
    if cfg.mostrar_abono_saldo:
        saldo = venta.saldo_restante
        totales.append({'etq': 'Abonado', 'valor': _dinero(venta.monto_abonado), 'separado': True})
        totales.append({'etq': 'Saldo', 'valor': _dinero(saldo) if saldo > 0 else 'PAGADO', 'fuerte': True})
    if cfg.mostrar_forma_pago and venta.forma_pago:
        totales.append({'etq': 'Forma de pago', 'valor': venta.get_forma_pago_display()})

    return {
        'logo_url': static('gestion/img/ticket-logo.png') if cfg.mostrar_logo else '',
        'nombre': cfg.nombre_negocio,
        'lema': cfg.lema,
        'negocio': [x for x in negocio if x],
        'folio': f'VTA-{venta.id_venta:04d}',
        'fecha': fecha,
        'campos': campos,
        'renglones': renglones,
        'totales': totales,
        'mensaje_final': cfg.mensaje_final,
        'politicas': [x.strip() for x in cfg.politicas.splitlines() if x.strip()],
        'qr_url': qr_url,
        'qr_texto': _qr_texto(venta, cfg) if qr_url else '',
    }


def _ancho_ticket(request):
    return 58 if request.GET.get('ancho') == '58' else 80


def _copias_ticket(request):
    return min(max(_entero(request.GET.get('copias'), 1), 1), 3)


def _render_ticket(request, datos, **extra):
    return render(request, 'gestion/ticket_termico.html', {
        't': datos,
        'ancho': _ancho_ticket(request),
        'copias': range(_copias_ticket(request)),
        'imprimir': request.GET.get('sin_imprimir') != '1',
        'barra': True,
        'qr_img': _qr_imagen(datos.get('qr_url')),
        **extra,
    })


@login_required
@xframe_options_sameorigin  # se imprime desde un iframe oculto (impresión automática)
def ticket_venta(request, pk):
    """Ticket para impresora térmica de 80 o 58 mm (con el diálogo de impresión)."""
    venta, cliente_tel = _venta_con_ticket(pk)
    if oculta_montos(request.user, venta):
        return redirect('sin_permiso')
    lineas, resumen = _desglose_venta(venta)
    cfg = ConfiguracionTicket.get_config()
    datos = _ticket_datos(venta, cliente_tel, lineas, resumen, cfg, _qr_url(request, venta, cfg))
    return _render_ticket(request, datos)


@login_required
def ticket_venta_json(request, pk):
    """El mismo ticket en JSON, para imprimir directo por Bluetooth o USB (ESC/POS)."""
    venta, cliente_tel = _venta_con_ticket(pk)
    if oculta_montos(request.user, venta):
        return JsonResponse({'ok': False, 'error': 'Sin permiso.'}, status=403)
    lineas, resumen = _desglose_venta(venta)
    cfg = ConfiguracionTicket.get_config()
    datos = _ticket_datos(venta, cliente_tel, lineas, resumen, cfg, _qr_url(request, venta, cfg))
    datos['qr_img'] = _qr_imagen(datos['qr_url'])  # por si la impresora no tiene QR nativo
    return JsonResponse({'ok': True, 'ticket': datos})


@login_required
def detalle_venta(request, pk):
    venta, cliente_tel = _venta_con_ticket(pk)
    urgencia = ''
    if venta.canal == 'mercado_libre':
        from .views_ml import urgencia as _urgencia
        urgencia = _urgencia(venta) if venta.estado_envio == 'pendiente_empaque' else ''
        if oculta_montos(request.user, venta):
            # Hoja de empaque: qué lleva el paquete y para cuándo, sin montos
            return render(request, 'gestion/ml_hoja_empaque.html', {
                'venta': venta,
                'detalles': venta.detalles.order_by('id_detalle'),
                'editable': _venta_editable(venta),
                'urgencia': urgencia,
            })

    # Stepper de progreso
    iconos = ['📝', '🔧', '💰', '📦', '✅']
    labels = [nombre for _, nombre in Ventas.ESTATUS_CHOICES]
    idx_actual = ESTATUS_ORDEN.index(venta.estatus) if venta.estatus in ESTATUS_ORDEN else 0

    class Etapa:
        def __init__(self, activo, linea):
            self.activo = activo
            self.linea  = linea

    progreso = [
        (Etapa(i <= idx_actual, i < idx_actual), icono, label)
        for i, (icono, label) in enumerate(zip(iconos, labels))
    ]

    lineas, resumen = _desglose_venta(venta)
    cfg = ConfiguracionTicket.get_config()
    datos_ticket = _ticket_datos(venta, cliente_tel, lineas, resumen, cfg, _qr_url(request, venta, cfg))

    return render(request, 'gestion/venta_detalle.html', {
        'venta':        venta,
        'cliente_tel':  cliente_tel,
        'progreso':     progreso,
        'lineas':       lineas,
        'resumen':      resumen,
        'whatsapp_url': '#',  # se reemplaza en JS con el mensaje dinámico
        'editable':     _venta_editable(venta),
        'cfg':          cfg,
        't':            datos_ticket,
        'qr_img':       _qr_imagen(datos_ticket['qr_url']),
        'urgencia':     urgencia,
    })


@login_required
def actualizar_estatus_venta(request, pk):
    venta = get_object_or_404(Ventas, pk=pk)
    if venta.canal == 'mercado_libre':
        messages.info(request, 'Cambia el paquete con los botones de envío.')
        return redirect('detalle_venta', pk=pk)
    if request.method == 'POST':
        nuevo = request.POST.get('estatus')
        if nuevo in ESTATUS_ORDEN:
            venta.estatus = nuevo
        fecha = request.POST.get('fecha_entrega')
        if fecha:
            venta.fecha_entrega = fecha
        venta.save()
    return redirect('detalle_venta', pk=pk)

@login_required
def actualizar_abono_venta(request, pk):
    venta = get_object_or_404(Ventas, pk=pk)
    if venta.canal == 'mercado_libre':
        messages.info(request, 'El paquete de Mercado Libre lo cobra Mercado Libre.')
        return redirect('detalle_venta', pk=pk)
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
@requiere_permiso('ver_dashboard')
def dashboard(request):
    hoy = timezone.localdate()
    ESTATUS_INGRESO = ESTATUS_COBRADO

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

    # ── Pedidos activos (en producción, pagados y terminados por entregar) ──
    pedidos_activos_qs = (Ventas.objects
                          .filter(estatus__in=['en_produccion', 'pagada', 'terminado'])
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
@requiere_permiso('configurar_precios')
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
                          .exclude(canal='mercado_libre')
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

    # Paquetes de Mercado Libre por empacar o listos: primero el que vence antes
    from .views_ml import urgencia
    ahora = timezone.now()
    paquetes_ml = list(Ventas.objects
                       .filter(canal='mercado_libre', estado_envio__in=['pendiente_empaque', 'empaquetado'])
                       .exclude(estatus='entregada')
                       .prefetch_related('detalles__id_producto')
                       .order_by(F('ml_limite_envio').asc(nulls_last=True), 'id_venta'))
    for v in paquetes_ml:
        v.urgencia = urgencia(v, ahora) if v.estado_envio == 'pendiente_empaque' else ''
        v.renglones = [(d.id_producto.nombre, d.cantidad) for d in v.detalles.all()]
        v.piezas = sum(c for _, c in v.renglones)
        v.otro_dia = bool(v.ml_limite_envio) and timezone.localtime(v.ml_limite_envio).date() != timezone.localdate()
    # Pendientes arriba; los ya empaquetados después
    paquetes_ml.sort(key=lambda v: v.estado_envio == 'empaquetado')

    return render(request, 'gestion/pantalla_pendientes.html', {
        'pedidos_activos': pedidos_activos,
        'paquetes_ml': paquetes_ml,
        'ml_pendientes': sum(1 for v in paquetes_ml if v.estado_envio == 'pendiente_empaque'),
    })


# ─────────────────────────────────────────
#  USUARIOS (solo administrador)
# ─────────────────────────────────────────

# Sin caracteres que se confunden al dictarlos (0/O, 1/l/I)
ALFABETO_CONTRASENA = 'abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789'


def _generar_contrasena(longitud=12):
    return ''.join(secrets.choice(ALFABETO_CONTRASENA) for _ in range(longitud))


def _rol_admin(usuario):
    """Como es_admin(), pero usando los grupos ya precargados (sin consultas extra)."""
    return usuario.is_superuser or any(g.name == 'Administrador' for g in usuario.groups.all())


def _admins_activos():
    return (User.objects.filter(is_active=True)
            .filter(Q(is_superuser=True) | Q(groups__name='Administrador'))
            .distinct())


def _permisos_sistema():
    return Permission.objects.filter(content_type__app_label='gestion',
                                     content_type__model='permisosistema',
                                     codename__in=PERMISOS_SISTEMA)


def _datos_usuario(post):
    """Lee el formulario de usuario; los permisos solo pueden ser los de PermisoSistema."""
    return {
        'username': (post.get('username') or '').strip(),
        'first_name': (post.get('first_name') or '').strip(),
        'last_name': (post.get('last_name') or '').strip(),
        'rol': 'admin' if post.get('rol') == 'admin' else 'cajero',
        'activo': post.get('activo') == 'on',
        'permisos': [p for p in post.getlist('permisos') if p in PERMISOS_SISTEMA],
    }


def _datos_de(usuario):
    return {
        'username': usuario.username,
        'first_name': usuario.first_name,
        'last_name': usuario.last_name,
        'rol': 'admin' if _rol_admin(usuario) else 'cajero',
        'activo': usuario.is_active,
        'permisos': list(usuario.user_permissions
                         .filter(content_type__model='permisosistema')
                         .values_list('codename', flat=True)),
    }


def _errores_usuario(datos, usuario, request):
    """Valida nombre de usuario y que no se pierda el último administrador."""
    errores = []
    if not datos['first_name']:
        # Es el nombre que sale en "Atendió" del ticket
        errores.append('El nombre es obligatorio: es el que aparece en los tickets.')
    if not datos['username']:
        errores.append('El nombre de usuario es obligatorio.')
    else:
        try:
            User.username_validator(datos['username'])
        except ValidationError:
            errores.append('El usuario solo puede tener letras, números y @ . + - _ (sin espacios).')
        repetido = User.objects.filter(username__iexact=datos['username'])
        if usuario.pk:
            repetido = repetido.exclude(pk=usuario.pk)
        if repetido.exists():
            errores.append(f'Ya existe un usuario "{datos["username"]}".')

    if usuario.pk:
        sigue_admin = (usuario.is_superuser or datos['rol'] == 'admin') and datos['activo']
        if usuario.pk == request.user.pk and not sigue_admin:
            errores.append('No puedes quitarte el rol de administrador ni desactivar tu propia cuenta.')
        elif (_rol_admin(usuario) and usuario.is_active and not sigue_admin
              and not _admins_activos().exclude(pk=usuario.pk).exists()):
            errores.append('Debe quedar al menos un administrador activo.')
    return errores


def _guardar_usuario(usuario, datos):
    usuario.username = datos['username']
    usuario.first_name = datos['first_name']
    usuario.last_name = datos['last_name']
    usuario.is_active = datos['activo']
    usuario.save()
    grupo_admin, _ = Group.objects.get_or_create(name='Administrador')
    if datos['rol'] == 'admin':
        usuario.groups.add(grupo_admin)
    else:
        usuario.groups.remove(grupo_admin)
    usuario.user_permissions.set(_permisos_sistema().filter(codename__in=datos['permisos']))


def _contrasena_nueva(post, usuario):
    """La que escribió el admin (validada con las reglas de Django) o una generada."""
    contrasena = (post.get('password') or '').strip()
    if not contrasena:
        return _generar_contrasena()
    validate_password(contrasena, user=usuario)  # lanza ValidationError
    return contrasena


def _contexto_form_usuario(accion, datos, usuario=None):
    return {
        'accion': accion,
        'usuario': usuario,
        'datos': datos,
        'permisos_opciones': [
            (codigo, etiqueta, codigo in datos['permisos'])
            for codigo, etiqueta in PermisoSistema._meta.permissions
        ],
    }


@login_required
@user_passes_test(es_admin, login_url='/sin-permiso/')
def lista_usuarios(request):
    query = request.GET.get('q', '')
    usuarios = User.objects.prefetch_related('groups', 'user_permissions').order_by('-is_active', 'username')
    if query:
        usuarios = usuarios.filter(
            Q(username__icontains=query) |
            Q(first_name__icontains=query) |
            Q(last_name__icontains=query)
        )
    etiquetas = dict(PermisoSistema._meta.permissions)
    usuarios = list(usuarios)
    for u in usuarios:
        u.rol_admin = _rol_admin(u)
        u.permisos_extra = [etiquetas[p.codename] for p in u.user_permissions.all() if p.codename in etiquetas]
    return render(request, 'gestion/usuarios_list.html', {'usuarios': usuarios, 'query': query})


@login_required
@user_passes_test(es_admin, login_url='/sin-permiso/')
def crear_usuario(request):
    if request.method == 'POST':
        datos = _datos_usuario(request.POST)
        usuario = User(username=datos['username'], first_name=datos['first_name'], last_name=datos['last_name'])
        errores = _errores_usuario(datos, usuario, request)
        if not errores:
            try:
                contrasena = _contrasena_nueva(request.POST, usuario)
            except ValidationError as e:
                errores.extend(e.messages)
        if errores:
            for error in errores:
                messages.error(request, error)
            return render(request, 'gestion/usuario_form.html', _contexto_form_usuario('Crear', datos))

        with transaction.atomic():
            usuario.set_password(contrasena)
            _guardar_usuario(usuario, datos)
        # La contraseña se muestra una sola vez y no se guarda en texto plano
        return render(request, 'gestion/usuario_contrasena.html', {
            'usuario': usuario, 'contrasena': contrasena, 'nuevo': True,
        })

    datos = {'username': '', 'first_name': '', 'last_name': '', 'rol': 'cajero', 'activo': True, 'permisos': []}
    return render(request, 'gestion/usuario_form.html', _contexto_form_usuario('Crear', datos))


@login_required
@user_passes_test(es_admin, login_url='/sin-permiso/')
def editar_usuario(request, pk):
    usuario = get_object_or_404(User, pk=pk)
    if request.method == 'POST':
        datos = _datos_usuario(request.POST)
        errores = _errores_usuario(datos, usuario, request)
        if errores:
            for error in errores:
                messages.error(request, error)
            return render(request, 'gestion/usuario_form.html', _contexto_form_usuario('Editar', datos, usuario))
        with transaction.atomic():
            _guardar_usuario(usuario, datos)
        messages.success(request, f'Usuario "{usuario.username}" actualizado correctamente.')
        return redirect('lista_usuarios')
    return render(request, 'gestion/usuario_form.html', _contexto_form_usuario('Editar', _datos_de(usuario), usuario))


@login_required
@user_passes_test(es_admin, login_url='/sin-permiso/')
def restablecer_contrasena(request, pk):
    usuario = get_object_or_404(User, pk=pk)
    if request.method != 'POST':
        return redirect('editar_usuario', pk=pk)
    try:
        contrasena = _contrasena_nueva(request.POST, usuario)
    except ValidationError as e:
        for error in e.messages:
            messages.error(request, error)
        return redirect('editar_usuario', pk=pk)
    usuario.set_password(contrasena)
    usuario.save(update_fields=['password'])
    return render(request, 'gestion/usuario_contrasena.html', {
        'usuario': usuario, 'contrasena': contrasena, 'nuevo': False,
    })


@login_required
@user_passes_test(es_admin, login_url='/sin-permiso/')
def eliminar_usuario(request, pk):
    usuario = get_object_or_404(User, pk=pk)
    ventas_count = Ventas.objects.filter(atendio=usuario).count()
    es_uno_mismo = usuario.pk == request.user.pk
    ultimo_admin = (es_admin(usuario) and usuario.is_active
                    and not _admins_activos().exclude(pk=usuario.pk).exists())

    if request.method == 'POST':
        if es_uno_mismo:
            messages.error(request, 'No puedes eliminar tu propia cuenta.')
        elif ultimo_admin:
            messages.error(request, 'Debe quedar al menos un administrador activo.')
        else:
            nombre = usuario.username
            usuario.delete()
            messages.success(request, f'Usuario "{nombre}" eliminado.')
        return redirect('lista_usuarios')

    return render(request, 'gestion/usuario_confirm_delete.html', {
        'usuario': usuario,
        'ventas_count': ventas_count,
        'bloqueado': es_uno_mismo or ultimo_admin,
        'es_uno_mismo': es_uno_mismo,
    })


# ── Configuración: impresora y ticket ──
TICKET_CAMPOS_NEGOCIO = [
    ('nombre_negocio', 'Nombre del negocio', 'Acrylitec'),
    ('lema', 'Lema o giro', 'Corte y grabado láser'),
    ('direccion', 'Dirección', 'Calle, número, colonia, ciudad'),
    ('telefono', 'Teléfono', '55 1234 5678'),
    ('whatsapp', 'WhatsApp', '55 1234 5678'),
    ('correo', 'Correo', 'ventas@ejemplo.com'),
    ('rfc', 'RFC', 'XAXX010101000'),
    ('sitio_web', 'Página web', 'www.ejemplo.com'),
    ('redes', 'Redes sociales', 'IG / FB @acrylitec'),
]
TICKET_CAMPOS_TEXTO = [
    ('encabezado_extra', 'Texto bajo los datos del negocio', 'Ej. Horario: lun a sáb 9:00–19:00'),
    ('mensaje_final', 'Mensaje final', '¡Gracias por su preferencia!'),
]
TICKET_INTERRUPTORES = [
    ('mostrar_logo', 'Logo'),
    ('mostrar_cliente', 'Nombre del cliente'),
    ('mostrar_tel_cliente', 'Teléfono del cliente'),
    ('mostrar_atendio', 'Quién atendió'),
    ('mostrar_estatus', 'Estatus del pedido'),
    ('mostrar_entrega', 'Fecha de entrega'),
    ('mostrar_detalle_producto', 'Descripción del producto'),
    ('mostrar_medidas', 'Medidas'),
    ('mostrar_espesor', 'Espesor'),
    ('mostrar_precio_unitario', 'Precio unitario'),
    ('mostrar_abono_saldo', 'Abonado y saldo'),
    ('mostrar_forma_pago', 'Forma de pago'),
]


@login_required
@user_passes_test(es_admin, login_url='/sin-permiso/')
def configuracion_impresora(request):
    """La impresora se configura en cada equipo (localStorage); aquí solo va la página."""
    return render(request, 'gestion/configuracion_impresora.html')


@login_required
@user_passes_test(es_admin, login_url='/sin-permiso/')
def configuracion_ticket(request):
    cfg = ConfiguracionTicket.get_config()
    if request.method == 'POST':
        for nombre, _, _ in TICKET_CAMPOS_NEGOCIO + TICKET_CAMPOS_TEXTO:
            setattr(cfg, nombre, request.POST.get(nombre, '').strip())
        cfg.politicas = request.POST.get('politicas', '').strip()
        cfg.qr_tipo = request.POST.get('qr_tipo', 'ninguno')
        for estatus, _ in QR_ESTATUS:
            campo = f'qr_{estatus}'
            setattr(cfg, campo, request.POST.get(campo, getattr(cfg, campo)))
        for destino in ('whatsapp', 'pedido', 'enlace'):
            setattr(cfg, f'qr_texto_{destino}', request.POST.get(f'qr_texto_{destino}', '').strip())
        enlace = request.POST.get('qr_enlace', '').strip()
        cfg.qr_enlace = _normalizar_enlace(enlace) or enlace

        # Validar solo los destinos que de verdad se usan
        usados = _qr_tipos_usados(cfg)
        def _donde(destino):
            if cfg.qr_tipo != 'estatus':
                return ''
            nombres = [n for e, n in QR_ESTATUS if getattr(cfg, f'qr_{e}') == destino]
            return f' (lo usa: {", ".join(nombres)})'
        errores_qr = []
        if 'whatsapp' in usados and not _whatsapp_negocio(cfg):
            errores_qr.append('Código QR: escribe el WhatsApp (o teléfono) del negocio en "Datos del negocio"'
                              + _donde('whatsapp') + '.')
        if 'enlace' in usados and not _normalizar_enlace(enlace):
            errores_qr.append('Código QR: escribe un enlace válido, por ejemplo www.instagram.com/acrylitec'
                              + _donde('enlace') + '.')
        for nombre, _ in TICKET_INTERRUPTORES:
            setattr(cfg, nombre, request.POST.get(nombre) == 'on')
        try:
            cfg.full_clean()
        except ValidationError as e:
            etiquetas = dict((n, l) for n, l, _ in TICKET_CAMPOS_NEGOCIO + TICKET_CAMPOS_TEXTO)
            etiquetas.update(politicas='Políticas', qr_tipo='Código QR', qr_enlace='Enlace del QR')
            for campo, errores in e.message_dict.items():
                messages.error(request, f'{etiquetas.get(campo, campo)}: {" ".join(errores)}')
        else:
            if errores_qr:
                for error in errores_qr:
                    messages.error(request, error)
            else:
                cfg.save()
                messages.success(request, 'Ticket actualizado. Los cambios aplican a todas las ventas.')
                return redirect('configuracion_ticket')

    return render(request, 'gestion/configuracion_ticket.html', {
        'cfg': cfg,
        'campos_negocio': [(n, l, getattr(cfg, n), ph, ConfiguracionTicket._meta.get_field(n).max_length)
                           for n, l, ph in TICKET_CAMPOS_NEGOCIO],
        'campos_texto': [(n, l, getattr(cfg, n), ph, ConfiguracionTicket._meta.get_field(n).max_length)
                         for n, l, ph in TICKET_CAMPOS_TEXTO],
        'interruptores': [(n, l, getattr(cfg, n)) for n, l in TICKET_INTERRUPTORES],
        'qr_tipos': ConfiguracionTicket.QR_TIPOS,
        'qr_destinos': ConfiguracionTicket.QR_DESTINOS,
        'qr_estatus': [(e, n, getattr(cfg, f'qr_{e}')) for e, n in QR_ESTATUS],
        'qr_textos_campos': [
            ('whatsapp', 'Texto bajo el QR de WhatsApp', cfg.qr_texto_whatsapp),
            ('pedido', 'Texto bajo el QR del estado del pedido', cfg.qr_texto_pedido),
            ('enlace', 'Texto bajo el QR del enlace', cfg.qr_texto_enlace),
        ],
        'qr_textos': QR_TEXTO_PREDETERMINADO,
    })


def _ticket_de_ejemplo(request):
    """Venta de muestra (no se guarda) para la vista previa y el ticket de prueba."""
    hoy = timezone.localdate()
    lineas = [
        {'nombre': 'Letrero de acrílico', 'detalle': 'Corte a la medida con grabado',
         'medidas': '60 × 40 cm', 'espesor': '3', 'cantidad': 1,
         'precio_unitario': Decimal('850.00'), 'importe': Decimal('850.00')},
        {'nombre': 'Llaveros personalizados', 'detalle': 'Con nombre grabado',
         'medidas': '5 × 3 cm', 'espesor': '3', 'cantidad': 10,
         'precio_unitario': Decimal('25.00'), 'importe': Decimal('250.00')},
    ]
    resumen = {'subtotal': Decimal('1100.00'), 'descuento': Decimal('0'), 'iva': Decimal('176.00'),
               'descuento_pct': '0', 'total': Decimal('1276.00')}
    estatus = request.GET.get('estatus', 'en_produccion')
    nombres = dict(QR_ESTATUS)
    if estatus not in nombres:
        estatus = 'en_produccion'
    venta = SimpleNamespace(
        id_venta=0, creado_en=timezone.now(), fecha_venta=hoy,
        cliente_nombre='Cliente de ejemplo', atendio=request.user,
        estatus=estatus, get_estatus_display=lambda: nombres[estatus],
        fecha_entrega=hoy + datetime.timedelta(days=3),
        total_calculado=Decimal('1276.00'), monto_abonado=Decimal('600.00'),
        saldo_restante=Decimal('676.00'), forma_pago='efectivo',
        get_forma_pago_display=lambda: 'Efectivo',
    )
    cfg = ConfiguracionTicket.get_config()
    qr_url = _qr_url(request, venta, cfg, token='ejemplo')
    return _ticket_datos(venta, '55 1234 5678', lineas, resumen, cfg, qr_url)


@login_required
@user_passes_test(es_admin, login_url='/sin-permiso/')
@xframe_options_sameorigin  # vista previa en Configuración → Ticket
def ticket_muestra(request):
    datos = _ticket_de_ejemplo(request)
    if request.GET.get('formato') == 'json':
        datos['qr_img'] = _qr_imagen(datos['qr_url'])  # por si la impresora no tiene QR nativo
        return JsonResponse({'ok': True, 'ticket': datos})
    vista_previa = request.GET.get('vista_previa') == '1'
    extra = {'barra': False, 'imprimir': False} if vista_previa else {}
    return _render_ticket(request, datos, **extra)


# ── Página pública del pedido (QR del ticket) ──
@cache_control(private=True, no_store=True)
def pedido_publico(request, token):
    """
    Sin sesión: el cliente ve el estatus y saldo de SU pedido con el código secreto del QR.
    No muestra teléfono, dirección ni datos internos.
    """
    if len(token) < 16:
        raise Http404
    venta = get_object_or_404(
        Ventas.objects.select_related('id_cotizacion__id_producto').prefetch_related('detalles__id_producto'),
        token_publico=token,
    )
    cfg = ConfiguracionTicket.get_config()
    lineas, _ = _desglose_venta(venta)
    # El cliente solo ve 3 pasos; Pagada sigue siendo "En producción" y Cotización no marca ninguno
    pasos_cliente = ['En producción', 'Listo para recoger', 'Entregado']
    actual = {'en_produccion': 0, 'pagada': 0, 'terminado': 1, 'entregada': 2}.get(venta.estatus, -1)
    respuesta = render(request, 'gestion/pedido_publico.html', {
        'venta': venta,
        'cfg': cfg,
        'lineas': lineas,
        'total': _total_venta(venta),
        'saldo': venta.saldo_restante,
        'pasos': [{'nombre': e, 'hecho': i <= actual, 'actual': i == actual} for i, e in enumerate(pasos_cliente)],
        'sin_produccion': actual < 0,
        'whatsapp': _whatsapp_negocio(cfg),
    })
    respuesta['X-Robots-Tag'] = 'noindex, nofollow'
    return respuesta
