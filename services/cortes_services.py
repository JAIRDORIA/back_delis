from flask import current_app
from models.corte_model import cortes
from utils.db import cursor_ctx


def listado_cortes(pagina=1, limite=20):
    offset = (pagina - 1) * limite

    with cursor_ctx() as c:
        c.execute("SELECT COUNT(*) FROM cortes")
        total = c.fetchone()[0]

        c.execute("""
            SELECT id, numero, fecha_inicio, fecha_cierre,
                   estado, saldo_inicial
            FROM cortes
            ORDER BY numero ASC
            LIMIT %s OFFSET %s
        """, (limite, offset))
        datos = c.fetchall()
    print(datos)
    lista = []
    for p in datos:
        lista.append({
            "id"           : p[0],
            "numero"       : p[1],
            "fecha_inicio" : str(p[2]) if p[2] else None,
            "fecha_cierre" : str(p[3]) if p[3] else None,
            "estado"       : p[4],
            "saldo_inicial": float(p[5])
        })
    return {
         "total"        : total,
         "pagina"       : pagina,
         "limite"       : limite,
         "total_paginas": -(-total // limite),
         "datos"        : lista
     }

def obtener_corte(id):
    with cursor_ctx() as c:
        c.execute("""
            SELECT id, numero, fecha_inicio, fecha_cierre, estado, saldo_inicial
            FROM cortes 
            WHERE id = %s
        """, (id,))
        corte = c.fetchone()
    if corte:
        return {
            "id"           : corte[0],
            "numero"       : corte[1],
            "fecha_inicio" : str(corte[2]) if corte[2] else None,
            "fecha_cierre" : str(corte[3]) if corte[3] else None,
            "estado"       : corte[4],
            "saldo_inicial": float(corte[5])
        }
    return None

def registrar_primer_corte():
    with cursor_ctx() as c:
        # Verificar que no exista ningun corte
        # si ya existe no se puede crear el primer corte de nuevo
        c.execute("SELECT COUNT(*) FROM cortes")
        total = c.fetchone()[0]

        if total > 0:
            return None  # ya existen cortes, no hace nada

        # Crear corte 1 abierto con fecha inicio ahora
        c.execute("""
            INSERT INTO cortes (numero, fecha_inicio, fecha_cierre, estado, saldo_inicial)
            VALUES (%s, NOW(), NULL, %s, %s)
        """, (1, 'abierto', 0.00))

        # Crear corte 2 futuro sin fechas
        c.execute("""
            INSERT INTO cortes (numero, fecha_inicio, fecha_cierre, estado, saldo_inicial)
            VALUES (%s, NULL, NULL, %s, %s)
        """, (2, 'futuro', 0.00))

        current_app.mysql.connection.commit()

        # Traer el corte 1 recien creado para devolverlo
        c.execute("""
            SELECT id, numero, fecha_inicio, fecha_cierre, estado, saldo_inicial
            FROM cortes WHERE numero = 1
        """)
        corte = c.fetchone()
    
    return {
        "id"           : corte[0],
        "numero"       : corte[1],
        "fecha_inicio" : str(corte[2]) if corte[2] else None,
        "fecha_cierre" : str(corte[3]) if corte[3] else None,
        "estado"       : corte[4],
        "saldo_inicial": float(corte[5])
    }


def cerrar_corte():
    with cursor_ctx() as c:
        # Buscar el corte actualmente abierto
        c.execute("""
            SELECT id, numero, saldo_inicial
            FROM cortes WHERE estado = 'abierto'
        """)
        corte_abierto = c.fetchone()

        # Buscar el corte futuro que pasara a abierto
        c.execute("""
            SELECT id, numero
            FROM cortes WHERE estado = 'futuro'
            ORDER BY numero ASC LIMIT 1
        """)
        corte_futuro = c.fetchone()

        # Calcular saldo inicial del proximo corte
        # son los abonos que entraron en el corte actual
        # pero pertenecen a ventas del corte futuro

        # 1. Cerrar el corte actual
        c.execute("""
            UPDATE cortes
            SET estado = 'cerrado', fecha_cierre = NOW()
            WHERE id = %s
        """, (corte_abierto[0],))

        #2 abrir el corte en estado abierto
        c.execute("""
                UPDATE cortes 
                set estado='abierto',fecha_inicio = NOW(),fecha_cierre=NULL
                WHERE id = %s
                """,(corte_futuro[0],))

        # 3. Crear el siguiente corte futuro automaticamente
        siguiente_numero = corte_futuro[1] + 1
        c.execute("""
            INSERT INTO cortes (numero, fecha_inicio, fecha_cierre, estado, saldo_inicial)
            VALUES (%s, NULL, NULL, %s, %s)
        """, (siguiente_numero, 'futuro', 0.00))

        current_app.mysql.connection.commit()

        # Traer el corte recien abierto para devolverlo
        c.execute("""
            SELECT id, numero, fecha_inicio, fecha_cierre, estado, saldo_inicial
            FROM cortes WHERE id = %s
        """, (corte_futuro[0],))
        corte = c.fetchone()
    
    return {
        "id"           : corte[0],
        "numero"       : corte[1],
        "fecha_inicio" : str(corte[2]) if corte[2] else None,
        "fecha_cierre" : str(corte[3]) if corte[3] else None,
        "estado"       : corte[4],
        "saldo_inicial": float(corte[5])
    }
    
    
    

def obtener_corte_abierto():
    with cursor_ctx() as c:
        c.execute("""
            SELECT id, numero, fecha_inicio, fecha_cierre, estado, saldo_inicial
            FROM cortes WHERE estado = 'abierto'
        """)
        corte = c.fetchone()
    if corte:
        return {
            "id"           : corte[0],
            "numero"       : corte[1],
            "fecha_inicio" : str(corte[2]) if corte[2] else None,
            "fecha_cierre" : str(corte[3]) if corte[3] else None,
            "estado"       : corte[4],
            "saldo_inicial": float(corte[5])
        }
    return None


def obtener_corte_futuro():
    with cursor_ctx() as c:
        c.execute("""
            SELECT id, numero, fecha_inicio, fecha_cierre, estado, saldo_inicial
            FROM cortes WHERE estado = 'futuro'
            ORDER BY numero ASC LIMIT 1
        """)
        corte = c.fetchone()
    if corte:
        return {
            "id"           : corte[0],
            "numero"       : corte[1],
            "fecha_inicio" : str(corte[2]) if corte[2] else None,
            "fecha_cierre" : str(corte[3]) if corte[3] else None,
            "estado"       : corte[4],
            "saldo_inicial": float(corte[5])
        }
    return None


def actualizar_corte(id, estado):
    with cursor_ctx() as c:
        c.execute("""
            UPDATE cortes SET estado = %s
            WHERE id = %s
        """, (estado, id))
        current_app.mysql.connection.commit()
    return obtener_corte(id)

def listar_historial_cortes(limite):
    with cursor_ctx() as c:
        c.execute("""
            SELECT id, numero, fecha_inicio, fecha_cierre, estado
            FROM cortes
            ORDER BY id DESC
            LIMIT %s
        """, (limite,))
        cortes = c.fetchall()
    return [
        {
            "id": c[0],
            "numero": c[1],
            "fecha_inicio": str(c[2]) if c[2] else None,
            "fecha_cierre": str(c[3]) if c[3] else None,
            "estado": c[4]
        } for c in cortes
    ]

def balance_corte_actual():
    with cursor_ctx() as c:

        # buscar el corte abierto
        c.execute("""
            SELECT id, numero, fecha_inicio, saldo_inicial
            FROM cortes WHERE estado = 'abierto'
        """)
        corte = c.fetchone()

        if not corte:
            return None

        corte_id = corte[0]

        # Ingreso por ventas del corte actual: SOLO productos. El domicilio
        # (valor_domicilio) NO es ingreso: es dinero de paso que luego sale
        # como compra categoria='domicilio'. total_ventas cambia de
        # significado y queda igual a ventas_productos (documentado).
        c.execute("""
            SELECT COALESCE(SUM(GREATEST(total - valor_domicilio, 0)), 0)
            FROM ventas
            WHERE corte_id = %s AND estado != 'anulada'
        """, (corte_id,))
        ventas_productos = float(c.fetchone()[0])
        total_ventas = ventas_productos

        # Compras del corte separadas por categoria.
        c.execute("""
            SELECT
                COALESCE(SUM(CASE WHEN categoria = 'insumo'    THEN total ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN categoria = 'domicilio' THEN total ELSE 0 END), 0)
            FROM compras
            WHERE corte_id = %s AND eliminada = 0
        """, (corte_id,))
        fila_compras = c.fetchone()
        compras_insumos = float(fila_compras[0])
        compras_domicilios = float(fila_compras[1])
        # total_compras se mantiene = suma de ambas (mismo numero de antes).
        total_compras = compras_insumos + compras_domicilios

        # Domicilios cobrados al cliente de ventas de ESTE corte
        # (abonos es_domicilio = 1). Se agrupa por el corte de la VENTA
        # (v.corte_id), no por abonos.corte_id: si el domicilio se cobro
        # antes de abrir el corte (venta en futuro), el trigger ya lo sumo
        # al saldo_inicial de este corte y debe aparecer aqui al abrirse.
        c.execute("""
            SELECT COALESCE(SUM(a.monto), 0)
            FROM abonos a
            JOIN ventas v ON v.id = a.venta_id
            WHERE v.corte_id = %s
              AND a.es_domicilio = 1
              AND v.estado IN ('pendiente', 'entregada')
        """, (corte_id,))
        domicilios_cobrados = float(c.fetchone()[0])
        domicilios_pagados = compras_domicilios
        diferencia_domicilios = domicilios_cobrados - domicilios_pagados

        # dinero en caja = ingresos - egresos de movimientos_caja
        c.execute("""
            SELECT
                COALESCE(SUM(CASE WHEN tipo = 'ingreso' THEN monto ELSE 0 END), 0) -
                COALESCE(SUM(CASE WHEN tipo = 'egreso'  THEN monto ELSE 0 END), 0)
            FROM movimientos_caja
            WHERE corte_id = %s 
        """, (corte_id,))
        dinero_caja = float(c.fetchone()[0])

        # abonos en efectivo del corte actual
        c.execute("""
            SELECT COALESCE(SUM(a.monto), 0)
                FROM abonos a
                JOIN ventas v ON v.id = a.venta_id
                WHERE a.corte_id = %s 
                AND a.medio_pago = 'efectivo' 
                AND v.estado IN ('pendiente', 'entregada') 
        """, (corte_id,))
        total_efectivo = float(c.fetchone()[0])

         # compras en efectivo del corte actual
        c.execute("""
            SELECT COALESCE(SUM(total), 0)
            FROM compras
            WHERE corte_id = %s AND medio_pago = 'efectivo' AND eliminada = 0
        """, (corte_id,))
        compras_efectivo = float(c.fetchone()[0])

        # compras en transferencia del corte actual
        c.execute("""
            SELECT COALESCE(SUM(total), 0)
            FROM compras
            WHERE corte_id = %s AND medio_pago = 'transferencia' AND eliminada = 0
        """, (corte_id,))
        compras_transferencia = float(c.fetchone()[0])

        # abonos en transferencia del corte actual
        c.execute("""
            SELECT COALESCE(SUM(a.monto), 0)
                FROM abonos a
                JOIN ventas v ON v.id = a.venta_id
                WHERE a.corte_id = %s 
                AND a.medio_pago = 'transferencia' 
                AND v.estado IN ('pendiente', 'entregada')
        """, (corte_id,))
        total_transferencia = float(c.fetchone()[0])

        # Dinero en caja REAL (solo ventas del corte actual, excluye pagos de ventas futuras)
        c.execute("""
        SELECT
            COALESCE(
                (SELECT saldo_inicial FROM cortes WHERE id = %s), 0
            )
            +
            COALESCE(
                SUM(
                    CASE
                        WHEN m.tipo = 'ingreso' THEN m.monto
                        WHEN m.tipo = 'egreso'  THEN -m.monto
                        ELSE 0
                    END
                ),
                0
            )
        FROM movimientos_caja m
        LEFT JOIN ventas v ON v.id = m.referencia_id AND m.concepto = 'abono'
        LEFT JOIN cortes c ON c.id = v.corte_id
        WHERE m.corte_id = %s
          AND (c.estado IS NULL OR c.estado != 'futuro')
    """, (corte_id, corte_id))
        dinero_caja_real = float(c.fetchone()[0])

            # Saldo pendiente de las ventas del corte actual (solo las no anuladas)
        c.execute("""
        SELECT COALESCE(SUM(saldo_pendiente), 0)
        FROM ventas
        WHERE corte_id = %s AND estado != 'anulada'
        """, (corte_id,))
        saldo_pendiente_ventas = float(c.fetchone()[0])

        # Saldo pendiente de cortes cerrados (deuda histórica)
        c.execute("""
        SELECT COALESCE(SUM(v.saldo_pendiente), 0)
        FROM ventas v
        JOIN cortes c ON c.id = v.corte_id
        WHERE c.estado = 'cerrado'
          AND v.estado != 'anulada'
          AND v.saldo_pendiente > 0
        """)
        saldo_pendiente_anteriores = float(c.fetchone()[0])

        # neto de prestamos en efectivo: sale (prestamo) - entra (pago_prestamo)
        c.execute("""
        SELECT
            COALESCE(SUM(CASE WHEN concepto = 'prestamo'      THEN monto ELSE 0 END), 0) -
            COALESCE(SUM(CASE WHEN concepto = 'pago_prestamo' THEN monto ELSE 0 END), 0)
        FROM movimientos_caja
        WHERE corte_id = %s AND medio_pago = 'efectivo'
          AND concepto IN ('prestamo', 'pago_prestamo')
        """, (corte_id,))
        neto_prestamos_efectivo = float(c.fetchone()[0])

    # neto de prestamos en transferencia
        c.execute("""
        SELECT
            COALESCE(SUM(CASE WHEN concepto = 'prestamo'      THEN monto ELSE 0 END), 0) -
            COALESCE(SUM(CASE WHEN concepto = 'pago_prestamo' THEN monto ELSE 0 END), 0)
        FROM movimientos_caja
        WHERE corte_id = %s AND medio_pago = 'transferencia'
          AND concepto IN ('prestamo', 'pago_prestamo')
        """, (corte_id,))
        neto_prestamos_transferencia = float(c.fetchone()[0])

        # saldo total de cuentas de transferencia (v_saldos_cuenta).
        # Incluye cuentas inactivas con saldo <> 0 (no se filtra por activo).
        c.execute("""
            SELECT COALESCE(SUM(saldo), 0)
            FROM v_saldos_cuenta
            WHERE tipo = 'transferencia' AND es_sistema = 0
        """)
        transferencia_cuentas = float(c.fetchone()[0])

        # abonos de ventas del corte abierto registrados en otro corte
        # (dinero adelantado por transferencia que ya entró a saldo_inicial)
        c.execute("""
            SELECT COALESCE(SUM(a.monto), 0)
            FROM abonos a
            JOIN ventas v ON v.id = a.venta_id
            JOIN medios_pago mp
              ON mp.id = COALESCE(a.medio_pago_id, IF(a.medio_pago = 'transferencia', 2, 1))
            WHERE v.corte_id = %s
              AND a.corte_id <> %s
              AND mp.tipo = 'transferencia'
              AND v.estado <> 'anulada'
        """, (corte_id, corte_id))
        transferencia_adelantada = float(c.fetchone()[0])

        # neto de movimientos de caja del corte abierto cuyo medio es efectivo,
        # con la MISMA exclusión de abonos de ventas de corte futuro que
        # dinero_caja_real
        c.execute("""
            SELECT COALESCE(SUM(CASE WHEN m.tipo = 'ingreso' THEN m.monto
                                     WHEN m.tipo = 'egreso'  THEN -m.monto
                                     ELSE 0 END), 0)
            FROM movimientos_caja m
            LEFT JOIN ventas v ON v.id = m.referencia_id AND m.concepto = 'abono'
            LEFT JOIN cortes cv ON cv.id = v.corte_id
            WHERE m.corte_id = %s
              AND (cv.estado IS NULL OR cv.estado != 'futuro')
              AND COALESCE(m.medio_pago_id, IF(m.medio_pago = 'transferencia', 2, 1)) IN
                  (SELECT id FROM medios_pago WHERE tipo = 'efectivo')
        """, (corte_id,))
        neto_efectivo = float(c.fetchone()[0])

        efectivo_caja = float(corte[3]) - transferencia_adelantada + neto_efectivo
        dinero_caja_total = efectivo_caja + transferencia_cuentas

        # Dinero del PROXIMO corte: abonos de ventas (no anuladas) de un corte
        # 'futuro', por tipo de medio. efectivo_caja ya lo excluye (va a
        # saldo_inicial del futuro, no a movimientos_caja), pero
        # transferencia_cuentas lo incluye porque es saldo real de la cuenta.
        # transferencia_futuro usa las mismas cuentas que transferencia_cuentas
        # (no de sistema); pagado_transferencia incluye todas.
        c.execute("""
            SELECT
                COALESCE(SUM(CASE WHEN mp.tipo = 'efectivo' THEN a.monto ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN mp.tipo = 'transferencia' AND mp.es_sistema = 0
                                  THEN a.monto ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN mp.tipo = 'transferencia' THEN a.monto ELSE 0 END), 0)
            FROM abonos a
            JOIN ventas v ON v.id = a.venta_id AND v.estado <> 'anulada'
            JOIN cortes cf ON cf.id = v.corte_id AND cf.estado = 'futuro'
            JOIN medios_pago mp
              ON mp.id = COALESCE(a.medio_pago_id, IF(a.medio_pago = 'transferencia', 2, 1))
        """)
        fila_futuro = c.fetchone()
        efectivo_futuro = float(fila_futuro[0])
        transferencia_futuro = float(fila_futuro[1])
        pagado_transferencia_futuro = float(fila_futuro[2])

        # Resumen del corte futuro (todas sus ventas, sin paginar).
        c.execute("""
            SELECT cf.id, cf.numero, cf.saldo_inicial,
                   COUNT(v.id), COALESCE(SUM(v.total), 0),
                   COALESCE(SUM(v.saldo_pendiente), 0)
            FROM cortes cf
            LEFT JOIN ventas v ON v.corte_id = cf.id AND v.estado <> 'anulada'
            WHERE cf.estado = 'futuro'
            GROUP BY cf.id, cf.numero, cf.saldo_inicial
            ORDER BY cf.numero ASC
            LIMIT 1
        """)
        fila_corte_futuro = c.fetchone()
        corte_futuro = None
        if fila_corte_futuro:
            corte_futuro = {
                "id"                  : fila_corte_futuro[0],
                "numero"              : fila_corte_futuro[1],
                "cantidad_ventas"     : int(fila_corte_futuro[3]),
                "total_ventas"        : float(fila_corte_futuro[4]),
                "total_pagado"        : float(fila_corte_futuro[2]),
                "pagado_efectivo"     : efectivo_futuro,
                "pagado_transferencia": pagado_transferencia_futuro,
                "saldo_pendiente"     : float(fila_corte_futuro[5]),
            }

        transferencia_corte = transferencia_cuentas - transferencia_futuro
        dinero_caja_corte = efectivo_caja + transferencia_corte


        return {
            "corte_id"          : corte[0], 
            "corte_numero"      : corte[1],
            "fecha_inicio"      : str(corte[2]) if corte[2] else None,
            "saldo_inicial"     : float(corte[3]),
            "total_ventas"      : total_ventas,
            "total_compras"     : total_compras,
            # Desglose nuevo (aditivo). total_ventas = ventas_productos.
            "ventas_productos"  : ventas_productos,
            "domicilios_cobrados"  : domicilios_cobrados,
            "domicilios_pagados"   : domicilios_pagados,
            "diferencia_domicilios": diferencia_domicilios,
            "compras_insumos"   : compras_insumos,
            "compras_domicilios": compras_domicilios,
            "saldo_pendiente_ventas" : saldo_pendiente_ventas,
            "saldo_pendiente_anteriores" : saldo_pendiente_anteriores,
            "dinero_caja"       : dinero_caja,
            "dinero_caja_real"  : dinero_caja_real, 
            "total_efectivo"    : total_efectivo - compras_efectivo - neto_prestamos_efectivo,
            "total_transferencia": total_transferencia - compras_transferencia - neto_prestamos_transferencia,
            # Margen real: productos - insumos. El domicilio queda fuera a
            # proposito; su neto se ve en diferencia_domicilios.
            "resultado"         : ventas_productos - compras_insumos,
            "transferencia_cuentas"    : transferencia_cuentas,
            "transferencia_adelantada" : transferencia_adelantada,
            "efectivo_caja"            : efectivo_caja,
            "dinero_caja_total"        : dinero_caja_total,
            # Separacion corte actual / proximo corte (aditivo).
            # efectivo_caja ya es solo del corte actual.
            "efectivo_futuro"          : efectivo_futuro,
            "efectivo_cajon_total"     : efectivo_caja + efectivo_futuro,
            "transferencia_futuro"     : transferencia_futuro,
            "transferencia_corte"      : transferencia_corte,
            "dinero_caja_corte"        : dinero_caja_corte,
            "dinero_futuro"            : efectivo_futuro + transferencia_futuro,
            "corte_futuro"             : corte_futuro
        }

def ingresos_ventas_corte_abierto():
    """Dinero cobrado en el corte abierto por abonos de ventas (solo productos).

    Fuente: tabla abonos (mismo origen que total_efectivo/total_transferencia),
    filtrada por abonos.corte_id = corte abierto. Se excluyen los abonos de
    domicilio (es_domicilio = 1: no son ingreso, son dinero de paso), las
    ventas anuladas y las ventas asignadas a un corte futuro (ese dinero va a
    cortes.saldo_inicial, no a caja del corte abierto). Sin corte abierto: 0.
    """
    with cursor_ctx() as c:
        c.execute("SELECT id FROM cortes WHERE estado = 'abierto' LIMIT 1")
        corte = c.fetchone()
        if not corte:
            return 0.0

        c.execute("""
            SELECT COALESCE(SUM(a.monto), 0)
            FROM abonos a
            JOIN ventas v ON v.id = a.venta_id
            JOIN cortes cv ON cv.id = v.corte_id
            WHERE a.corte_id = %s
              AND v.estado != 'anulada'
              AND a.es_domicilio = 0
              AND cv.estado != 'futuro'
        """, (corte[0],))
        total = float(c.fetchone()[0])
    return total