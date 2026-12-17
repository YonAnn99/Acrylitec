from .views import es_admin as _es_admin


def rol(request):
    """Expone `es_admin` a todas las plantillas con la misma regla que las vistas."""
    return {'es_admin': _es_admin(request.user)}
