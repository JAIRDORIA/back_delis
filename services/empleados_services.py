from flask import current_app
from MySQLdb import IntegrityError
from models.empleado_model import empleados
from utils.db import cursor_ctx


# ─────────────────────────────────────────────
#  HELPERS
# ─────────────────────────────────────────────

def _empleado_existe(cursor, id):
    cursor.execute("SELECT id FROM empleados WHERE id = %s", (id,))
    return cursor.fetchone() is not None


def _nombre_duplicado(cursor, nombre, excluir_id=None):
    """
    La columna `nombre` es utf8mb4_unicode_ci: la comparacion `=` es
    insensible a mayusculas y tildes, por eso no se usa LOWER().
    """
    if excluir_id is None:
        cursor.execute("SELECT id FROM empleados WHERE nombre = %s", (nombre,))
    else:
        cursor.execute(
            "SELECT id FROM empleados WHERE nombre = %s AND id != %s",
            (nombre, excluir_id)
        )
    return cursor.fetchone() is not None


# ─── Productos asignados (tabla empleado_productos) ───

def _productos_invalidos(cursor, producto_ids):
    """Ids de `producto_ids` que no existen o estan inactivos (lista vacia = todo ok)."""
    if not producto_ids:
        return []
    placeholders = ",".join(["%s"] * len(producto_ids))
    cursor.execute(
        f"SELECT id FROM productos WHERE activo = 1 AND id IN ({placeholders})",
        tuple(producto_ids)
    )
    validos = {f[0] for f in cursor.fetchall()}
    return [pid for pid in producto_ids if pid not in validos]


def _reemplazar_productos(cursor, empleado_id, producto_ids):
    """
    Reemplaza las asignaciones del empleado por `producto_ids` (sin commit).
    Solo borra las de productos ACTIVOS: las de productos desactivados se
    conservan ocultas y reaparecen si el producto se reactiva.
    """
    cursor.execute(
        """
        DELETE ep FROM empleado_productos ep
        JOIN productos p ON p.id = ep.producto_id
        WHERE ep.empleado_id = %s AND p.activo = 1
        """,
        (empleado_id,)
    )
    if producto_ids:
        cursor.executemany(
            "INSERT INTO empleado_productos (empleado_id, producto_id) VALUES (%s, %s)",
            [(empleado_id, pid) for pid in producto_ids]
        )


def _productos_por_empleado(cursor, empleado_ids):
    """{empleado_id: [{id, nombre}]} solo con productos activos, en UNA consulta."""
    if not empleado_ids:
        return {}
    placeholders = ",".join(["%s"] * len(empleado_ids))
    cursor.execute(
        f"""
        SELECT ep.empleado_id, p.id, p.nombre
        FROM empleado_productos ep
        JOIN productos p ON p.id = ep.producto_id
        WHERE ep.empleado_id IN ({placeholders}) AND p.activo = 1
        ORDER BY p.nombre
        """,
        tuple(empleado_ids)
    )
    por_empleado = {}
    for empleado_id, producto_id, nombre in cursor.fetchall():
        por_empleado.setdefault(empleado_id, []).append({"id": producto_id, "nombre": nombre})
    return por_empleado


def _mensaje_productos_invalidos(invalidos):
    return f"Productos inexistentes o inactivos: {invalidos}"


# ─────────────────────────────────────────────
#  LISTADOS
# ─────────────────────────────────────────────

def listado_empleados(activo=None):
    """
    Todos los empleados (o solo los de un estado) ordenados por nombre.
    Cada uno trae `productos` asignados (solo productos activos).
    """
    with cursor_ctx() as c:
        if activo is None:
            c.execute(
                "SELECT id, nombre, activo, created_at, updated_at FROM empleados ORDER BY nombre"
            )
        else:
            c.execute(
                "SELECT id, nombre, activo, created_at, updated_at FROM empleados "
                "WHERE activo = %s ORDER BY nombre",
                (activo,)
            )
        filas = c.fetchall()
        productos = _productos_por_empleado(c, [f[0] for f in filas])

    lista = []
    for f in filas:
        dato = empleados(f[0], f[1], f[2], f[3], f[4]).toDic()
        dato["productos"] = productos.get(f[0], [])
        lista.append(dato)
    return lista


def listado_empleados_activos():
    """Solo id y nombre de los empleados activos (para el selector de produccion)."""
    with cursor_ctx() as c:
        c.execute("SELECT id, nombre FROM empleados WHERE activo = 1 ORDER BY nombre")
        filas = c.fetchall()

    return [{"id": f[0], "nombre": f[1]} for f in filas]


# ─────────────────────────────────────────────
#  REGISTRO
# ─────────────────────────────────────────────

def registro_empleado(nombre, producto_ids=None):
    """`producto_ids` (opcional): productos que hace el empleado; misma transaccion."""
    producto_ids = producto_ids or []
    try:
        with cursor_ctx() as c:
            if _nombre_duplicado(c, nombre):
                return None, f"Ya existe un empleado con el nombre '{nombre}'"

            invalidos = _productos_invalidos(c, producto_ids)
            if invalidos:
                return None, _mensaje_productos_invalidos(invalidos)

            c.execute("INSERT INTO empleados (nombre) VALUES (%s)", (nombre,))
            nuevo_id = c.lastrowid
            _reemplazar_productos(c, nuevo_id, producto_ids)
            current_app.mysql.connection.commit()

            productos = _productos_por_empleado(c, [nuevo_id]).get(nuevo_id, [])

        dato = empleados(nuevo_id, nombre, 1).toDic()
        dato["productos"] = productos
        return dato, None
    except IntegrityError:
        # La columna es UNIQUE: cubre la carrera entre la validacion y el INSERT
        return None, f"Ya existe un empleado con el nombre '{nombre}'"


# ─────────────────────────────────────────────
#  ACTUALIZAR
# ─────────────────────────────────────────────

def actualizar_empleado(id, nombre=None, activo=None, producto_ids=None):
    """
    `producto_ids` None = no tocar las asignaciones; lista (incluso vacia) =
    reemplazarlas. Todo en la misma transaccion.
    """
    try:
        with cursor_ctx() as c:
            if not _empleado_existe(c, id):
                return None, "Empleado no encontrado"

            if nombre is not None and _nombre_duplicado(c, nombre, excluir_id=id):
                return None, f"Ya existe otro empleado con el nombre '{nombre}'"

            if producto_ids is not None:
                invalidos = _productos_invalidos(c, producto_ids)
                if invalidos:
                    return None, _mensaje_productos_invalidos(invalidos)

            # Los fragmentos del SET son literales fijos; los valores van parametrizados
            campos = []
            valores = []
            if nombre is not None:
                campos.append("nombre = %s")
                valores.append(nombre)
            if activo is not None:
                campos.append("activo = %s")
                valores.append(activo)
            campos.append("updated_at = CURRENT_TIMESTAMP")
            valores.append(id)

            c.execute(
                f"UPDATE empleados SET {', '.join(campos)} WHERE id = %s",
                tuple(valores)
            )
            if producto_ids is not None:
                _reemplazar_productos(c, id, producto_ids)
            current_app.mysql.connection.commit()

            c.execute(
                "SELECT id, nombre, activo, created_at, updated_at FROM empleados WHERE id = %s",
                (id,)
            )
            fila = c.fetchone()
            productos = _productos_por_empleado(c, [id]).get(id, [])

        dato = empleados(fila[0], fila[1], fila[2], fila[3], fila[4]).toDic()
        dato["productos"] = productos
        return dato, None
    except IntegrityError:
        return None, f"Ya existe otro empleado con el nombre '{nombre}'"
