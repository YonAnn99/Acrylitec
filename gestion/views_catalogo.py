"""
Catálogo en línea: panel del administrador (/ajustes/catalogo/) y página pública
(/catalogo/<slug>/). El cliente arma su pedido y lo manda por WhatsApp; aquí no se
cobra ni se descuenta inventario: el equipo confirma y cobra como siempre.
"""
import io
import json
import re
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.core.files.storage import default_storage
from django.db.models import Count
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_POST

from .models import (
    CategoriaCatalogo, ConfiguracionCatalogo, ConfiguracionTicket, EventoCatalogo,
    ProductoCatalogo, Productos, VarianteCatalogo,
)
from .views import _decimal, _validar_imagen, _whatsapp_negocio, es_admin

solo_admin = user_passes_test(es_admin, login_url='/sin-permiso/')

VARIABLES_MENSAJE = ['{nombre_cliente}', '{tipo_pedido}', '{lista_productos}', '{subtotal_estimado}', '{notas}']
EVENTOS_PUBLICOS = ('agregar', 'envio', 'medida', 'laser')
TOPE_EVENTOS_SESION = 100
TABS = ('productos', 'personalizar')  # la vista previa va siempre al lado


# ── Ayudantes ───────────────────────────────────────────────

def _whatsapp_catalogo(cfg):
    """Número para wa.me: el del catálogo o, si está vacío, el de Configuración → Ticket."""
    digitos = re.sub(r'\D', '', cfg.whatsapp or '')
    if not digitos:
        return _whatsapp_negocio(ConfiguracionTicket.get_config())
    if len(digitos) == 10:
        digitos = '52' + digitos
    return digitos


def _whatsapp_legible(digitos):
    if not digitos:
        return ''
    if digitos.startswith('52') and len(digitos) == 12:
        return f'+52 {digitos[2:4]} {digitos[4:8]} {digitos[8:]}'
    return '+' + digitos


def _url_publica(request, cfg):
    return request.build_absolute_uri(reverse('catalogo_publico', args=[cfg.slug]))


def _logo_url(cfg):
    return f'/media/{cfg.logo}' if cfg.logo else static('gestion/img/ticket-logo.png')


def _precio(producto, ficha):
    """
    Precio que ve el cliente: el de catálogo y si no, el fijo del POS.
    Sin precio fijo (se cobra por medida): "desde" el precio de catálogo o "a cotizar".
    """
    if producto.precio_fijo is not None:
        precio = ficha.precio_catalogo if ficha and ficha.precio_catalogo is not None else producto.precio_fijo
        return precio, 'fijo'
    if ficha and ficha.precio_catalogo is not None:
        return ficha.precio_catalogo, 'desde'
    return None, 'cotizar'


def _ficha_de(producto):
    try:
        return producto.catalogo
    except ProductoCatalogo.DoesNotExist:
        return None


def _qr_png(url, scale=6, border=2):
    import segno
    return segno.make(url, error='h').png_data_uri(scale=scale, border=border)


def _registrar_evento(request, tipo, producto=None):
    """
    Cuenta el evento salvo que la sesión ya llegó al tope (evita inflar los números).
    Lo que hace el equipo con sesión iniciada (pruebas, revisar el catálogo) no cuenta.
    """
    if request.user.is_authenticated:
        return False
    total = request.session.get('catalogo_eventos', 0)
    if total >= TOPE_EVENTOS_SESION:
        return False
    EventoCatalogo.objects.create(tipo=tipo, producto=producto)
    request.session['catalogo_eventos'] = total + 1
    return True


def _cfg_por_slug(slug):
    cfg = ConfiguracionCatalogo.get_config()
    if slug != cfg.slug:
        raise Http404
    return cfg


def _productos_publicos():
    """Datos de los productos publicados para la página pública (nunca costo, utilidad ni stock)."""
    fichas = (ProductoCatalogo.objects.filter(publicado=True)
              .select_related('producto', 'categoria')
              .prefetch_related('producto__fotos')
              .prefetch_related('variantes')
              .order_by('-destacado', 'producto__nombre'))
    etiquetas = dict(ProductoCatalogo.ETIQUETAS)
    # Popularidad = veces que se agregó al pedido en los últimos 90 días (para "Ordenar por")
    desde = timezone.now() - timedelta(days=90)
    popularidad = dict(EventoCatalogo.objects.filter(tipo='agregar', creado_en__gte=desde, producto__isnull=False)
                       .values_list('producto').annotate(n=Count('id')))
    datos = []
    for f in fichas:
        p = f.producto
        precio, modo = _precio(p, f)
        variantes = [v for v in f.variantes.all() if v.activo]
        datos.append({
            'id': p.pk,
            'nombre': p.nombre or 'Sin nombre',
            'detalle': p.detalle or '',
            'descripcion': f.descripcion,
            'medidas': f.medidas,
            'sku': f.sku,
            'categoria': f.categoria_id,
            'categoria_nombre': f.categoria.nombre if f.categoria else '',
            'etiqueta': etiquetas.get(f.etiqueta, '') if f.etiqueta else '',
            'destacado': f.destacado,
            'popularidad': popularidad.get(p.pk, 0),
            'foto': f'/media/{p.foto}' if p.foto else '',
            # Galería en orden; la primera es la principal (la de la tarjeta)
            'fotos': [f'/media/{x.archivo}' for x in p.fotos.all()] or ([f'/media/{p.foto}'] if p.foto else []),
            'precio': str(precio) if precio is not None else None,
            'modo': modo,
            'colores': [{'id': v.pk, 'nombre': v.nombre} for v in sorted(variantes, key=lambda v: (v.orden, v.pk)) if v.tipo == 'color'],
            'espesores': [{'id': v.pk, 'nombre': v.nombre, 'ajuste': str(v.ajuste_precio)}
                          for v in sorted(variantes, key=lambda v: (v.orden, v.pk)) if v.tipo == 'espesor'],
        })
    return datos


def _kpis():
    desde = timezone.now() - timedelta(days=30)
    eventos = EventoCatalogo.objects.filter(creado_en__gte=desde)
    top = (eventos.filter(tipo='agregar', producto__isnull=False)
           .values('producto__nombre').annotate(n=Count('id')).order_by('-n', 'producto__nombre')[:3])
    return {
        'vistas': eventos.filter(tipo='vista').count(),
        'envios': eventos.filter(tipo='envio').count(),
        'medidas': eventos.filter(tipo='medida').count(),
        'laser': eventos.filter(tipo='laser').count(),
        'top': [{'nombre': t['producto__nombre'] or 'Sin nombre', 'n': t['n']} for t in top],
    }


# ── Panel del administrador ─────────────────────────────────

def _guardar_personalizar(request, cfg):
    """Guarda la pestaña Personalizar. Devuelve una lista de errores (vacía si todo bien)."""
    post = request.POST
    errores = []
    titulo = (post.get('titulo') or '').strip()
    if not titulo:
        errores.append('El catálogo necesita un título.')
    slug = slugify(post.get('slug') or '')[:40]
    if not slug:
        errores.append('La dirección del catálogo solo puede llevar letras, números y guiones.')
    whatsapp = (post.get('whatsapp') or '').strip()
    digitos = re.sub(r'\D', '', whatsapp)
    if whatsapp and not 10 <= len(digitos) <= 15:
        errores.append('El WhatsApp debe tener 10 dígitos (o con código de país, hasta 15).')
    acento = post.get('acento')
    if acento not in dict(ConfiguracionCatalogo.ACENTOS):
        acento = cfg.acento
    plantilla = (post.get('plantilla_mensaje') or '').strip() or ConfiguracionCatalogo.PLANTILLA
    if '{lista_productos}' not in plantilla:
        errores.append('La plantilla del mensaje debe incluir {lista_productos}.')

    logo = request.FILES.get('logo')
    logo_path = None
    if logo:
        try:
            ext = _validar_imagen(logo)
            logo_path = default_storage.save(f'catalogo/{uuid.uuid4().hex}{ext}', logo)
        except ValueError as e:
            errores.append(str(e))
    if errores:
        return errores

    cfg.titulo = titulo[:80]
    cfg.slug = slug
    cfg.descripcion = (post.get('descripcion') or '').strip()[:240]
    cfg.banner = (post.get('banner') or '').strip()[:160]
    cfg.acento = acento
    cfg.whatsapp = whatsapp[:40]
    cfg.plantilla_mensaje = plantilla[:1500]
    cfg.horario = (post.get('horario') or '').strip()[:120]
    cfg.tiempo_entrega = (post.get('tiempo_entrega') or '').strip()[:120]
    cfg.aviso_anticipo = (post.get('aviso_anticipo') or '').strip()[:160]
    cfg.mensaje_compartir = (post.get('mensaje_compartir') or '').strip()[:240]
    cfg.mensaje_mantenimiento = (post.get('mensaje_mantenimiento') or '').strip()[:240]
    cfg.mostrar_laser = bool(post.get('mostrar_laser'))
    cfg.laser_titulo = (post.get('laser_titulo') or '').strip()[:80] or 'Corte y grabado láser'
    cfg.laser_texto = (post.get('laser_texto') or '').strip()[:300]
    if logo_path:
        cfg.logo = logo_path
    elif post.get('quitar_logo'):
        cfg.logo = ''
    cfg.save()
    return []


def _ajuste(valor):
    try:
        ajuste = _decimal(valor)
    except (InvalidOperation, ValueError):
        raise ValueError('El ajuste de precio debe ser un número.')
    if ajuste < 0:
        raise ValueError('El ajuste de precio no puede ser negativo.')
    return ajuste


def _foto_categoria(request, cat):
    """Guarda la foto subida para la categoría o la quita. Lanza ValueError si no es imagen."""
    archivo = request.FILES.get('foto')
    if archivo:
        ext = _validar_imagen(archivo)
        cat.foto = default_storage.save(f'catalogo/categorias/{uuid.uuid4().hex}{ext}', archivo)
    elif request.POST.get('quitar_foto'):
        cat.foto = ''


def _guardar_listas(request):
    """Altas, cambios y bajas de categorías y variantes. Devuelve (mensaje, es_error)."""
    post = request.POST
    accion = post.get('accion')
    nombre = (post.get('nombre') or '').strip()[:60]
    try:
        if accion == 'categoria_nueva':
            if not nombre:
                return 'Escribe el nombre de la categoría.', True
            cat = CategoriaCatalogo(nombre=nombre, orden=CategoriaCatalogo.objects.count())
            _foto_categoria(request, cat)
            cat.save()
            return f'Categoría "{nombre}" agregada.', False
        if accion == 'categoria_guardar':
            cat = get_object_or_404(CategoriaCatalogo, pk=post.get('id'))
            if not nombre:
                return 'La categoría necesita un nombre.', True
            cat.nombre = nombre
            _foto_categoria(request, cat)
            cat.save(update_fields=['nombre', 'foto'])
            return 'Categoría guardada.', False
        if accion == 'categoria_borrar':
            cat = get_object_or_404(CategoriaCatalogo, pk=post.get('id'))
            cat.delete()  # los productos quedan sin categoría (SET_NULL)
            return f'Categoría "{cat.nombre}" eliminada.', False
        if accion == 'variante_nueva':
            tipo = post.get('tipo')
            if tipo not in dict(VarianteCatalogo.TIPOS):
                return 'Tipo de variante no válido.', True
            if not nombre:
                return 'Escribe el nombre de la variante.', True
            ajuste = _ajuste(post.get('ajuste_precio')) if tipo == 'espesor' else Decimal('0')
            orden = VarianteCatalogo.objects.filter(tipo=tipo).count()
            VarianteCatalogo.objects.create(tipo=tipo, nombre=nombre, ajuste_precio=ajuste, orden=orden)
            return f'"{nombre}" agregado.', False
        if accion == 'variante_guardar':
            var = get_object_or_404(VarianteCatalogo, pk=post.get('id'))
            if not nombre:
                return 'La variante necesita un nombre.', True
            var.nombre = nombre
            var.ajuste_precio = _ajuste(post.get('ajuste_precio')) if var.tipo == 'espesor' else Decimal('0')
            var.activo = bool(post.get('activo'))
            var.save()
            return f'"{nombre}" guardado.', False
        if accion == 'variante_borrar':
            var = get_object_or_404(VarianteCatalogo, pk=post.get('id'))
            var.delete()
            return f'"{var.nombre}" eliminado.', False
    except ValueError as e:
        return str(e), True
    return 'Acción no válida.', True


@login_required
@solo_admin
def catalogo_admin(request):
    cfg = ConfiguracionCatalogo.get_config()
    tab = request.GET.get('tab') if request.GET.get('tab') in TABS else 'productos'

    if request.method == 'POST':
        accion = request.POST.get('accion')
        if accion == 'personalizar':
            errores = _guardar_personalizar(request, cfg)
            for e in errores:
                messages.error(request, e)
            if not errores:
                messages.success(request, 'Catálogo actualizado.')
        else:
            texto, es_error = _guardar_listas(request)
            (messages.error if es_error else messages.success)(request, texto)
        return redirect(f"{reverse('catalogo_admin')}?tab=personalizar")

    categorias = list(CategoriaCatalogo.objects.all())
    variantes = list(VarianteCatalogo.objects.all())
    productos = (Productos.objects.select_related('catalogo__categoria')
                 .prefetch_related('catalogo__variantes').order_by('nombre'))
    filas = []
    for p in productos:
        f = _ficha_de(p)
        precio, modo = _precio(p, f)
        filas.append({
            'p': p,
            'f': f,
            'publicado': bool(f and f.publicado),
            'destacado': bool(f and f.destacado),
            'precio': precio,
            'modo': modo,
            'ficha_json': {
                'categoria': f.categoria_id if f else None,
                'sku': f.sku if f else '',
                'descripcion': f.descripcion if f else '',
                'medidas': f.medidas if f else '',
                'variantes': [v.pk for v in f.variantes.all()] if f else [],
            },
        })
    conteos = {
        'todos': len(filas),
        'publicados': sum(1 for x in filas if x['publicado']),
        'ocultos': sum(1 for x in filas if not x['publicado']),
        'destacados': sum(1 for x in filas if x['destacado']),
    }
    url = _url_publica(request, cfg)
    whatsapp = _whatsapp_catalogo(cfg)
    return render(request, 'gestion/catalogo_admin.html', {
        'cfg': cfg,
        'tab': tab,
        'filas': filas,
        'conteos': conteos,
        'categorias': categorias,
        'colores': [v for v in variantes if v.tipo == 'color'],
        'espesores': [v for v in variantes if v.tipo == 'espesor'],
        'etiquetas': ProductoCatalogo.ETIQUETAS,
        'acentos': ConfiguracionCatalogo.ACENTOS,
        'variables': VARIABLES_MENSAJE,
        'kpis': _kpis(),
        'url_publica': url,
        'qr_img': _qr_png(url),
        'logo_url': _logo_url(cfg),
        'whatsapp_efectivo': _whatsapp_legible(whatsapp),
        'whatsapp_del_ticket': not cfg.whatsapp and bool(whatsapp),
        'texto_compartir': f'{cfg.mensaje_compartir} {url}'.strip(),
        'fichas_json': {str(x['p'].pk): x['ficha_json'] for x in filas},
    })


@login_required
@solo_admin
@require_POST
def catalogo_estado(request):
    cfg = ConfiguracionCatalogo.get_config()
    cfg.activo = request.POST.get('activo') == '1'
    cfg.save(update_fields=['activo', 'actualizado'])
    return JsonResponse({'ok': True, 'activo': cfg.activo})


@login_required
@solo_admin
@require_POST
def catalogo_producto_guardar(request, pk):
    """Guarda uno o varios campos del producto en el catálogo (AJAX). No toca el POS."""
    producto = get_object_or_404(Productos, pk=pk)
    try:
        data = json.loads(request.body or b'{}')
        if not isinstance(data, dict):
            raise ValueError
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'Datos no válidos.'}, status=400)

    ficha, _ = ProductoCatalogo.objects.get_or_create(producto=producto)
    campos = []
    try:
        for campo in ('publicado', 'destacado'):
            if campo in data:
                setattr(ficha, campo, bool(data[campo]))
                campos.append(campo)
        if 'precio_catalogo' in data:
            valor = data['precio_catalogo']
            if valor in (None, ''):
                ficha.precio_catalogo = None
            else:
                try:
                    precio = _decimal(valor)
                except (InvalidOperation, ValueError):
                    raise ValueError('El precio de catálogo debe ser un número.')
                if precio < 0:
                    raise ValueError('El precio de catálogo no puede ser negativo.')
                if precio >= Decimal('100000000'):
                    raise ValueError('El precio de catálogo es demasiado grande.')
                ficha.precio_catalogo = precio.quantize(Decimal('0.01'))
            campos.append('precio_catalogo')
        if 'etiqueta' in data:
            if data['etiqueta'] not in dict(ProductoCatalogo.ETIQUETAS):
                raise ValueError('Etiqueta no válida.')
            ficha.etiqueta = data['etiqueta']
            campos.append('etiqueta')
        if 'categoria' in data:
            cat = data['categoria']
            if cat in (None, ''):
                ficha.categoria = None
            else:
                ficha.categoria = CategoriaCatalogo.objects.filter(pk=cat).first()
                if ficha.categoria is None:
                    raise ValueError('La categoría no existe.')
            campos.append('categoria')
        for campo, maximo in (('sku', 40), ('descripcion', 1000), ('medidas', 80)):
            if campo in data:
                setattr(ficha, campo, str(data[campo] or '').strip()[:maximo])
                campos.append(campo)
        variantes = None
        if 'variantes' in data:
            ids = data['variantes']
            if not isinstance(ids, list):
                raise ValueError('Variantes no válidas.')
            try:
                ids = {int(i) for i in ids}
            except (TypeError, ValueError):
                raise ValueError('Variantes no válidas.')
            variantes = list(VarianteCatalogo.objects.filter(pk__in=ids))
            if len(variantes) != len(ids):
                raise ValueError('Alguna variante ya no existe.')
    except ValueError as e:
        return JsonResponse({'ok': False, 'error': str(e)}, status=400)

    if campos:
        ficha.save(update_fields=campos)
    if variantes is not None:
        ficha.variantes.set(variantes)
    precio, modo = _precio(producto, ficha)
    return JsonResponse({
        'ok': True,
        'publicado': ficha.publicado,
        'destacado': ficha.destacado,
        'precio': str(precio) if precio is not None else None,
        'modo': modo,
    })


@login_required
@solo_admin
def catalogo_qr(request, formato):
    """QR del catálogo en alta resolución, listo para imprimir."""
    if formato not in ('png', 'svg'):
        raise Http404
    import segno
    cfg = ConfiguracionCatalogo.get_config()
    qr = segno.make(_url_publica(request, cfg), error='h')
    buffer = io.BytesIO()
    if formato == 'svg':
        qr.save(buffer, kind='svg', scale=20, border=4)
        tipo = 'image/svg+xml'
    else:
        qr.save(buffer, kind='png', scale=30, border=4)
        tipo = 'image/png'
    respuesta = HttpResponse(buffer.getvalue(), content_type=tipo)
    respuesta['Content-Disposition'] = f'attachment; filename="catalogo-{cfg.slug}-qr.{formato}"'
    return respuesta


# ── Página pública ──────────────────────────────────────────

def catalogo_raiz(request):
    return redirect('catalogo_publico', slug=ConfiguracionCatalogo.get_config().slug)


def _contexto_publico(request, cfg, vista_previa):
    productos = _productos_publicos()
    ids_cat = {p['categoria'] for p in productos if p['categoria']}
    # Foto del círculo: la de la categoría o, si no tiene, la del primer producto con foto
    foto_producto = {}
    for p in productos:
        if p['categoria'] and p['foto']:
            foto_producto.setdefault(p['categoria'], p['foto'])
    categorias = [{'id': c.pk, 'nombre': c.nombre,
                   'foto': f'/media/{c.foto}' if c.foto else foto_producto.get(c.pk, '')}
                  for c in CategoriaCatalogo.objects.filter(pk__in=ids_cat)]
    generales = VarianteCatalogo.objects.filter(activo=True)
    whatsapp = _whatsapp_catalogo(cfg)
    return {
        'cfg': cfg,
        'logo_url': _logo_url(cfg),
        'whatsapp': whatsapp,
        'vista_previa': vista_previa,
        'productos': productos,
        'datos': {
            'productos': productos,
            'categorias': categorias,
            'colores': [{'id': v.pk, 'nombre': v.nombre} for v in generales if v.tipo == 'color'],
            'espesores': [{'id': v.pk, 'nombre': v.nombre} for v in generales if v.tipo == 'espesor'],
            'whatsapp': whatsapp,
            'plantilla': cfg.plantilla_mensaje,
            'titulo': cfg.titulo,
            'tiempo_entrega': cfg.tiempo_entrega,
            'horario': cfg.horario,
            'url_evento': '' if vista_previa else reverse('catalogo_evento', args=[cfg.slug]),
        },
    }


@ensure_csrf_cookie
@xframe_options_sameorigin
def catalogo_publico(request, slug):
    cfg = _cfg_por_slug(slug)
    vista_previa = request.GET.get('vista_previa') == '1' and es_admin(request.user)
    if not cfg.activo and not vista_previa:
        respuesta = render(request, 'gestion/catalogo_mantenimiento.html', {
            'cfg': cfg, 'logo_url': _logo_url(cfg), 'whatsapp': _whatsapp_catalogo(cfg),
        })
        respuesta['X-Robots-Tag'] = 'noindex, nofollow'
        return respuesta
    if not vista_previa and not request.session.get('catalogo_vista'):
        if _registrar_evento(request, 'vista'):
            request.session['catalogo_vista'] = True
    respuesta = render(request, 'gestion/catalogo_publico.html', _contexto_publico(request, cfg, vista_previa))
    if vista_previa:
        respuesta['X-Robots-Tag'] = 'noindex, nofollow'
    return respuesta


def catalogo_imprimir(request, slug):
    """Listado limpio para guardar como PDF o reenviar a clientes corporativos."""
    cfg = _cfg_por_slug(slug)
    if not cfg.activo and not es_admin(request.user):
        raise Http404
    productos = _productos_publicos()
    grupos = {}
    for p in productos:
        grupos.setdefault(p['categoria_nombre'] or 'Otros productos', []).append(p)
    orden = [c.nombre for c in CategoriaCatalogo.objects.all()]
    secciones = sorted(grupos.items(), key=lambda g: (orden.index(g[0]) if g[0] in orden else len(orden), g[0]))
    whatsapp = _whatsapp_catalogo(cfg)
    return render(request, 'gestion/catalogo_imprimir.html', {
        'cfg': cfg,
        'logo_url': _logo_url(cfg),
        'secciones': secciones,
        'whatsapp': _whatsapp_legible(whatsapp),
        'url_publica': _url_publica(request, cfg),
        'fecha': timezone.localdate(),
    })


@require_POST
def catalogo_evento(request, slug):
    """Analítica básica desde la página pública: agregado, pedido enviado o medida especial."""
    cfg = _cfg_por_slug(slug)
    if not cfg.activo:
        return JsonResponse({'ok': False}, status=404)
    try:
        data = json.loads(request.body or b'{}')
        tipo = data.get('tipo')
        producto_id = data.get('producto')
    except (ValueError, AttributeError):
        return JsonResponse({'ok': False}, status=400)
    if tipo not in EVENTOS_PUBLICOS:
        return JsonResponse({'ok': False}, status=400)
    producto = None
    if tipo == 'agregar':
        try:
            producto_id = int(producto_id)
        except (TypeError, ValueError):
            return JsonResponse({'ok': False}, status=400)
        ficha = ProductoCatalogo.objects.filter(producto_id=producto_id, publicado=True).select_related('producto').first()
        if ficha is None:
            return JsonResponse({'ok': False}, status=400)
        producto = ficha.producto
    return JsonResponse({'ok': _registrar_evento(request, tipo, producto)})
