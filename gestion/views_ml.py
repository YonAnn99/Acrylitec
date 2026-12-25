"""
Mercado Libre: lista de precios del canal (en Productos), captura del paquete
(selector en el Punto de venta), empaque en el Monitor y reportes en Ventas.

- Los montos de Mercado Libre (precio ML, totales, reportes) solo los ven el
  administrador o quien tenga el permiso `ver_mercado_libre`.
- El precio de cada renglón lo pone el servidor con el `precio_ml` vigente y queda
  congelado en DetalleVenta.subtotal: cambiar la lista después no altera el historial.
- La venta se guarda Pagada (lo cobra Mercado Libre) con su estado de envío:
  pendiente de empaque → empaquetado → enviado (= venta Entregada).
"""
import csv
import json
import logging
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import Productos, Ventas
from .views import _guardar_pedido, _venta_editable, puede, requiere_permiso

logger = logging.getLogger(__name__)
PERMISO = 'ver_mercado_libre'
HORAS_RAPIDAS = [('12:00', '12:00 p.m.'), ('14:00', '2:00 p.m.'), ('16:00', '4:00 p.m.'), ('17:00', '5:00 p.m.')]


def ve_montos_ml(user):
    return puede(user, PERMISO)


# ── Lista de precios (Productos) ──

@login_required
@requiere_permiso(PERMISO)
def lista_precios_ml(request):
    if request.method == 'POST':
        try:
            guardados = _guardar_lista(request.POST)
        except ValueError as e:
            messages.error(request, str(e))
        else:
            messages.success(request, f'Lista de Mercado Libre guardada ({guardados} producto{"s" if guardados != 1 else ""}).')
        return redirect(request.get_full_path())

    solo = request.GET.get('ver') != 'todos'
    productos = Productos.objects.order_by('-en_mercado_libre', 'nombre')
    if solo:
        productos = productos.filter(en_mercado_libre=True)
    q = (request.GET.get('q') or '').strip()
    if q:
        productos = productos.filter(Q(nombre__icontains=q) | Q(sku_ml__icontains=q))
    return render(request, 'gestion/ml_lista_precios.html', {
        'productos': productos,
        'solo': solo,
        'q': q,
        'total_ml': Productos.objects.filter(en_mercado_libre=True).count(),
    })


def _guardar_lista(post):
    """Guarda en bloque los renglones de la tabla; todo o nada."""
    ids = [int(x) for x in post.getlist('ids') if x.isdigit()]
    productos = {p.pk: p for p in Productos.objects.filter(pk__in=ids)}
    cambios = []
    for pk in ids:
        p = productos.get(pk)
        if not p:
            continue
        activo = post.get(f'activo_{pk}') == '1'
        texto = (post.get(f'precio_{pk}') or '').strip().replace(',', '.')
        try:
            precio = Decimal(texto).quantize(Decimal('0.01')) if texto else None
        except InvalidOperation:
            raise ValueError(f'El precio de "{p.nombre}" no es un número.')
        if precio is not None and precio < 0:
            raise ValueError(f'El precio de "{p.nombre}" no puede ser negativo.')
        if activo and not precio:
            raise ValueError(f'Pon el precio de Mercado Libre de "{p.nombre}" para activarlo.')
        p.en_mercado_libre = activo
        p.precio_ml = precio
        p.sku_ml = (post.get(f'sku_{pk}') or '').strip()[:80]
        cambios.append(p)
    with transaction.atomic():
        Productos.objects.bulk_update(cambios, ['en_mercado_libre', 'precio_ml', 'sku_ml'])
    return len(cambios)


# ── Captura del paquete (Punto de venta → Paquete Mercado Libre) ──

def _precio_ml(producto):
    """Precio que se cobra por Mercado Libre: el de la lista; si no está, el precio fijo."""
    if producto.precio_ml is not None:
        return producto.precio_ml
    if producto.precio_fijo is not None:
        return producto.precio_fijo
    return None


def _limite(fecha_txt, hora_txt):
    if not hora_txt:
        raise ValueError('Elige la hora límite de envío.')
    try:
        fecha = datetime.strptime(fecha_txt, '%Y-%m-%d').date() if fecha_txt else timezone.localdate()
        hora = datetime.strptime(hora_txt, '%H:%M').time()
    except ValueError:
        raise ValueError('La fecha u hora de envío no son válidas.')
    return timezone.make_aware(datetime.combine(fecha, hora), timezone.get_current_timezone())


def guardar_paquete(request, data, venta=None):
    """Arma el pedido con precios ML del servidor y reutiliza _guardar_pedido (stock, todo o nada)."""
    renglones = data.get('renglones') or []
    if not renglones:
        raise ValueError('Agrega al menos un producto al paquete.')
    limite = _limite(data.get('fecha_envio'), data.get('hora_limite'))

    carrito, total = [], Decimal('0')
    for r in renglones:
        producto = Productos.objects.filter(pk=r.get('producto_id')).first()
        if not producto:
            raise ValueError('Uno de los productos ya no existe.')
        try:
            cantidad = int(r.get('cantidad') or 0)
        except (TypeError, ValueError):
            cantidad = 0
        if cantidad < 1:
            raise ValueError('La cantidad debe ser al menos 1.')
        precio = _precio_ml(producto)
        if precio is None:
            raise ValueError(f'"{producto.nombre}" no tiene precio de Mercado Libre.')
        subtotal = precio * cantidad
        total += subtotal
        carrito.append({'producto_id': producto.pk, 'cantidad': cantidad, 'subtotal': str(subtotal)})

    with transaction.atomic():
        venta, alertas = _guardar_pedido(request, {
            'carrito': carrito,
            'estatus': 'pagada',            # lo cobra Mercado Libre
            'monto_abonado': str(total),
            'descuento_porcentaje': '0',
            'incluye_iva': False,
            'forma_pago': 'mercado_libre',
            'fecha_entrega': limite.date().isoformat(),
        }, venta)
        venta.canal = 'mercado_libre'
        venta.ml_referencia = (data.get('referencia') or '').strip()[:120]
        venta.ml_limite_envio = limite
        venta.ml_notas = (data.get('notas') or '').strip()[:500]
        if not venta.estado_envio:
            venta.estado_envio = 'pendiente_empaque'
        venta.save(update_fields=['canal', 'ml_referencia', 'ml_limite_envio', 'ml_notas', 'estado_envio'])
    return venta, alertas


def _contexto_paquete(request, venta=None):
    con_montos = ve_montos_ml(request.user)
    productos = list(Productos.objects.order_by('nombre'))
    reservado = {}
    if venta is not None:
        for det in venta.detalles.all():
            reservado[det.id_producto_id] = reservado.get(det.id_producto_id, 0) + det.cantidad
    lista = []
    for p in productos:
        precio = _precio_ml(p)
        if precio is None:
            continue  # sin precio no se puede vender por este canal
        item = {
            'id': p.pk, 'nombre': p.nombre or 'Sin nombre', 'sku': p.sku_ml, 'ml': p.en_mercado_libre,
            'stock': (p.stock_actual + reservado.get(p.pk, 0)) if p.precio_fijo is not None else None,
            'foto': f'/media/{p.foto}' if p.foto else '',
        }
        if con_montos:
            item['precio'] = str(precio)
        lista.append(item)
    inicial = None
    if venta is not None:
        limite = timezone.localtime(venta.ml_limite_envio) if venta.ml_limite_envio else None
        inicial = {
            'referencia': venta.ml_referencia,
            'fecha_envio': limite.date().isoformat() if limite else '',
            'hora_limite': limite.strftime('%H:%M') if limite else '',
            'notas': venta.ml_notas,
            'renglones': [{'producto_id': d.id_producto_id, 'cantidad': d.cantidad}
                          for d in venta.detalles.order_by('id_detalle')],
        }
    return {
        'productos_ml': lista,
        'con_montos': con_montos,
        'horas_rapidas': HORAS_RAPIDAS,
        'hoy': timezone.localdate(),
        'venta_edicion': venta,
        'inicial': inicial,
    }


def _responder(request, venta=None):
    try:
        data = json.loads(request.body or '{}')
        venta, alertas = guardar_paquete(request, data, venta)
        return JsonResponse({'ok': True, 'venta_id': venta.id_venta, 'alertas_stock': alertas})
    except (ValueError, ArithmeticError) as e:
        return JsonResponse({'ok': False, 'error': str(e) or 'Datos no válidos.'})
    except Exception:
        logger.exception('Error al guardar paquete de Mercado Libre')
        return JsonResponse({'ok': False, 'error': 'No se pudo guardar el paquete. Intenta de nuevo.'})


@login_required
def paquete_ml(request):
    if request.method == 'POST':
        return _responder(request)
    return render(request, 'gestion/ml_paquete.html', _contexto_paquete(request))


@login_required
def editar_paquete_ml(request, pk):
    venta = get_object_or_404(Ventas, pk=pk, canal='mercado_libre')
    if not _venta_editable(venta):
        msg = 'Este paquete ya se envió y no se puede editar.'
        if request.method == 'POST':
            return JsonResponse({'ok': False, 'error': msg})
        messages.error(request, msg)
        return redirect('detalle_venta', pk=pk)
    if request.method == 'POST':
        return _responder(request, venta)
    return render(request, 'gestion/ml_paquete.html', _contexto_paquete(request, venta))


# ── Empaque y envío (Monitor y detalle) ──

@login_required
@require_POST
def cambiar_envio(request, pk):
    venta = get_object_or_404(Ventas, pk=pk, canal='mercado_libre')
    estado = request.POST.get('estado')
    if estado not in dict(Ventas.ESTADOS_ENVIO):
        messages.error(request, 'Estado de envío no válido.')
    else:
        venta.estado_envio = estado
        campos = ['estado_envio']
        if estado == 'enviado':
            venta.estatus = 'entregada'
            campos.append('estatus')
        elif venta.estatus == 'entregada':
            venta.estatus = 'pagada'     # se regresó un paso: vuelve a estar activo
            campos.append('estatus')
        venta.save(update_fields=campos)
        messages.success(request, f'Paquete marcado como "{venta.get_estado_envio_display()}".')
    volver = request.POST.get('volver') or ''
    return redirect(volver if volver.startswith('/') and not volver.startswith('//') else reverse('detalle_venta', args=[pk]))


def urgencia(venta, ahora=None):
    """'vencido', 'urgente' (< 1 h) o ''."""
    if not venta.ml_limite_envio:
        return ''
    ahora = ahora or timezone.now()
    if venta.ml_limite_envio <= ahora:
        return 'vencido'
    if venta.ml_limite_envio - ahora <= timedelta(hours=1):
        return 'urgente'
    return ''


# ── Filtros de Ventas (canal, periodo y estado de envío) ──

PERIODOS = [('todo', 'Todo'), ('hoy', 'Hoy'), ('semana', 'Esta semana'), ('15', 'Últimos 15 días'),
            ('mes', 'Este mes'), ('rango', 'Rango')]
CANALES_FILTRO = [('', 'Todos'), ('directo', 'Venta directa / taller'), ('mercado_libre', 'Mercado Libre')]


def _fecha(texto):
    try:
        return datetime.strptime(texto or '', '%Y-%m-%d').date()
    except ValueError:
        return None


def filtrar_ventas(request, ventas):
    """Aplica ?canal, ?periodo (desde/hasta) y ?envio. Devuelve (queryset, filtros)."""
    hoy = timezone.localdate()
    periodo = request.GET.get('periodo') or 'todo'
    if periodo not in dict(PERIODOS):
        periodo = 'todo'
    desde = hasta = None
    if periodo == 'hoy':
        desde = hasta = hoy
    elif periodo == 'semana':
        desde, hasta = hoy - timedelta(days=hoy.weekday()), hoy
    elif periodo == '15':
        desde, hasta = hoy - timedelta(days=14), hoy
    elif periodo == 'mes':
        desde, hasta = hoy.replace(day=1), hoy
    elif periodo == 'rango':
        desde = _fecha(request.GET.get('desde')) or hoy
        hasta = _fecha(request.GET.get('hasta')) or hoy
        if desde > hasta:
            desde, hasta = hasta, desde
    if desde:
        ventas = ventas.filter(fecha_venta__gte=desde, fecha_venta__lte=hasta)

    canal = request.GET.get('canal') or ''
    if canal not in dict(CANALES_FILTRO):
        canal = ''
    if canal:
        ventas = ventas.filter(canal=canal)
    envio = request.GET.get('envio') or ''
    if canal != 'mercado_libre' or envio not in dict(Ventas.ESTADOS_ENVIO):
        envio = ''
    if envio:
        ventas = ventas.filter(estado_envio=envio)

    if not desde:
        texto = 'Todas las fechas'
    elif desde == hasta:
        texto = desde.strftime('%d/%m/%Y')
    else:
        texto = f"{desde:%d/%m/%Y} al {hasta:%d/%m/%Y}"
    return ventas, {
        'periodo': periodo, 'desde': desde, 'hasta': hasta, 'texto': texto,
        'canal': canal, 'envio': envio, 'activos': bool(desde or canal),
        'canal_texto': dict(CANALES_FILTRO)[canal], 'envio_texto': dict(Ventas.ESTADOS_ENVIO).get(envio, 'Todos'),
    }


def resumen_ml(ventas):
    """KPIs del periodo con los montos congelados de cada paquete."""
    from .views import _total_venta
    paquetes = [v for v in ventas if v.canal == 'mercado_libre']
    total = sum((_total_venta(v) for v in paquetes), Decimal('0'))
    unidades = sum(d.cantidad for v in paquetes for d in v.detalles.all())
    return {
        'paquetes': len(paquetes),
        'unidades': unidades,
        'total': total,
        'promedio': (total / len(paquetes)).quantize(Decimal('0.01')) if paquetes else Decimal('0'),
        'pendientes': sum(1 for v in paquetes if v.estado_envio == 'pendiente_empaque'),
    }


# ── Reportes (Ventas → Mercado Libre) ──

@login_required
@requiere_permiso(PERMISO)
def exportar_ml(request):
    """Corte de Mercado Libre del periodo filtrado: CSV o hoja imprimible (Guardar como PDF)."""
    base = (Ventas.objects.filter(canal='mercado_libre')
            .prefetch_related('detalles__id_producto').order_by('fecha_venta', 'id_venta'))
    ventas, filtros = filtrar_ventas(request, base)
    ventas = list(ventas)
    if request.GET.get('formato') == 'csv':
        return ventas_ml_csv(ventas)
    renglones = []
    for v in ventas:
        for d in v.detalles.all():
            renglones.append({
                'venta': v, 'producto': d.id_producto.nombre, 'sku': d.id_producto.sku_ml,
                'cantidad': d.cantidad, 'unitario': (d.subtotal / d.cantidad) if d.cantidad else d.subtotal,
                'subtotal': d.subtotal,
            })
    return render(request, 'gestion/ml_reporte.html', {
        'renglones': renglones, 'filtros': filtros, 'resumen': resumen_ml(ventas),
        'generado': timezone.localtime(),
    })

def ventas_ml_csv(ventas):
    """CSV del periodo: un renglón por producto con el precio ML congelado."""
    resp = HttpResponse(content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = f'attachment; filename="mercado-libre-{timezone.localdate():%Y%m%d}.csv"'
    resp.write('\ufeff')  # Excel abre bien los acentos
    w = csv.writer(resp)
    w.writerow(['Folio', 'Fecha', 'Referencia', 'Límite de envío', 'Estado de envío', 'Producto', 'SKU',
                'Cantidad', 'Precio unitario', 'Subtotal'])
    for v in ventas:
        limite = timezone.localtime(v.ml_limite_envio).strftime('%d/%m/%Y %H:%M') if v.ml_limite_envio else ''
        for d in v.detalles.all():
            unitario = (d.subtotal / d.cantidad) if d.cantidad else d.subtotal
            w.writerow([f'VTA-{v.id_venta:04d}', v.fecha_venta.strftime('%d/%m/%Y') if v.fecha_venta else '',
                        v.ml_referencia, limite, v.get_estado_envio_display(), d.id_producto.nombre,
                        d.id_producto.sku_ml, d.cantidad, f'{unitario:.2f}', f'{d.subtotal:.2f}'])
    return resp
