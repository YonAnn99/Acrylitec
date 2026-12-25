"""
Control Láser: registro de la producción de las máquinas (maquila interna).

Dos modalidades: por tiempo (cantidad × segundos por pieza × tarifa por minuto)
y pieza de catálogo con precio fijo. El cajero solo registra: nunca recibe montos,
ni en la página ni en el JSON. El admin configura tarifas, piezas y máquinas y
saca el historial y el corte por periodo (hoja imprimible y ticket térmico).
No crea ventas ni toca inventario ni el dashboard.
"""
import json
import logging
from datetime import datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.utils.dateformat import format as formato_fecha
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_POST

from .models import (
    ConfiguracionTicket, MaquinaLaser, PiezaLaser, RegistroLaser, TarifaLaser, tiempo_laser_texto,
)
from .views import _dinero, _render_ticket, es_admin

logger = logging.getLogger(__name__)
solo_admin = user_passes_test(es_admin, login_url='/sin-permiso/')

CENTAVO = Decimal('0.01')
PERIODOS = [('hoy', 'Hoy'), ('semana', 'Esta semana'), ('15', 'Últimos 15 días'),
            ('mes', 'Este mes'), ('rango', 'Personalizado')]


# ── Utilidades ──

def _num(valor, nombre):
    try:
        n = Decimal(str(valor if valor not in (None, '') else '0').replace(',', '.').strip())
    except InvalidOperation:
        raise ValueError(f'{nombre} debe ser un número.')
    if not n.is_finite():
        raise ValueError(f'{nombre} debe ser un número.')
    return n


_tiempo_texto = tiempo_laser_texto


def _horas_texto(segundos):
    """4500 → '1 h 15 min' (para KPIs)."""
    total_min = int((Decimal(segundos or 0) / 60).to_integral_value(ROUND_HALF_UP))
    h, m = divmod(total_min, 60)
    return f'{h} h {m} min' if h else f'{m} min'


def _calcular_registro(datos, admin, registro=None):
    """
    Valida lo capturado y devuelve un RegistroLaser listo para guardar (sin guardar).
    Siempre en segundos y con Decimal. Si el usuario no es admin, se ignoran la
    tarifa y la fecha que mande: se usa la tarifa predeterminada y la hora actual.
    """
    r = registro or RegistroLaser()
    modalidad = datos.get('modalidad')
    if modalidad not in ('tiempo', 'fijo'):
        raise ValueError('Elige si es por tiempo o pieza de catálogo.')

    maquina = MaquinaLaser.objects.filter(pk=_entero_o_none(datos.get('maquina')), activa=True).first()
    if not maquina:
        raise ValueError('Elige la máquina.')

    cantidad = _num(datos.get('cantidad'), 'La cantidad')
    if cantidad < 1 or cantidad != cantidad.to_integral_value():
        raise ValueError('La cantidad debe ser un número entero mayor que 0.')
    cantidad = int(cantidad)

    r.modalidad = modalidad
    r.maquina = maquina
    r.maquina_nombre = maquina.nombre
    r.cantidad = cantidad

    if modalidad == 'tiempo':
        descripcion = (datos.get('descripcion') or '').strip()
        if not descripcion:
            raise ValueError('Escribe la descripción del trabajo.')
        tiempo = _num(datos.get('tiempo'), 'El tiempo por pieza')
        if tiempo <= 0:
            raise ValueError('El tiempo por pieza debe ser mayor que 0.')
        segundos = tiempo * 60 if datos.get('unidad') == 'min' else tiempo
        segundos = segundos.quantize(CENTAVO, rounding=ROUND_HALF_UP)

        tarifa = None
        if admin and datos.get('tarifa'):
            tarifa = TarifaLaser.objects.filter(pk=_entero_o_none(datos.get('tarifa')), activa=True).first()
            if not tarifa:
                raise ValueError('La tarifa elegida no existe o está desactivada.')
        tarifa = tarifa or TarifaLaser.predeterminada_actual()
        if not tarifa:
            raise ValueError('No hay una tarifa por minuto configurada. Pide al administrador que la agregue.')

        r.descripcion = descripcion[:200]
        r.pieza = None
        r.segundos_por_pieza = segundos
        r.segundos_totales = segundos * cantidad
        r.tarifa = tarifa
        r.precio_aplicado = tarifa.precio_minuto
        r.total = (r.segundos_totales * tarifa.precio_minuto / 60).quantize(CENTAVO, rounding=ROUND_HALF_UP)
    else:
        pieza = PiezaLaser.objects.filter(pk=_entero_o_none(datos.get('pieza')), activa=True).first()
        if not pieza:
            raise ValueError('Elige una pieza del catálogo.')
        r.descripcion = pieza.nombre[:200]
        r.pieza = pieza
        r.tarifa = None
        r.segundos_por_pieza = Decimal(pieza.segundos_estimados) if pieza.segundos_estimados else None
        r.segundos_totales = (r.segundos_por_pieza or Decimal('0')) * cantidad
        r.precio_aplicado = pieza.precio_unitario
        r.total = (pieza.precio_unitario * cantidad).quantize(CENTAVO, rounding=ROUND_HALF_UP)

    if admin and datos.get('creado_en'):
        try:
            fecha = datetime.fromisoformat(str(datos['creado_en']))
        except ValueError:
            raise ValueError('La fecha y hora no son válidas.')
        if timezone.is_naive(fecha):
            fecha = timezone.make_aware(fecha)
        r.creado_en = fecha
    elif not registro:
        r.creado_en = timezone.now()
    return r


def _entero_o_none(valor):
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


def _registro_json(r, con_dinero):
    """Renglón para la lista. Sin montos si no es admin."""
    datos = {
        'id': r.pk,
        'hora': formato_fecha(timezone.localtime(r.creado_en), 'g:i a'),
        'fecha': formato_fecha(timezone.localtime(r.creado_en), 'd/m/Y g:i a'),
        'maquina': r.maquina_nombre,
        'descripcion': r.descripcion,
        'modalidad': r.modalidad,
        'cantidad': r.cantidad,
        'tiempo': _tiempo_texto(r.segundos_totales) if r.segundos_totales else '—',
    }
    if con_dinero:
        datos['precio_aplicado'] = _dinero(r.precio_aplicado)
        datos['total'] = _dinero(r.total)
    return datos


def _contexto_formulario(request, registro=None):
    admin = es_admin(request.user)
    ctx = {
        'admin': admin,
        'maquinas': MaquinaLaser.objects.filter(activa=True),
        'piezas': PiezaLaser.objects.filter(activa=True),
        'registro': registro,
    }
    if admin:
        tarifas = TarifaLaser.objects.filter(activa=True)
        ctx['tarifas'] = tarifas
        # Los precios solo llegan a la página del admin
        ctx['precios_laser'] = {
            'tarifas': {str(t.pk): str(t.precio_minuto) for t in tarifas},
            'piezas': {str(p.pk): str(p.precio_unitario) for p in ctx['piezas']},
            'predeterminada': str(TarifaLaser.predeterminada_actual().pk) if TarifaLaser.predeterminada_actual() else '',
        }
    # Sugerencias del campo "Pieza o trabajo": solo nombre y segundos (nunca el precio)
    ctx['piezas_lista'] = [{'id': p.pk, 'nombre': p.nombre, 'segundos': p.segundos_estimados or 0}
                           for p in ctx['piezas']]
    return ctx


# ── Registro (todos) ──

@login_required
def laser_registro(request):
    admin = es_admin(request.user)
    hoy = timezone.localdate()
    registros = RegistroLaser.objects.filter(creado_en__date=hoy)
    if not admin:
        registros = registros.filter(creado_por=request.user)
    ctx = _contexto_formulario(request)
    ctx['hoy'] = [_registro_json(r, admin) for r in registros[:100]]
    return render(request, 'gestion/laser_registro.html', ctx)


@login_required
@require_POST
def laser_registrar(request):
    admin = es_admin(request.user)
    try:
        datos = json.loads(request.body or '{}')
        registro = _calcular_registro(datos, admin)
        registro.creado_por = request.user
        registro.save()
    except ValueError as e:
        return JsonResponse({'ok': False, 'error': str(e)})
    except Exception:
        logger.exception('Error al registrar producción láser')
        return JsonResponse({'ok': False, 'error': 'No se pudo guardar. Intenta de nuevo.'})
    hoy = timezone.localdate() == timezone.localtime(registro.creado_en).date()
    return JsonResponse({'ok': True, 'hoy': hoy, 'registro': _registro_json(registro, admin)})


# ── Administrador: editar y eliminar ──

@login_required
@solo_admin
def laser_editar(request, pk):
    registro = get_object_or_404(RegistroLaser, pk=pk)
    if request.method == 'POST':
        try:
            datos = json.loads(request.body or '{}')
            with transaction.atomic():
                _calcular_registro(datos, True, registro).save()
        except ValueError as e:
            return JsonResponse({'ok': False, 'error': str(e)})
        except Exception:
            logger.exception('Error al editar registro láser %s', pk)
            return JsonResponse({'ok': False, 'error': 'No se pudo guardar. Intenta de nuevo.'})
        messages.success(request, 'Registro actualizado.')
        volver = request.GET.get('volver') or ''
        return JsonResponse({'ok': True, 'url': volver if volver.startswith('/laser/') else reverse('laser_historial')})

    ctx = _contexto_formulario(request, registro)
    ctx['inicial'] = {
        'modalidad': registro.modalidad,
        'maquina': registro.maquina_id or '',
        'descripcion': registro.descripcion if registro.modalidad == 'tiempo' else '',
        'pieza': registro.pieza_id or '',
        'cantidad': registro.cantidad,
        'tiempo': format(registro.segundos_por_pieza.normalize(), 'f') if registro.segundos_por_pieza else '',
        'tarifa': registro.tarifa_id or '',
        'creado_en': timezone.localtime(registro.creado_en).strftime('%Y-%m-%dT%H:%M'),
    }
    volver = request.GET.get('volver') or ''
    ctx['volver'] = volver if volver.startswith('/laser/') else reverse('laser_historial')
    return render(request, 'gestion/laser_registro.html', ctx)


@login_required
@solo_admin
@require_POST
def laser_eliminar(request, pk):
    get_object_or_404(RegistroLaser, pk=pk).delete()
    messages.success(request, 'Registro eliminado.')
    volver = request.POST.get('volver') or ''
    return redirect(volver if volver.startswith('/laser/') else reverse('laser_historial'))


# ── Administrador: historial, KPIs y corte ──

def _fecha_get(request, clave):
    try:
        return datetime.strptime(request.GET.get(clave, ''), '%Y-%m-%d').date()
    except ValueError:
        return None


def _filtrar(request):
    """Registros del periodo y filtros pedidos, y la descripción del filtro."""
    hoy = timezone.localdate()
    periodo = request.GET.get('periodo') or 'hoy'
    if periodo not in dict(PERIODOS):
        periodo = 'hoy'
    if periodo == 'semana':
        desde, hasta = hoy - timedelta(days=hoy.weekday()), hoy
    elif periodo == '15':
        desde, hasta = hoy - timedelta(days=14), hoy
    elif periodo == 'mes':
        desde, hasta = hoy.replace(day=1), hoy
    elif periodo == 'rango':
        desde = _fecha_get(request, 'desde') or hoy
        hasta = _fecha_get(request, 'hasta') or hoy
        if desde > hasta:
            desde, hasta = hasta, desde
    else:
        desde = hasta = hoy

    zona = timezone.get_current_timezone()
    inicio = timezone.make_aware(datetime.combine(desde, time.min), zona)
    fin = timezone.make_aware(datetime.combine(hasta + timedelta(days=1), time.min), zona)
    qs = RegistroLaser.objects.filter(creado_en__gte=inicio, creado_en__lt=fin).select_related('creado_por')

    maquina = _entero_o_none(request.GET.get('maquina'))
    maquina_obj = MaquinaLaser.objects.filter(pk=maquina).first() if maquina else None
    if maquina_obj:
        qs = qs.filter(maquina=maquina_obj)
    modalidad = request.GET.get('modalidad')
    if modalidad not in ('tiempo', 'fijo'):
        modalidad = ''
    if modalidad:
        qs = qs.filter(modalidad=modalidad)

    if desde == hasta:
        texto = formato_fecha(desde, 'd/m/Y')
    else:
        texto = f"{formato_fecha(desde, 'd/m/Y')} al {formato_fecha(hasta, 'd/m/Y')}"
    filtros = {
        'periodo': periodo, 'desde': desde, 'hasta': hasta, 'texto': texto,
        'maquina': maquina_obj, 'modalidad': modalidad,
        'modalidad_texto': dict(RegistroLaser.MODALIDADES).get(modalidad, 'Todas'),
    }
    return qs, filtros


def _resumen(qs):
    cero = Decimal('0')
    def suma(q):
        r = q.aggregate(total=Sum('total'), segundos=Sum('segundos_totales'),
                        piezas=Sum('cantidad'), n=Count('id_registro'))
        return {k: (v or cero) if k != 'n' else (v or 0) for k, v in r.items()}
    general = suma(qs)
    por_tiempo = suma(qs.filter(modalidad='tiempo'))
    por_fijo = suma(qs.filter(modalidad='fijo'))
    for d in (general, por_tiempo, por_fijo):
        d['horas'] = _horas_texto(d['segundos'])
        d['total_texto'] = _dinero(d['total'])
        d['piezas'] = int(d['piezas'])
    return {'general': general, 'tiempo': por_tiempo, 'fijo': por_fijo}


def _query_filtros(request):
    q = request.GET.copy()
    q.pop('page', None)
    return q.urlencode()


@login_required
@solo_admin
def laser_historial(request):
    qs, filtros = _filtrar(request)
    pagina = Paginator(qs, 300).get_page(request.GET.get('page'))
    return render(request, 'gestion/laser_historial.html', {
        'pagina': pagina,
        'filtros': filtros,
        'resumen': _resumen(qs),
        'periodos': PERIODOS,
        'maquinas': MaquinaLaser.objects.all(),
        'query': _query_filtros(request),
        'volver': request.get_full_path(),
    })


@login_required
@solo_admin
def laser_reporte(request):
    """Hoja imprimible (se guarda como PDF desde el navegador)."""
    qs, filtros = _filtrar(request)
    return render(request, 'gestion/laser_reporte.html', {
        'registros': qs,
        'filtros': filtros,
        'resumen': _resumen(qs),
        'cfg': ConfiguracionTicket.get_config(),
        'generado': timezone.localtime(),
        'query': _query_filtros(request),
    })


def _ticket_corte(request):
    """Corte del periodo con el mismo formato que el ticket de venta."""
    qs, filtros = _filtrar(request)
    cfg = ConfiguracionTicket.get_config()
    resumen = _resumen(qs)

    # Renglones agrupados por modalidad y descripción
    grupos = (qs.values('modalidad', 'descripcion')
              .annotate(piezas=Sum('cantidad'), segundos=Sum('segundos_totales'), total=Sum('total'))
              .order_by('modalidad', 'descripcion'))
    renglones = []
    for g in grupos:
        renglones.append({
            'nombre': g['descripcion'],
            'detalle': dict(RegistroLaser.MODALIDADES)[g['modalidad']],
            'tec': _horas_texto(g['segundos']) if g['segundos'] else '',
            'cant_precio': f"{g['piezas']} pza{'s' if g['piezas'] != 1 else ''}",
            'importe': _dinero(g['total']),
        })

    campos = [['Periodo', filtros['texto']]]
    if filtros['maquina']:
        campos.append(['Máquina', filtros['maquina'].nombre])
    if filtros['modalidad']:
        campos.append(['Modalidad', filtros['modalidad_texto']])
    campos.append(['Registros', str(resumen['general']['n'])])

    totales = []
    if not filtros['modalidad']:
        totales.append({'etq': 'Por tiempo', 'valor': resumen['tiempo']['total_texto']})
        totales.append({'etq': 'Precio fijo', 'valor': resumen['fijo']['total_texto']})
    totales.append({'etq': 'Tiempo total', 'valor': resumen['general']['horas'], 'separado': True})
    totales.append({'etq': 'Piezas', 'valor': f"{resumen['general']['piezas']:,}"})
    totales.append({'etq': 'TOTAL', 'valor': resumen['general']['total_texto'], 'grande': True})

    negocio = [cfg.direccion, f'Tel. {cfg.telefono}' if cfg.telefono else '']
    return {
        'logo_url': static('gestion/img/ticket-logo.png') if cfg.mostrar_logo else '',
        'nombre': cfg.nombre_negocio,
        'lema': 'Control láser · corte de producción',
        'negocio': [x for x in negocio if x],
        'folio': 'CORTE LÁSER',
        'fecha': formato_fecha(timezone.localtime(), 'd/m/Y g:i a'),
        'campos': campos,
        'renglones': renglones,
        'totales': totales,
        'mensaje_final': '',
        'politicas': [],
        'qr_url': '',
        'qr_texto': '',
    }


@login_required
@solo_admin
@xframe_options_sameorigin
def laser_ticket(request):
    return _render_ticket(request, _ticket_corte(request))


@login_required
@solo_admin
def laser_ticket_json(request):
    return JsonResponse({'ok': True, 'ticket': _ticket_corte(request)})


# ── Administrador: tarifas, piezas y máquinas ──

@login_required
@solo_admin
def laser_ajustes(request):
    if request.method == 'POST':
        try:
            _guardar_ajuste(request.POST)
        except ValueError as e:
            messages.error(request, str(e))
        return redirect(reverse('laser_ajustes') + '#' + (request.POST.get('tipo') or ''))
    return render(request, 'gestion/laser_ajustes.html', {
        'tarifas': TarifaLaser.objects.annotate(usos=Count('registrolaser')),
        'piezas': PiezaLaser.objects.annotate(usos=Count('registrolaser')),
        'maquinas': MaquinaLaser.objects.annotate(usos=Count('registrolaser')),
    })


MODELOS_AJUSTE = {'tarifa': TarifaLaser, 'pieza': PiezaLaser, 'maquina': MaquinaLaser}


def _guardar_ajuste(post):
    tipo = post.get('tipo')
    modelo = MODELOS_AJUSTE.get(tipo)
    if not modelo:
        raise ValueError('Ajuste no válido.')
    accion = post.get('accion', 'guardar')
    obj = modelo.objects.filter(pk=_entero_o_none(post.get('id'))).first() if post.get('id') else None
    if post.get('id') and not obj:
        raise ValueError('Ese elemento ya no existe.')

    if accion == 'activar' and obj:
        if tipo == 'tarifa' and obj.predeterminada and obj.activa:
            raise ValueError('No puedes desactivar la tarifa predeterminada. Elige otra predeterminada primero.')
        obj.activa = not obj.activa
        obj.save()
        return
    if accion == 'eliminar' and obj:
        if obj.registrolaser_set.exists():
            raise ValueError('Ya tiene registros: desactívalo en lugar de borrarlo.')
        if tipo == 'tarifa' and obj.predeterminada:
            raise ValueError('No puedes borrar la tarifa predeterminada.')
        obj.delete()
        return
    if accion == 'predeterminada' and tipo == 'tarifa' and obj:
        obj.predeterminada = True
        obj.save()
        return

    nombre = (post.get('nombre') or '').strip()
    if not nombre:
        raise ValueError('Escribe el nombre.')
    obj = obj or modelo()
    obj.nombre = nombre[:obj._meta.get_field('nombre').max_length]
    if tipo == 'tarifa':
        precio = _num(post.get('precio_minuto'), 'La tarifa')
        if precio < 0:
            raise ValueError('La tarifa no puede ser negativa.')
        obj.precio_minuto = precio.quantize(CENTAVO)
        if post.get('predeterminada') or not TarifaLaser.objects.filter(predeterminada=True).exclude(pk=obj.pk).exists():
            obj.predeterminada = True
    elif tipo == 'pieza':
        precio = _num(post.get('precio_unitario'), 'El precio')
        if precio < 0:
            raise ValueError('El precio no puede ser negativo.')
        obj.precio_unitario = precio.quantize(CENTAVO)
        segundos = _num(post.get('segundos_estimados'), 'El tiempo estimado')
        if post.get('unidad') == 'min':
            segundos *= 60
        obj.segundos_estimados = int(segundos.to_integral_value(ROUND_HALF_UP)) if segundos > 0 else None
    else:
        obj.orden = _entero_o_none(post.get('orden')) or 0
    obj.save()
