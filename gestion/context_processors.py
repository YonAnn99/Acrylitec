from .views import es_admin as _es_admin, PERMISOS_SISTEMA


def rol(request):
    """Expone `es_admin` y `puede` (permisos extra) a todas las plantillas,
    con la misma regla que puede() de las vistas: {% if puede.eliminar_clientes %}."""
    user = request.user
    admin = _es_admin(user)
    return {
        'es_admin': admin,
        'puede': {
            codigo: admin or (user.is_authenticated and user.has_perm(f'gestion.{codigo}'))
            for codigo in PERMISOS_SISTEMA
        },
    }
