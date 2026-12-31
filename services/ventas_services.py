from flask import current_app, json
from models.venta_model import Ventas
from datetime import datetime
import math
from utils.db import cursor_ctx

# "Error" (tipos_pago=error): ventas donde la aritmetica de dinero no cuadra,
# es decir total != total_abonado + saldo_pendiente. 0.01 absorbe el redondeo
# de los DECIMAL. OJO: no habia definicion previa de "error" en el codigo; esta
# regla es una PROPUESTA (ver entrega) y es el unico punto a confirmar.
TOLERANCIA_ERROR = 0.01

# Medios de pago reales que existen en abonos.medio_pago.
MEDIOS_PAGO = ("efectivo", "transferencia", "otro")


class VentaNoEntregable(Exception):
    """La venta no cumple una regla de negocio para pasar a 'entregada'."""
    pass


def listado_ventas(pagina=1, limite=20, corte_id=None, q=None,cliente_id=None,
                   estados=None, tipos_pago=None):
    offset = (pagina - 1) * limite

    with cursor_ctx() as c:
        # Si no se especifica un corte, se trabaja con el corte abierto
        solo_corte = False
        if corte_id is None:
            c.execute("SELECT id FROM cortes WHERE estado = 'abierto' LIMIT 1")
            corte_abierto = c.fetchone()
            corte_actual = corte_abierto[0] if corte_abierto else None
        else:
            corte_actual = corte_id
            # El corte futuro solo debe listar sus propias ventas; la mezcla
            # de morosas de cortes cerrados es solo para abierto/cerrado.
            c.execute("SELECT estado FROM cortes WHERE id = %s", (corte_id,))
            fila_corte = c.fetchone()
            solo_corte = bool(fila_corte and fila_corte[0] == 'futuro')

        # Un solo dict de parametros para el COUNT y para los datos: los
        # placeholders son %(nombre)s y MySQLdb ignora las claves que una
        # consulta no usa (por eso 'limite'/'offset' sobran en el COUNT).
        params = {'limite': limite, 'offset': offset}

        # --- Grupo ESTADOS (OR dentro del grupo) ---
        # Sin el parametro: comportamiento identico al actual (nunca anuladas).
        if estados:
            marcadores = []
            for i, estado in enumerate(estados):
                clave = f"estado_{i}"
                marcadores.append(f"%({clave})s")
                params[clave] = estado
            where_clause = f"WHERE v.estado IN ({', '.join(marcadores)})"
        else:
            where_clause = "WHERE v.estado != 'anulada'"

        # --- Corte o cliente (misma logica que antes) ---
        if cliente_id is not None:
            where_clause += " AND v.cliente_id = %(cliente_id)s"
            params['cliente_id'] = cliente_id
        elif corte_actual is not None:
            if solo_corte:
                where_clause += " AND v.corte_id = %(corte)s"
            else:
                where_clause += " AND (v.corte_id = %(corte)s OR (v.saldo_pendiente > 0 AND co.estado = 'cerrado'))"
            params['corte'] = corte_actual

        # --- Busqueda por texto (q) ---
        if q:
            q_param = f"%{q}%"
            where_clause += " AND (v.id LIKE %(q)s OR cl.nombre LIKE %(q)s OR v.estado LIKE %(q)s)"
            params['q'] = q_param

        # --- Grupo TIPOS DE PAGO (OR dentro del grupo, AND con el resto) ---
        if tipos_pago:
            condiciones = []
            # Medios reales: EXISTS sobre abonos. Una venta puede tener abonos
            # en varios medios; con JOIN se duplicarian filas y el COUNT deja
            # de ser el real, por eso EXISTS.
            for i, medio in enumerate([m for m in tipos_pago if m in MEDIOS_PAGO]):
                clave = f"medio_{i}"
                condiciones.append(
                    f"EXISTS (SELECT 1 FROM abonos ab "
                    f"WHERE ab.venta_id = v.id AND ab.medio_pago = %({clave})s)"
                )
                params[clave] = medio
            if 'deben' in tipos_pago:
                condiciones.append("v.saldo_pendiente > 0")
            if 'error' in tipos_pago:
                condiciones.append(
                    "ABS(v.total - (v.total_abonado + v.saldo_pendiente)) > %(tolerancia)s"
                )
                params['tolerancia'] = TOLERANCIA_ERROR
            if condiciones:
                where_clause += " AND (" + " OR ".join(condiciones) + ")"

        # Consulta de total (mismo WHERE exacto que los datos)
        sql_count = f"""
            SELECT COUNT(*)
            FROM ventas v
            JOIN clientes cl ON cl.id = v.cliente_id
            JOIN cortes co ON co.id = v.corte_id
            {where_clause}
        """
        c.execute(sql_count, params)
        total = c.fetchone()[0]

        # Consulta de datos paginada. El LEFT JOIN agregado evita N+1:
        # una sola consulta trae lo pagado de domicilio de todas las ventas.
        sql_data = f"""
            SELECT v.id, v.cliente_id, cl.nombre, v.corte_id, co.numero,
                   v.usuario_id, v.fecha_venta, v.fecha_entrega,
                   v.total, v.valor_domicilio, v.total_abonado, v.saldo_pendiente,
                   v.estado, v.observacion,
                   CASE WHEN v.estado = 'anulada' THEN 0
                        ELSE GREATEST(v.valor_domicilio - COALESCE(dom.dom_pagado, 0), 0)
                   END AS domicilio_pendiente,
                   GREATEST(v.total - v.valor_domicilio, 0) AS subtotal_productos,
                   COALESCE(dc.dom_comprado, 0) AS domicilio_pagado_compra,
                   GREATEST(v.valor_domicilio - COALESCE(dc.dom_comprado, 0), 0) AS domicilio_pendiente_compra,
                   CASE WHEN v.valor_domicilio > 0
                             AND COALESCE(dc.dom_comprado, 0) >= v.valor_domicilio
                        THEN 1 ELSE 0 END AS domicilio_compra_completa,
                   v.recoge_en_local
            FROM ventas v
            JOIN clientes cl ON cl.id = v.cliente_id
            JOIN cortes co ON co.id = v.corte_id
            LEFT JOIN (
                SELECT venta_id, COALESCE(SUM(monto), 0) AS dom_pagado
                FROM abonos
                WHERE es_domicilio = 1
                GROUP BY venta_id
            ) dom ON dom.venta_id = v.id
            LEFT JOIN (
                SELECT venta_id, COALESCE(SUM(total), 0) AS dom_comprado
                FROM compras
                WHERE categoria = 'domicilio' AND eliminada = 0
                GROUP BY venta_id
            ) dc ON dc.venta_id = v.id
            {where_clause}
            ORDER BY v.id DESC
            LIMIT %(limite)s OFFSET %(offset)s
        """
        c.execute(sql_data, params)
        datos = c.fetchall()

    lista = []
    for p in datos:
        venta = Ventas(
            id              = p[0],
            cliente_id      = p[1],
            nombre_cliente  = p[2],
            corte_id        = p[3],
            corte_numero    = p[4],
            usuario_id      = p[5],
            fecha_venta     = p[6],
            fecha_entrega   = p[7],
            total           = p[8],
            total_abonado   = p[10],
            saldo_pendiente = p[11],
            estado          = p[12],
            observacion     = p[13],
            valor_domicilio     = p[9],
            domicilio_pendiente = p[14],
            subtotal_productos        = p[15],
            domicilio_pagado_compra   = p[16],
            domicilio_pendiente_compra= p[17],
            domicilio_compra_completa = bool(p[18]),
            recoge_en_local           = bool(p[19]),
        ).to_dict()
        lista.append(venta)

    return {
        "total"        : total,
        "pagina"       : pagina,
        "limite"       : limite,
        "total_paginas": -(-total // limite) if limite else 0,
        "datos"        : lista
    }
    
    
    
    
def ventas_con_domicilio(pagina=1, limite=20, q=None, solo_pendientes=False):
    """Ventas con domicilio, para el selector del modal de compras.

    Lista TODAS las ventas no anuladas con valor_domicilio > 0 (sin importar
    su estado). Cada fila trae lo pagado/pendiente AL DOMICILIARIO para que el
    front sugiera el monto restante; la suma puede superar valor_domicilio
    (el domicilio puede costar mas de lo cobrado).
    """
    offset = (pagina - 1) * limite

    where = "WHERE v.valor_domicilio > 0 AND v.estado != 'anulada'"
    params = {'limite': limite, 'offset': offset}
    if q:
        where += " AND (CAST(v.id AS CHAR) LIKE %(q)s OR cl.nombre LIKE %(q)s)"
        params['q'] = f"%{q}%"
    if solo_pendientes:
        where += " AND COALESCE(dc.dom_comprado, 0) < v.valor_domicilio"

    with cursor_ctx() as c:
        c.execute(f"""
            SELECT COUNT(*)
            FROM ventas v
            JOIN clientes cl ON cl.id = v.cliente_id
            LEFT JOIN (
                SELECT venta_id, COALESCE(SUM(total), 0) AS dom_comprado
                FROM compras
                WHERE categoria = 'domicilio' AND eliminada = 0
                GROUP BY venta_id
            ) dc ON dc.venta_id = v.id
            {where}
        """, params)
        total = c.fetchone()[0]

        c.execute(f"""
            SELECT v.id, v.cliente_id, cl.nombre, v.fecha_entrega, v.estado,
                   v.total, v.valor_domicilio,
                   GREATEST(v.total - v.valor_domicilio, 0) AS subtotal_productos,
                   COALESCE(dc.dom_comprado, 0) AS domicilio_pagado_compra,
                   GREATEST(v.valor_domicilio - COALESCE(dc.dom_comprado, 0), 0) AS domicilio_pendiente_compra,
                   CASE WHEN COALESCE(dc.dom_comprado, 0) >= v.valor_domicilio
                        THEN 1 ELSE 0 END AS domicilio_compra_completa
            FROM ventas v
            JOIN clientes cl ON cl.id = v.cliente_id
            LEFT JOIN (
                SELECT venta_id, COALESCE(SUM(total), 0) AS dom_comprado
                FROM compras
                WHERE categoria = 'domicilio' AND eliminada = 0
                GROUP BY venta_id
            ) dc ON dc.venta_id = v.id
            {where}
            ORDER BY v.id DESC
            LIMIT %(limite)s OFFSET %(offset)s
        """, params)
        datos = c.fetchall()

    return {
        "total"        : total,
        "pagina"       : pagina,
        "limite"       : limite,
        "total_paginas": -(-total // limite) if limite else 0,
        "datos"        : [
            {
                "id_venta"                  : p[0],
                "cliente_id"                : p[1],
                "nombre_cliente"            : p[2],
                "fecha_entrega"             : str(p[3]),
                "estado"                    : p[4],
                "total"                     : float(p[5]),
                "valor_domicilio"           : float(p[6]),
                "subtotal_productos"        : float(p[7]),
                "domicilio_pagado_compra"   : float(p[8]),
                "domicilio_pendiente_compra": float(p[9]),
                "domicilio_compra_completa" : bool(p[10]),
            } for p in datos
        ]
    }


def ventas_por_dia_semana(semanas):
    """
    Suma el INGRESO POR PRODUCTOS (total - valor_domicilio) por dia de la
    semana (Lun..Dom) en los ultimos 7*semanas dias corridos (incluye hoy,
    hora Colombia), segun fecha_entrega.

    El domicilio se excluye a proposito: no es ingreso, es dinero de paso que
    luego sale como compra categoria='domicilio' (ver GET /cortes/balance).

    Cada dia agrupa todos sus homologos (3 semanas => 3 lunes sumados).
    Excluye anuladas. fecha_entrega esta en UTC y Colombia no tiene horario de
    verano (UTC-5 fijo), por eso se desplaza 5 h para sacar el dia local.
    """
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    bogota = ZoneInfo("America/Bogota")
    utc = ZoneInfo("UTC")
    hoy = datetime.now(bogota).date()
    desde_local = hoy - timedelta(days=7 * semanas - 1)
    hasta_local = hoy + timedelta(days=1)  # exclusivo

    def a_utc(d):
        return (datetime(d.year, d.month, d.day, tzinfo=bogota)
                .astimezone(utc).strftime("%Y-%m-%d %H:%M:%S"))

    with cursor_ctx() as c:
        c.execute("""
            SELECT WEEKDAY(DATE_SUB(fecha_entrega, INTERVAL 5 HOUR)) AS dia,
                   COALESCE(SUM(GREATEST(total - valor_domicilio, 0)), 0),
                   COUNT(*)
            FROM ventas
            WHERE estado IN ('pendiente', 'entregada')
              AND fecha_entrega >= %s AND fecha_entrega < %s
            GROUP BY dia
        """, (a_utc(desde_local), a_utc(hasta_local)))
        filas = c.fetchall()

    nombres = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
    dias = [{"dia": i, "nombre": n, "total": 0.0, "cantidad": 0}
            for i, n in enumerate(nombres)]
    for dia, total, cantidad in filas:
        dias[int(dia)]["total"] = float(total)
        dias[int(dia)]["cantidad"] = int(cantidad)

    mejor = max(dias, key=lambda d: d["total"])
    return {
        "semanas": semanas,
        "desde": desde_local.isoformat(),
        "hasta": hoy.isoformat(),
        "dias": dias,
        "mejor_dia": ({"dia": mejor["dia"], "nombre": mejor["nombre"],
                       "total": mejor["total"]} if mejor["total"] > 0 else None),
    }


# Tope de puntos de la serie diaria (protege el payload si un corte dura meses
# o si hay un pedido pagado con fecha_entrega muy lejana).
MAX_DIAS_SERIE = 366


def serie_diaria_ventas(modo="corte", dias=30):
    """
    Serie diaria del INGRESO POR PRODUCTOS cobrado en ventas, agrupado por el
    dia de `fecha_entrega` en hora Colombia.

    Fuente: `abonos` con `es_domicilio = 0` (dinero cobrado por productos).
    Los abonos de domicilio NO son ingreso y quedan fuera de la serie; el
    domicilio es dinero de paso que luego sale como compra categoria
    'domicilio'. Una venta sin abonos de productos no aporta al punto.

    modo="corte": solo ventas del corte ABIERTO (ventas del corte futuro no
                  entran). El rango va del inicio del corte a hoy, y se
                  extiende hasta el ultimo dia con datos si hay ventas ya
                  abonadas con fecha_entrega futura (un abono posterior al dia
                  de entrega mueve el punto de ese dia, porque se mira el
                  acumulado).
    modo="dias" : ultimos `dias` dias corridos (hoy incluido), sin filtrar por
                  corte.

    `fecha_entrega` esta en UTC y Colombia no tiene horario de verano (UTC-5
    fijo): el dia local se saca con DATE_SUB(..., INTERVAL 5 HOUR). Siempre
    devuelve el rango completo con 0 en los dias sin ventas.
    None si modo="corte" y no hay corte abierto.
    """
    from datetime import date, timedelta
    from zoneinfo import ZoneInfo

    bogota = ZoneInfo("America/Bogota")
    utc = ZoneInfo("UTC")
    hoy = datetime.now(bogota).date()

    def a_utc(d):
        return (datetime(d.year, d.month, d.day, tzinfo=bogota)
                .astimezone(utc).strftime("%Y-%m-%d %H:%M:%S"))

    def a_bogota(dt):
        if dt is None:
            return hoy
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=utc)
        return dt.astimezone(bogota).date()

    corte = None
    with cursor_ctx() as c:
        if modo == "corte":
            c.execute("""
                SELECT id, numero, fecha_inicio
                FROM cortes WHERE estado = 'abierto' LIMIT 1
            """)
            corte = c.fetchone()
            if not corte:
                return None

            c.execute("""
                SELECT DATE(DATE_SUB(v.fecha_entrega, INTERVAL 5 HOUR)) AS dia,
                       COALESCE(SUM(a.monto), 0), COUNT(DISTINCT v.id)
                FROM abonos a
                JOIN ventas v ON v.id = a.venta_id
                WHERE v.estado IN ('pendiente', 'entregada')
                  AND a.es_domicilio = 0
                  AND v.corte_id = %s
                GROUP BY dia
                ORDER BY dia
            """, (corte[0],))
        else:
            c.execute("""
                SELECT DATE(DATE_SUB(v.fecha_entrega, INTERVAL 5 HOUR)) AS dia,
                       COALESCE(SUM(a.monto), 0), COUNT(DISTINCT v.id)
                FROM abonos a
                JOIN ventas v ON v.id = a.venta_id
                WHERE v.estado IN ('pendiente', 'entregada')
                  AND a.es_domicilio = 0
                  AND v.fecha_entrega >= %s AND v.fecha_entrega < %s
                GROUP BY dia
                ORDER BY dia
            """, (a_utc(hoy - timedelta(days=dias - 1)),
                  a_utc(hoy + timedelta(days=1))))
        filas = c.fetchall()

    totales = {}
    for dia, total, cantidad in filas:
        clave = dia.isoformat() if hasattr(dia, "isoformat") else str(dia)
        totales[clave] = (float(total), int(cantidad))

    if modo == "corte":
        desde = a_bogota(corte[2])
        fin = hoy
        if totales:
            fechas_datos = [date.fromisoformat(k) for k in totales]
            desde = min(desde, min(fechas_datos))
            fin = max(hoy, max(fechas_datos))
        if desde > fin:
            desde = fin
        desde = max(desde, fin - timedelta(days=MAX_DIAS_SERIE - 1))
    else:
        desde = hoy - timedelta(days=dias - 1)
        fin = hoy

    serie = []
    total_serie = 0.0
    cantidad_serie = 0
    dia_actual = desde
    while dia_actual <= fin:
        clave = dia_actual.isoformat()
        total, cantidad = totales.get(clave, (0.0, 0))
        serie.append({"fecha": clave, "total": total, "cantidad": cantidad})
        total_serie += total
        cantidad_serie += cantidad
        dia_actual += timedelta(days=1)

    return {
        "modo": modo,
        "desde": desde.isoformat(),
        "hasta": fin.isoformat(),
        "corte_id": corte[0] if corte else None,
        "corte_numero": corte[1] if corte else None,
        "corte_fecha_inicio": str(corte[2]) if corte and corte[2] else None,
        "dias": serie,
        "total": total_serie,
        "cantidad": cantidad_serie,
    }


def actualizar_detalle_venta(id, nuevo_detalle, valor_domicilio=None,
                             direccion_entrega=None, actualizar_direccion=False,
                             corte_id=None, usuario_id=None):
    with cursor_ctx() as c:
        # Verificar que la venta existe y está pendiente. FOR UPDATE evita
        # que entren abonos concurrentes mientras se validan los ya pagados.
        c.execute("""
            SELECT total_abonado, estado, valor_domicilio, corte_id
            FROM ventas WHERE id = %s FOR UPDATE
        """, (id,))
        venta = c.fetchone()
        if not venta or venta[1] != 'pendiente':
            return None

        corte_actual_id = venta[3]
        mover_corte = corte_id is not None and int(corte_id) != int(corte_actual_id)
        total_abonado = float(venta[0]) if venta[0] is not None else 0.0
        movs_a_borrar = []

        # Domicilio efectivo: el del body o, si no vino, el actual de la BD.
        if valor_domicilio is None:
            valor_domicilio = float(venta[2]) if venta[2] is not None else 0.0

        # Lo ya pagado: productos (es_domicilio=0) y domicilio (es_domicilio=1).
        c.execute("""
            SELECT
                COALESCE(SUM(CASE WHEN es_domicilio = 0 THEN monto ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN es_domicilio = 1 THEN monto ELSE 0 END), 0)
            FROM abonos
            WHERE venta_id = %s
        """, (id,))
        pagado_productos, pagado_domicilio = (float(x) for x in c.fetchone())

        # Nuevo total solo de productos/combos (se calcula antes de tocar la BD).
        nuevo_total_detalle = sum(
            float(item["cantidad"]) * float(item["precio_unitario"])
            for item in nuevo_detalle
        )

        if nuevo_total_detalle < pagado_productos:
            raise ValueError(
                f"la suma del detalle no puede ser menor que lo ya pagado en productos ({pagado_productos})"
            )
        if valor_domicilio < pagado_domicilio:
            raise ValueError(
                f"valor_domicilio no puede ser menor que el domicilio ya pagado ({pagado_domicilio})"
            )

        if mover_corte:
            # Solo se permite mover una venta del corte abierto al proximo
            # corte (futuro). Se replica lo que hacen los triggers de abonos
            # al crear/abonar una venta futura (ver
            # fix_mover_ventas_a_corte_futuro.sql): sus abonos no generan
            # movimientos_caja y su total_abonado suma al saldo_inicial del
            # corte futuro. Cambiar ventas.corte_id no dispara triggers.
            c.execute("SELECT estado FROM cortes WHERE id = %s", (corte_actual_id,))
            fila_origen = c.fetchone()
            if not fila_origen or fila_origen[0] != 'abierto':
                raise ValueError("solo puedes mover al próximo corte ventas del corte abierto")

            # Bloquea el corte destino para serializar las sumas a saldo_inicial.
            c.execute("SELECT estado FROM cortes WHERE id = %s FOR UPDATE", (corte_id,))
            fila_destino = c.fetchone()
            if not fila_destino:
                raise ValueError(f"el corte con id {corte_id} no existe")
            if fila_destino[0] != 'futuro':
                raise ValueError("solo puedes mover la venta al próximo corte (estado futuro)")

            if abs((pagado_productos + pagado_domicilio) - total_abonado) > 0.01:
                raise ValueError(
                    "no se puede mover la venta: la suma de abonos no coincide con total_abonado"
                )

            # Mismos movimientos que borra el script manual: los generados por
            # los abonos de esta venta (y sus ajustes), nunca los de otro corte.
            patron_correccion = "Correccion abono ID:%"
            patron_eliminacion = f"Eliminacion abono ID: % de venta ID: {id}"
            c.execute("""
                SELECT id, corte_id, tipo, monto
                FROM movimientos_caja
                WHERE referencia_id = %s
                  AND (concepto IN ('abono', 'venta')
                       OR (concepto = 'ajuste'
                           AND (descripcion LIKE %s OR descripcion LIKE %s)))
                FOR UPDATE
            """, (id, patron_correccion, patron_eliminacion))
            movs = c.fetchall()

            if any(m[1] != corte_actual_id for m in movs):
                raise ValueError(
                    "no se puede mover la venta: tiene movimientos de caja en otro corte"
                )
            neto_movs = sum(
                float(m[3]) if m[2] == 'ingreso' else -float(m[3]) for m in movs
            )
            if abs(neto_movs - total_abonado) > 0.01:
                raise ValueError(
                    "no se puede mover la venta: los movimientos de caja no cuadran con total_abonado"
                )
            movs_a_borrar = [m[0] for m in movs]

        # Borrar el detalle actual
        c.execute("DELETE FROM venta_detalle WHERE venta_id = %s", (id,))

        # Insertar los nuevos productos/combos
        for item in nuevo_detalle:
            es_combo = 1 if item.get("tipo") == "combo" else 0
            combo_id = item.get("combo_id", None)

            # FIX: si el combo trae composicion personalizada (item["productos"]),
            # se guarda en combo_productos -- antes se perdia aqui, dejando el
            # combo sin composicion (bug que afectaba tanto al panel de cocina
            # como al descuento real de inventario al entregar la venta).
            productos_personalizados = item.get("productos", None)
            combo_productos_json = None
            if es_combo and productos_personalizados and isinstance(productos_personalizados, list):
                combo_productos_json = json.dumps(productos_personalizados)

            c.execute("""
                INSERT INTO venta_detalle (venta_id, producto_id, combo_id, nombre_producto,
                                           cantidad, precio_unitario, es_combo, combo_productos)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                id,
                item.get("producto_id"),       # None para combos
                combo_id,                       # None para productos y para combos personalizados
                item["nombre_producto"],
                item["cantidad"],
                float(item["precio_unitario"]),
                es_combo,
                combo_productos_json
            ))

        # Traspaso de corte: borrar movimientos de caja de los abonos y sumar
        # total_abonado al saldo_inicial del corte futuro. NO se toca
        # abonos.corte_id (el dinero entro en el corte abierto) ni las compras
        # de domicilio ni el inventario.
        if mover_corte:
            if movs_a_borrar:
                marcadores = ", ".join(["%s"] * len(movs_a_borrar))
                c.execute(
                    f"DELETE FROM movimientos_caja WHERE id IN ({marcadores})",
                    tuple(movs_a_borrar),
                )
            c.execute("""
                UPDATE cortes
                SET saldo_inicial = saldo_inicial + %s
                WHERE id = %s AND estado = 'futuro'
            """, (total_abonado, corte_id))

        # Actualizar total = detalle + domicilio efectivo, el domicilio y,
        # solo si se movio, el corte de la venta.
        # direccion_entrega solo se escribe si vino en el body (ausente =
        # conserva la actual; vacio se normaliza a NULL en el controller).
        # NUNCA se toca clientes.direccion: es la direccion propia del pedido.
        corte_guardar = corte_id if mover_corte else corte_actual_id
        if actualizar_direccion:
            c.execute("""
                UPDATE ventas
                SET total = %s, valor_domicilio = %s, direccion_entrega = %s,
                    corte_id = %s
                WHERE id = %s
            """, (nuevo_total_detalle + valor_domicilio, valor_domicilio,
                  direccion_entrega, corte_guardar, id))
        else:
            c.execute("""
                UPDATE ventas
                SET total = %s, valor_domicilio = %s, corte_id = %s
                WHERE id = %s
            """, (nuevo_total_detalle + valor_domicilio, valor_domicilio,
                  corte_guardar, id))

        if mover_corte and usuario_id is not None:
            c.execute("""
                INSERT INTO auditoria (usuario_id, accion, tabla_afectada, registro_id,
                                       descripcion, datos_anteriores, datos_nuevos)
                VALUES (%s, 'UPDATE', 'ventas', %s, %s, %s, %s)
            """, (
                usuario_id,
                id,
                f"Venta #{id} movida del corte {corte_actual_id} al corte futuro {corte_id}",
                json.dumps({
                    "corte_id": corte_actual_id,
                    "total_abonado": total_abonado,
                    "movimientos_caja_eliminados": movs_a_borrar,
                }),
                json.dumps({
                    "corte_id": corte_id,
                    "saldo_inicial_sumar": total_abonado,
                }),
            ))

        current_app.mysql.connection.commit()

    return obtener_venta_detalle(id)


def obtener_venta_detalle(id):
    with cursor_ctx() as c:
        # datos de la venta
        # direccion_entrega: la del pedido (propia de la venta, NULL si no tiene).
        # NO se mezcla con la direccion del cliente: eso solo lo hace el panel de cocina.
        c.execute("""
            SELECT v.id, v.cliente_id, cl.nombre, v.corte_id,
                   v.usuario_id, v.fecha_venta, v.fecha_entrega,
                   v.total, v.valor_domicilio, v.total_abonado,
                   v.saldo_pendiente, v.estado, v.direccion_entrega,
                   v.recoge_en_local, v.observacion
            FROM ventas v
            JOIN clientes cl ON cl.id = v.cliente_id
            WHERE v.id = %s
        """, (id,))
        venta = c.fetchone()

        if not venta:
            return None

        # detalle de productos (se agrega combo_productos: sin esto, un combo
        # personalizado no se puede reconstruir al editar la venta)
        c.execute("""
            SELECT producto_id, nombre_producto,
                   cantidad, precio_unitario, subtotal, es_combo, combo_id,
                   combo_productos
            FROM venta_detalle
            WHERE venta_id = %s
        """, (id,))
        detalle = c.fetchall()

        # abonos de la venta
        c.execute("""
            SELECT a.id, a.monto, a.fecha, a.medio_pago, a.observacion,
                   a.medio_pago_id, mp.nombre AS medio_pago_nombre,
                   a.es_domicilio
            FROM abonos a
            LEFT JOIN medios_pago mp ON mp.id = a.medio_pago_id
            WHERE a.venta_id = %s
            ORDER BY a.fecha ASC
        """, (id,))
        abonos = c.fetchall()

        # pagos al domiciliario: compras categoria='domicilio' no anuladas
        # (eliminada = 0). Es distinto del cobro al cliente (abonos es_domicilio).
        c.execute("""
            SELECT COALESCE(SUM(total), 0), COUNT(*)
            FROM compras
            WHERE venta_id = %s AND categoria = 'domicilio' AND eliminada = 0
        """, (id,))
        compras_domicilio = c.fetchone()

    def _combo_productos(valor):
        """La columna es JSON; MySQLdb puede devolverla como texto o bytes.
        Se parsea aqui para que el frontend reciba un array real, no un
        string con JSON adentro."""
        if valor is None:
            return None
        if isinstance(valor, (list, dict)):
            return valor
        if isinstance(valor, (bytes, bytearray)):
            valor = valor.decode()
        try:
            return json.loads(valor)
        except (ValueError, TypeError):
            return None

    es_anulada = venta[11] == 'anulada'
    if es_anulada:
        pagado_domicilio = 0.0
        pagado_productos = 0.0
    else:
        pagado_domicilio = sum(float(a[1]) for a in abonos if a[7])
        pagado_productos = sum(float(a[1]) for a in abonos if not a[7])
    subtotal_productos = float(venta[7]) - float(venta[8])
    domicilio_pendiente = 0.0 if es_anulada else float(venta[8]) - pagado_domicilio
    productos_pendiente = 0.0 if es_anulada else subtotal_productos - pagado_productos

    # Pago AL DOMICILIARIO (compras categoria='domicilio'), no el cobro al
    # cliente. No depende de que la venta este pagada.
    domicilio_pagado_compra = float(compras_domicilio[0] or 0)
    domicilio_pendiente_compra = max(0.0, float(venta[8]) - domicilio_pagado_compra)
    domicilio_compra_completa = (float(venta[8]) > 0
                                 and domicilio_pagado_compra >= float(venta[8]))

    return {
        "id"              : venta[0],
        "cliente_id"      : venta[1],
        "nombre_cliente"  : venta[2],
        "corte_id"        : venta[3],
        "usuario_id"      : venta[4],
        "fecha_venta"     : str(venta[5]),
        "fecha_entrega"   : str(venta[6]),
        "total"           : float(venta[7]),
        "valor_domicilio" : float(venta[8]),
        "domicilio_pagado"     : pagado_domicilio,
        "domicilio_pendiente"  : domicilio_pendiente,
        # Pago AL DOMICILIARIO (compras categoria='domicilio'). NO es el cobro
        # al cliente: ese es domicilio_pagado/domicilio_pendiente.
        "domicilio_pagado_compra"     : domicilio_pagado_compra,
        "domicilio_pendiente_compra"  : domicilio_pendiente_compra,
        "domicilio_compra_completa"   : domicilio_compra_completa,
        "subtotal_productos"   : subtotal_productos,
        "productos_pagado"     : pagado_productos,
        "productos_pendiente"  : productos_pendiente,
        "total_abonado"   : float(venta[9]),
        "saldo_pendiente" : float(venta[10]),
        "estado"          : venta[11],
        "direccion_entrega": venta[12],
        "recoge_en_local" : bool(venta[13]),
        "observacion"     : venta[14],
        "detalle"         : [
            {
                "producto_id"    : d[0],
                "nombre_producto": d[1],
                "cantidad"       : d[2],
                "precio_unitario": float(d[3]),
                "subtotal"       : float(d[4]),
                "es_combo"       : d[5],
                "combo_id"       : d[6],
                "combo_productos": _combo_productos(d[7]),
            } for d in detalle
        ],
        "abonos": [
            {
                "id"         : a[0],
                "monto"      : float(a[1]),
                "fecha"      : str(a[2]),
                "medio_pago" : a[3],
                "medio_pago_id"    : a[5],
                "medio_pago_nombre": a[6],
                "es_domicilio": bool(a[7]),
                "observacion": a[4]
            } for a in abonos
        ]
    }
def descontar_inventario_combo(combo_id, cantidad_combos, c):
    # traer productos del combo
    c.execute("""
        SELECT cd.producto_id, cd.cantidad_unidades,
               p.unidades_por_bandeja
        FROM combo_detalle cd
        JOIN productos p ON p.id = cd.producto_id
        WHERE cd.combo_id = %s
    """, (combo_id,))
    productos = c.fetchall()

    for producto in productos:
        producto_id          = producto[0]
        unidades_necesarias  = producto[1] * cantidad_combos
        unidades_por_bandeja = producto[2]

        # traer inventario actual
        c.execute("""
            SELECT stock_actual, unidades_sueltas
            FROM inventario WHERE producto_id = %s
        """, (producto_id,))
        inv = c.fetchone()

        if inv:
            stock_actual     = inv[0]
            unidades_sueltas = inv[1]
        else:
            stock_actual     = 0
            unidades_sueltas = 0

        # calcular total disponible en unidades
        total_disponible = (stock_actual * unidades_por_bandeja) + unidades_sueltas
        total_restante   = total_disponible - unidades_necesarias

        # Fórmula corregida: permite sueltas negativas
        nuevas_bandejas = int(total_restante / unidades_por_bandeja)
        nuevas_sueltas  = total_restante - (nuevas_bandejas * unidades_por_bandeja)

        # actualizar inventario
        if inv:
            c.execute("""
                UPDATE inventario
                SET stock_actual     = %s,
                    unidades_sueltas = %s
                WHERE producto_id = %s
            """, (nuevas_bandejas, nuevas_sueltas, producto_id))
        else:
            c.execute("""
                INSERT INTO inventario (producto_id, stock_actual, unidades_sueltas)
                VALUES (%s, %s, %s)
            """, (producto_id, nuevas_bandejas, nuevas_sueltas))
            
            
            
            
            
            

def descontar_inventario_combo_personalizado(productos_personalizados, cantidad_combos, c):
    for producto in productos_personalizados:
        producto_id          = producto["producto_id"]
        unidades_necesarias  = producto["cantidad_unidades"] * cantidad_combos

        # Obtener unidades_por_bandeja del producto real
        c.execute("SELECT unidades_por_bandeja FROM productos WHERE id = %s", (producto_id,))
        prod = c.fetchone()
        if not prod:
            continue
        unidades_por_bandeja = prod[0]

        # Obtener inventario actual
        c.execute("""
            SELECT stock_actual, unidades_sueltas
            FROM inventario WHERE producto_id = %s
        """, (producto_id,))
        inv = c.fetchone()

        if inv:
            stock_actual     = inv[0]
            unidades_sueltas = inv[1]
        else:
            stock_actual     = 0
            unidades_sueltas = 0

        total_disponible = (stock_actual * unidades_por_bandeja) + unidades_sueltas
        total_restante = total_disponible - unidades_necesarias

        nuevas_bandejas = int(total_restante / unidades_por_bandeja)
        nuevas_sueltas  = total_restante - (nuevas_bandejas * unidades_por_bandeja)

        if inv:
            c.execute("""
                UPDATE inventario
                SET stock_actual     = %s,
                    unidades_sueltas = %s
                WHERE producto_id = %s
            """, (nuevas_bandejas, nuevas_sueltas, producto_id))
        else:
            c.execute("""
                INSERT INTO inventario (producto_id, stock_actual, unidades_sueltas)
                VALUES (%s, %s, %s)
            """, (producto_id, nuevas_bandejas, nuevas_sueltas))
            


            
def registro(cliente_id, corte_id, usuario_id,
             fecha_entrega, total, detalle, abonos_iniciales=None, observacion=None,
             direccion_entrega=None, valor_domicilio=0, recoge_en_local=False):
    with cursor_ctx() as c:
        c.execute("SELECT nombre FROM clientes WHERE id = %s", (cliente_id,))
        cliente = c.fetchone()
        nombre_cliente = cliente[0] if cliente else ''

        c.execute("""
            INSERT INTO ventas (cliente_id, corte_id, usuario_id,
                                fecha_entrega, direccion_entrega, total,
                                nombre_cliente, observacion, valor_domicilio,
                                recoge_en_local)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (cliente_id, corte_id, usuario_id, fecha_entrega, direccion_entrega,
              total, nombre_cliente, observacion, valor_domicilio,
              1 if recoge_en_local else 0))


        venta_id = c.lastrowid

        # 2. insertar cada producto del detalle
        for item in detalle:
            es_combo = 1 if item.get("tipo") == "combo" else 0
            combo_id = item.get("combo_id", None)
            productos_personalizados = item.get("productos", None)
            combo_productos_json = None
            if es_combo and productos_personalizados and isinstance(productos_personalizados, list):
                combo_productos_json = json.dumps(productos_personalizados)

            c.execute("""
                INSERT INTO venta_detalle (venta_id, producto_id, nombre_producto,
                                           cantidad, precio_unitario, es_combo, combo_id,combo_productos)
                VALUES (%s, %s, %s, %s, %s, %s, %s,%s)
            """, (
                venta_id,
                item.get("producto_id"),
                item["nombre_producto"],
                item["cantidad"],
                item["precio_unitario"],
                es_combo,
                combo_id,
                combo_productos_json
            ))

            # si es combo descontar inventario con lógica de unidades y sueltas
                    # Ya no se descuenta inventario al crear la venta
            # El descuento se hará cuando la venta se marque como "entregada"
        # 3. insertar abono inicial si el cliente pago algo
        #    abonos.corte_id = corte en que ENTRA el dinero (el abierto), no el
        #    de la venta, igual que POST /abonos. Si la venta es de corte
        #    futuro, el trigger igual suma a su saldo_inicial, y al abrirse ese
        #    corte balance_corte_actual resta las transferencias como
        #    transferencia_adelantada (exige a.corte_id <> v.corte_id).
        if abonos_iniciales:
            c.execute("SELECT id FROM cortes WHERE estado = 'abierto' LIMIT 1")
            fila_abierto = c.fetchone()
            corte_abono = fila_abierto[0] if fila_abierto else corte_id
            for abono in abonos_iniciales:
                if abono.get("monto", 0) <= 0:
                    continue
                c.execute("""
                    INSERT INTO abonos (venta_id, corte_id, usuario_id,
                                        monto, fecha, observacion, medio_pago,
                                        medio_pago_id, es_domicilio)
                    VALUES (%s, %s, %s, %s, NOW(), %s, %s, %s, %s)
                """, (
                    venta_id,
                    corte_abono,
                    usuario_id,
                    abono["monto"],
                    abono.get("observacion", None),
                    abono.get("medio_pago", "efectivo"),
                    abono.get("medio_pago_id"),
                    abono.get("es_domicilio", False)
                ))


        # 4. Regla de direccion: si el cliente NO tiene direccion registrada,
        #    esta primera direccion del pedido pasa a ser la suya.
        #    Si ya tiene, no se toca (la del modal es solo para este pedido).
        #    UPDATE condicional: no pisa una direccion registrada entre tanto.
        #    Va en el MISMO cursor/conexion, antes del commit, para que forme
        #    parte de la misma transaccion que el INSERT de la venta.
        if direccion_entrega:
            c.execute("SELECT direccion FROM clientes WHERE id = %s", (cliente_id,))
            fila = c.fetchone()
            direccion_actual = fila[0] if fila else None
            if direccion_actual is None or str(direccion_actual).strip() == "":
                c.execute("""
                    UPDATE clientes
                    SET direccion = %s, updated_at = NOW()
                    WHERE id = %s
                      AND (direccion IS NULL OR TRIM(direccion) = '')
                """, (direccion_entrega, cliente_id))

        current_app.mysql.connection.commit()

    return obtener_venta(venta_id)
    
    

def generar_comprobante(venta_id):
    with cursor_ctx() as c:
        # verificar si ya existe comprobante
        c.execute("""
            SELECT id, numero, fecha_emision
            FROM comprobantes
            WHERE venta_id = %s
        """, (venta_id,))
        comp_existente = c.fetchone()

        # si no existe lo creamos
        if not comp_existente:
            # generar numero secuencial
            c.execute("SELECT COUNT(*) FROM comprobantes")
            total = c.fetchone()[0]
            numero = f"COMP-{str(total + 1).zfill(4)}"

            c.execute("""
                INSERT INTO comprobantes (venta_id, numero)
                VALUES (%s, %s)
            """, (venta_id, numero))
            current_app.mysql.connection.commit()

            c.execute("""
                SELECT id, numero, fecha_emision
                FROM comprobantes WHERE venta_id = %s
            """, (venta_id,))
            comp = c.fetchone()
        else:
            comp = comp_existente

        # traer datos completos de la venta
        c.execute("""
            SELECT v.id, cl.nombre, v.fecha_venta, v.fecha_entrega,
                   v.total, v.valor_domicilio, v.total_abonado,
                   v.saldo_pendiente, v.estado
            FROM ventas v
            JOIN clientes cl ON cl.id = v.cliente_id
            WHERE v.id = %s
        """, (venta_id,))
        venta = c.fetchone()

        # lo pagado por tipo (una sola consulta agregada)
        c.execute("""
            SELECT COALESCE(SUM(CASE WHEN es_domicilio = 0 THEN monto ELSE 0 END), 0),
                   COALESCE(SUM(CASE WHEN es_domicilio = 1 THEN monto ELSE 0 END), 0)
            FROM abonos
            WHERE venta_id = %s
        """, (venta_id,))
        pagado = c.fetchone()

        # traer detalle de productos
        c.execute("""
            SELECT nombre_producto, cantidad,
                   precio_unitario, subtotal
            FROM venta_detalle
            WHERE venta_id = %s
        """, (venta_id,))
        detalle = c.fetchall()

    es_anulada = venta[8] == 'anulada'
    pagado_productos = 0.0 if es_anulada else float(pagado[0])
    pagado_domicilio = 0.0 if es_anulada else float(pagado[1])
    subtotal_productos = float(venta[4]) - float(venta[5])
    domicilio_pendiente = 0.0 if es_anulada else float(venta[5]) - pagado_domicilio
    productos_pendiente = 0.0 if es_anulada else subtotal_productos - pagado_productos

    return {
        "numero"          : comp[1],
        "fecha_emision"   : str(comp[2]),
        "venta_id"        : venta[0],
        "nombre_cliente"  : venta[1],
        "fecha_venta"     : str(venta[2]),
        "fecha_entrega"   : str(venta[3]),
        "total"           : float(venta[4]),
        "valor_domicilio" : float(venta[5]),
        "domicilio_pagado"     : pagado_domicilio,
        "domicilio_pendiente"  : domicilio_pendiente,
        "subtotal_productos"   : subtotal_productos,
        "productos_pagado"     : pagado_productos,
        "productos_pendiente"  : productos_pendiente,
        "total_abonado"   : float(venta[6]),
        "saldo_pendiente" : float(venta[7]),
        "estado"          : venta[8],
        "detalle"         : [
            {
                "nombre_producto": d[0],
                "cantidad"       : d[1],
                "precio_unitario": float(d[2]),
                "subtotal"       : float(d[3])
            } for d in detalle
        ]
    }

def obtener_venta(id):
    with cursor_ctx() as c:
        c.execute("""
            SELECT v.id, v.cliente_id, c.nombre, v.corte_id, v.usuario_id,
                   v.fecha_venta, v.fecha_entrega, v.total, v.valor_domicilio,
                   v.total_abonado, v.saldo_pendiente, v.estado, v.observacion,
                   v.recoge_en_local
            FROM ventas v
            JOIN clientes c ON c.id = v.cliente_id
            WHERE v.id = %s
        """, (id,))
        venta = c.fetchone()
    if venta:
        return {
            "id"              : venta[0],
            "cliente_id"      : venta[1],
            "nombre_cliente"  : venta[2],
            "corte_id"        : venta[3],
            "usuario_id"      : venta[4],
            "fecha_venta"     : str(venta[5]),
            "fecha_entrega"   : str(venta[6]),
            "total"           : float(venta[7]),
            "valor_domicilio" : float(venta[8]),
            "total_abonado"   : float(venta[9]),
            "saldo_pendiente" : float(venta[10]),
            "estado"          : venta[11],
            "observacion"     : venta[12],
            "recoge_en_local" : bool(venta[13]),
        }
    return None

def actualizar_venta(id, fecha_entrega, estado):
    with cursor_ctx() as c:
        # Obtener el estado anterior para saber si estamos entregando
        c.execute("SELECT estado, valor_domicilio FROM ventas WHERE id = %s", (id,))
        venta_anterior = c.fetchone()
        if not venta_anterior:
            return None
        estado_anterior = venta_anterior[0]
        valor_domicilio = venta_anterior[1] or 0

        # Regla: una venta con domicilio no puede pasar a 'entregada' hasta que
        # se le haya pagado COMPLETO al domiciliario (compras vigentes con
        # categoria='domicilio' cuyo total cubra valor_domicilio). Se valida
        # antes de cualquier UPDATE y en la misma transaccion.
        if estado == 'entregada' and estado_anterior != 'entregada' and valor_domicilio > 0:
            c.execute("""
                SELECT COALESCE(SUM(total), 0)
                FROM compras
                WHERE venta_id = %s
                  AND categoria = 'domicilio'
                  AND eliminada = 0
            """, (id,))
            pagado_domiciliario = c.fetchone()[0] or 0
            if pagado_domiciliario < valor_domicilio:
                raise VentaNoEntregable(
                    "No se puede marcar como entregada: falta pagar al "
                    "domiciliario (pagado ${:,.0f} de ${:,.0f})".format(
                        float(pagado_domiciliario), float(valor_domicilio)
                    )
                )

        # Reprogramacion: si cocina ya la habia marcado entregada y el admin
        # cambia la fecha/hora de entrega dejandola pendiente, se quita la
        # marca para que el pedido vuelva al panel de cocina en su nueva hora
        # (y salga del aviso "por confirmar"). Va ANTES del UPDATE principal
        # para comparar contra la fecha_entrega vieja. Si la fecha no cambia,
        # no hace nada.
        if estado == 'pendiente':
            c.execute("""
                UPDATE ventas
                SET entregada_cocina_at = NULL,
                    entregada_cocina_por = NULL
                WHERE id = %s
                  AND estado = 'pendiente'
                  AND entregada_cocina_at IS NOT NULL
                  AND NOT (fecha_entrega <=> %s)
            """, (id, fecha_entrega))

        # El total NO se escribe aca: lo calcula POST /ventas o
        # PUT /ventas/<id>/detalle. El "total" del payload se ignora.
        c.execute("""
            UPDATE ventas
            SET fecha_entrega = %s,
                estado        = %s
            WHERE id = %s
        """, (fecha_entrega, estado, id))

        # Si la venta pasa a "entregada" por primera vez, descontar inventario
        if estado == 'entregada' and estado_anterior != 'entregada':
            descontar_inventario_venta(id)

        current_app.mysql.connection.commit()

    return obtener_venta(id)

def revertir_inventario_detalle(venta_id):
    with cursor_ctx() as c:
        # Obtener solo el detalle de los combos de la venta
        c.execute("""
            SELECT producto_id, cantidad, es_combo, combo_id, combo_productos
            FROM venta_detalle
            WHERE venta_id = %s AND es_combo = 1
        """, (venta_id,))
        detalles_combos = c.fetchall()

        for d in detalles_combos:
            producto_id = d[0]
            cantidad = d[1]          # Cantidad de combos
            es_combo = d[2]
            combo_id = d[3]
            combo_productos_json = d[4]

            # Siempre será un combo, así que podemos omitir la verificación de es_combo
            if combo_productos_json:
                # Combo personalizado: revertir usando la lista guardada
                productos_personalizados = json.loads(combo_productos_json)
                for prod in productos_personalizados:
                    pid = prod["producto_id"]
                    unidades_a_sumar = prod["cantidad_unidades"] * cantidad

                    # Sumar al inventario (inverso de descontar)
                    _sumar_inventario(pid, unidades_a_sumar, c)
            else:
                # Combo normal: obtener componentes del combo real
                c.execute("SELECT producto_id, cantidad_unidades FROM combo_detalle WHERE combo_id = %s", (combo_id,))
                componentes = c.fetchall()
                for comp in componentes:
                    pid = comp[0]
                    unidades_a_sumar = comp[1] * cantidad
                    _sumar_inventario(pid, unidades_a_sumar, c)

        current_app.mysql.connection.commit()



def _sumar_inventario(producto_id, unidades_a_sumar, cursor):
    """
    Suma unidades a un producto respetando la lógica de bandejas/unidades sueltas.
    """
    # Obtener unidades por bandeja del producto
    cursor.execute("SELECT unidades_por_bandeja FROM productos WHERE id = %s", (producto_id,))
    prod = cursor.fetchone()
    if not prod:
        return
    unidades_por_bandeja = prod[0]

    # Obtener inventario actual
    cursor.execute("""
        SELECT stock_actual, unidades_sueltas
        FROM inventario WHERE producto_id = %s
    """, (producto_id,))
    inv = cursor.fetchone()

    if inv:
        stock_actual = inv[0]
        unidades_sueltas = inv[1]
    else:
        stock_actual = 0
        unidades_sueltas = 0

    # Calcular total disponible en unidades
    total_disponible = (stock_actual * unidades_por_bandeja) + unidades_sueltas
    total_nuevo = total_disponible + unidades_a_sumar

    # Calcular nuevas bandejas y sueltas
    nuevas_bandejas = int(total_nuevo / unidades_por_bandeja)
    nuevas_sueltas  = total_nuevo - (nuevas_bandejas * unidades_por_bandeja)
    # Actualizar inventario
    if inv:
        cursor.execute("""
            UPDATE inventario
            SET stock_actual = %s, unidades_sueltas = %s
            WHERE producto_id = %s
        """, (nuevas_bandejas, nuevas_sueltas, producto_id))
    else:
        cursor.execute("""
            INSERT INTO inventario (producto_id, stock_actual, unidades_sueltas)
            VALUES (%s, %s, %s)
        """, (producto_id, nuevas_bandejas, nuevas_sueltas))
        
       
       


def descontar_inventario_venta(venta_id):
    with cursor_ctx() as c:
        # Obtener todo el detalle de la venta (productos normales y combos)
        c.execute("""
            SELECT producto_id, cantidad, es_combo, combo_id, combo_productos
            FROM venta_detalle
            WHERE venta_id = %s
        """, (venta_id,))
        detalle = c.fetchall()

        for d in detalle:
            producto_id = d[0]       # None si es combo
            cantidad = d[1]          # Cantidad de productos o de combos
            es_combo = d[2]
            combo_id = d[3]
            combo_productos_json = d[4]

            if es_combo:
                if combo_productos_json:
                    # Combo personalizado: usar la lista guardada
                    productos_personalizados = json.loads(combo_productos_json)
                    descontar_inventario_combo_personalizado(
                        productos_personalizados,
                        cantidad,
                        c
                    )
                else:
                    # Combo normal
                    descontar_inventario_combo(
                        combo_id,
                        cantidad,
                        c
                    )
            else:
                # Producto normal: descontar directamente las bandejas
                # Manejar inserción si no existe el producto en inventario
                c.execute("""
                    UPDATE inventario
                    SET stock_actual = stock_actual - %s
                    WHERE producto_id = %s
                """, (cantidad, producto_id))
                if c.rowcount == 0:
                    c.execute("""
                        INSERT INTO inventario (producto_id, stock_actual, unidades_sueltas)
                        VALUES (%s, -%s, 0)
                    """, (producto_id, cantidad))

        current_app.mysql.connection.commit()

def anular_venta(id):
    compras_dom = (0, 0)
    with cursor_ctx() as c:
        venta = obtener_venta(id)
        if not venta or venta['estado'] not in ('pendiente', 'entregada'):
            return None

        # Compras de domicilio ligadas: NO se anulan ni se borran. El egreso
        # ya ocurrio en el corte en que se hizo la compra (los cortes cerrados
        # no se recalculan) y la compra es un hecho independiente. Solo se
        # informan en la respuesta para que el admin decida.
        c.execute("""
            SELECT COUNT(*), COALESCE(SUM(total), 0)
            FROM compras
            WHERE venta_id = %s AND categoria = 'domicilio' AND eliminada = 0
        """, (id,))
        compras_dom = c.fetchone()

        # Solo revertir inventario de combos si la venta estaba entregada
        if venta['estado'] == 'entregada':
            revertir_inventario_detalle(id)

        # Cambiar estado a anulada (dispara el trigger)
        c.execute("""
            UPDATE ventas SET estado = 'anulada'
            WHERE id = %s
        """, (id,))

        # Resetear total_abonado
        c.execute("""
            UPDATE ventas SET total_abonado = 0
            WHERE id = %s
        """, (id,))

        current_app.mysql.connection.commit()

    resultado = obtener_venta(id)
    if resultado is not None:
        cantidad = int(compras_dom[0] or 0)
        resultado["compras_domicilio"] = cantidad
        resultado["compras_domicilio_total"] = float(compras_dom[1] or 0)
        resultado["advertencia"] = (
            f"la venta tiene {cantidad} compra(s) de domicilio vigente(s) por "
            f"{float(compras_dom[1] or 0):.2f}; no se anularon automaticamente "
            f"porque el egreso ya quedo registrado en su corte. "
            f"Eliminelas con DELETE /compras/<id> si corresponde."
        ) if cantidad else None
    return resultado