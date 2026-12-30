from flask import jsonify , request, g
from  services.ventas_services import listado_ventas,registro, obtener_venta,actualizar_venta, anular_venta,generar_comprobante
from services.clientes_services import obtener_cliente
from services.cortes_services import obtener_corte ,obtener_corte_abierto, obtener_corte_futuro
from services.usuarios_servicies import obtener_usuario
from datetime import datetime
from services.ventas_services import obtener_venta_detalle,actualizar_detalle_venta,ventas_por_dia_semana
from services.ventas_services import VentaNoEntregable
from services.ventas_services import serie_diaria_ventas, MAX_DIAS_SERIE, ventas_con_domicilio
from services.medios_pago_services import resolver_medio_pago, MedioPagoInvalido
from zoneinfo import ZoneInfo


# Valores aceptados por los filtros de GET /ventas/ (lista blanca).
ESTADOS_VALIDOS = ["pendiente", "entregada", "anulada"]
TIPOS_PAGO_VALIDOS = ["efectivo", "transferencia", "otro", "deben", "error"]

# Tope razonable para valor_domicilio (evita montos accidentales en el POST).
VALOR_DOMICILIO_MAXIMO = 1000000


def _parsear_csv(valor, valores_validos, nombre):
    """
    Convierte 'a,b,c' en ['a', 'b', 'c'] validando contra lista blanca.
    Devuelve (lista, None) si esta bien, o (None, mensaje) si hay invalidos.
    Ausente o vacio => (None, None), es decir sin filtro.
    """
    if valor is None:
        return None, None
    items = [x.strip().lower() for x in valor.split(",")]
    items = [x for x in items if x != ""]
    if not items:
        return None, None
    invalidos = [x for x in items if x not in valores_validos]
    if invalidos:
        return None, (f"{nombre} invalido(s): {invalidos}. "
                      f"Valores permitidos: {valores_validos}")
    unicos = []
    for x in items:
        if x not in unicos:
            unicos.append(x)
    return unicos, None


def _normalizar_abono_inicial(abono, medio_pago_por_defecto=None):
    """Valida un abono inicial con resolver_medio_pago y devuelve el dict
    normalizado con medio_pago y medio_pago_id listos para el INSERT."""
    medio_pago = abono.get("medio_pago", medio_pago_por_defecto)
    if medio_pago is None:
        return None, "cada abono debe tener medio_pago"

    es_domicilio = abono.get("es_domicilio", False)
    if not isinstance(es_domicilio, bool):
        return None, "es_domicilio debe ser true o false"

    try:
        medio_pago, medio_pago_id = resolver_medio_pago(
            medio_pago, abono.get("medio_pago_id")
        )
    except MedioPagoInvalido as e:
        return None, e.mensaje

    return {
        "monto"        : abono["monto"],
        "observacion"  : abono.get("observacion", None),
        "medio_pago"   : medio_pago,
        "medio_pago_id": medio_pago_id,
        "es_domicilio" : es_domicilio,
    }, None


def cntListado():
    try:
        pagina   = request.args.get("pagina",   1,    type=int)
        limite   = request.args.get("limite",   20,   type=int)
        corte_id = request.args.get("corte_id", None, type=int)
        q        = request.args.get("q",        None, type=str) 
        cliente_id = request.args.get("cliente_id", None, type=int)

        if pagina < 1:
            return jsonify({"mensaje": "la pagina debe ser mayor a 0"}), 400
        if limite < 1 or limite > 200:
            return jsonify({"mensaje": "el limite debe ser entre 1 y 100"}), 400

        # Filtros nuevos (opcionales). Se validan contra lista blanca.
        estados, error = _parsear_csv(request.args.get("estados"), ESTADOS_VALIDOS, "estados")
        if error:
            return jsonify({"mensaje": error}), 400
        tipos_pago, error = _parsear_csv(request.args.get("tipos_pago"), TIPOS_PAGO_VALIDOS, "tipos_pago")
        if error:
            return jsonify({"mensaje": error}), 400

        datos = listado_ventas(pagina, limite, corte_id,q,cliente_id, estados, tipos_pago)
        return jsonify(datos), 200
    except Exception as e:
        return jsonify({"errores": str(e)}), 500


def cntVentasConDomicilio():
    """Ventas con domicilio para el selector del modal de compras."""
    try:
        pagina = request.args.get("pagina", 1, type=int)
        limite = request.args.get("limite", 20, type=int)

        if pagina < 1:
            return jsonify({"mensaje": "la pagina debe ser mayor a 0"}), 400
        if limite < 1 or limite > 100:
            return jsonify({"mensaje": "el limite debe ser entre 1 y 100"}), 400

        q = (request.args.get("q", "", type=str) or "").strip() or None
        if q and len(q) > 100:
            return jsonify({"mensaje": "q no puede exceder 100 caracteres"}), 400

        crudo = (request.args.get("solo_pendientes", "", type=str) or "").strip().lower()
        if crudo not in ("", "0", "1", "true", "false"):
            return jsonify({"mensaje": "solo_pendientes debe ser true o false"}), 400

        datos = ventas_con_domicilio(pagina, limite, q, crudo in ("1", "true"))
        return jsonify(datos), 200
    except Exception as e:
        return jsonify({"errores": str(e)}), 500


def cntVentasPorDiaSemana():
    try:
        semanas = request.args.get("semanas", 3, type=int)
        if semanas is None or semanas < 1 or semanas > 8:
            return jsonify({"mensaje": "semanas debe ser un entero entre 1 y 8"}), 400
        return jsonify(ventas_por_dia_semana(semanas)), 200
    except Exception as e:
        return jsonify({"errores": str(e)}), 500


def cntSerieDiariaVentas():
    """Serie diaria del dinero cobrado (corte abierto o ultimos N dias)."""
    try:
        modo = request.args.get("modo", "corte", type=str)
        if modo not in ("corte", "dias"):
            return jsonify({"mensaje": "modo invalido. Valores permitidos: corte, dias"}), 400

        dias = request.args.get("dias", 30, type=int)
        if modo == "dias" and (dias is None or dias < 1 or dias > MAX_DIAS_SERIE):
            return jsonify({
                "mensaje": f"dias debe ser un entero entre 1 y {MAX_DIAS_SERIE}"
            }), 400

        datos = serie_diaria_ventas(modo, dias or 30)
        if datos is None:
            return jsonify({"mensaje": "no existe corte abierto"}), 404
        return jsonify(datos), 200
    except Exception as e:
        return jsonify({"errores": str(e)}), 500


def cntActualizarDetalle(id):
    try:
        data = request.get_json()
        detalle = data.get('detalle', [])
 
        if not detalle or not isinstance(detalle, list):
            return jsonify({"mensaje": "El campo 'detalle' es requerido y debe ser un array"}), 400
 
        for item in detalle:
            if not all(k in item for k in ('nombre_producto', 'cantidad', 'precio_unitario')):
                return jsonify({"mensaje": "Cada producto debe tener producto_id, nombre_producto, cantidad y precio_unitario"}), 400
            if item.get('tipo', 'producto') == 'producto' and 'producto_id' not in item:
                return jsonify({"mensaje": "Los productos deben tener producto_id"}), 400
 
            if item.get('tipo') == 'combo' and 'combo_id' not in item:
                return jsonify({"mensaje": "Los combos deben tener combo_id"}), 400
 
            if item['cantidad'] <= 0 or item['precio_unitario'] <= 0:
                return jsonify({"mensaje": "La cantidad y el precio deben ser mayores a 0"}), 400
 
            # NUEVO: validar composicion personalizada, si viene
            if item.get('tipo') == 'combo' and 'productos' in item and item['productos'] is not None:
                productos = item['productos']
                if not isinstance(productos, list) or len(productos) == 0:
                    return jsonify({"mensaje": "La composicion personalizada del combo debe ser una lista con al menos un producto"}), 400
                for p in productos:
                    if 'producto_id' not in p or 'cantidad_unidades' not in p:
                        return jsonify({"mensaje": "Cada producto del combo personalizado debe tener producto_id y cantidad_unidades"}), 400
                    if p['cantidad_unidades'] <= 0:
                        return jsonify({"mensaje": "cantidad_unidades debe ser mayor a 0 en cada producto del combo"}), 400
 
        # valor_domicilio: opcional. Si no viene, el service conserva el actual
        # de la BD (nunca el del payload). Si viene, se valida igual que en POST.
        valor_domicilio = data.get("valor_domicilio")
        if valor_domicilio is not None:
            if isinstance(valor_domicilio, bool) or not isinstance(valor_domicilio, (int, float)):
                return jsonify({"mensaje": "valor_domicilio debe ser un número"}), 400
            if valor_domicilio < 0:
                return jsonify({"mensaje": "valor_domicilio no puede ser negativo"}), 400
            if valor_domicilio > VALOR_DOMICILIO_MAXIMO:
                return jsonify({"mensaje": f"valor_domicilio supera el tope permitido de {VALOR_DOMICILIO_MAXIMO}"}), 400
            if abs(valor_domicilio * 100 - round(valor_domicilio * 100)) > 0.000001:
                return jsonify({"mensaje": "valor_domicilio debe tener máximo 2 decimales"}), 400
            valor_domicilio = round(valor_domicilio, 2)

        # direccion_entrega: opcional y SOLO de este pedido (no toca la del
        # cliente). Ausente = conserva la actual; "" o null = la limpia (cocina
        # vuelve a usar la direccion del cliente).
        actualizar_direccion = "direccion_entrega" in data
        direccion_entrega = data.get("direccion_entrega")
        if actualizar_direccion:
            if direccion_entrega is not None and not isinstance(direccion_entrega, str):
                return jsonify({"mensaje": "direccion_entrega debe ser texto"}), 400
            if isinstance(direccion_entrega, str):
                direccion_entrega = direccion_entrega.strip()
                if len(direccion_entrega) > 255:
                    return jsonify({"mensaje": "direccion_entrega no puede superar los 255 caracteres"}), 400
                if direccion_entrega == "":
                    direccion_entrega = None

        # corte_id: opcional. Ausente = conserva el corte actual de la venta.
        # Si viene y difiere del actual, el service solo permite moverla del
        # corte abierto al proximo corte (futuro).
        corte_id = None
        if "corte_id" in data:
            corte_id = data.get("corte_id")
            if isinstance(corte_id, bool) or not isinstance(corte_id, int) or corte_id <= 0:
                return jsonify({"mensaje": "corte_id debe ser un entero mayor a 0"}), 400
            corte_db = obtener_corte(corte_id)
            if not corte_db:
                return jsonify({"mensaje": f"el corte con id {corte_id} no existe"}), 404

        resultado = actualizar_detalle_venta(
            id, detalle, valor_domicilio, direccion_entrega, actualizar_direccion,
            corte_id=corte_id, usuario_id=g.usuario["id"]
        )
        if resultado is None:
            return jsonify({"mensaje": f"La venta con id {id} no existe o no está pendiente"}), 404
 
        return jsonify(resultado), 200

    except ValueError as e:
        return jsonify({"mensaje": str(e)}), 400
    except Exception as e:
        return jsonify({"error": str(e)}), 500
 

def cntDetalle(id):
    try:
        datos = obtener_venta_detalle(id)
        if not datos:
            return jsonify({"mensaje": f"la venta con id {id} no existe"}), 404
        return jsonify(datos), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    


def cntGenerarComprobante(id):
    try:
        venta = obtener_venta(id)
        if not venta:
            return jsonify({"mensaje": f"la venta con id {id} no existe"}), 404

        resultado = generar_comprobante(id)
        return jsonify(resultado), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500

def cntregistrar():
    try:
        
        requeridos = ["cliente_id", "corte_id",
                      "fecha_entrega", "total", "detalle"]
        faltantes = [x for x in requeridos if x not in request.json]
        if faltantes:
            return jsonify({"mensaje": f"faltan los siguientes campos {faltantes}"}), 400

        
        vacios = [x for x in requeridos if request.json[x] == ""
                  or request.json[x] is None]
        if vacios:
            return jsonify({"mensaje": f"los siguientes campos estan vacios {vacios}"}), 400

        id_cliente    = request.json["cliente_id"]
        corte         = request.json["corte_id"]
        usuario       = g.usuario["id"]
        fecha_entrega = request.json["fecha_entrega"]
        total         = request.json["total"]
        detalle       = request.json["detalle"]
        abono_inicial = request.json.get("abono_inicial", None)
        observacion   = request.json.get("observacion", None)

        # valor_domicilio: opcional, >= 0, max 2 decimales y tope razonable.
        valor_domicilio = request.json.get("valor_domicilio", 0)
        if isinstance(valor_domicilio, bool) or not isinstance(valor_domicilio, (int, float)):
            return jsonify({"mensaje": "valor_domicilio debe ser un número"}), 400
        if valor_domicilio < 0:
            return jsonify({"mensaje": "valor_domicilio no puede ser negativo"}), 400
        if valor_domicilio > VALOR_DOMICILIO_MAXIMO:
            return jsonify({"mensaje": f"valor_domicilio supera el tope permitido de {VALOR_DOMICILIO_MAXIMO}"}), 400
        if abs(valor_domicilio * 100 - round(valor_domicilio * 100)) > 0.000001:
            return jsonify({"mensaje": "valor_domicilio debe tener máximo 2 decimales"}), 400
        valor_domicilio = round(valor_domicilio, 2)

        # direccion_entrega: opcional y SOLO para este pedido.
        # No modifica la direccion del cliente. Vacia o ausente => NULL.
        direccion_entrega = request.json.get("direccion_entrega", None)
        if direccion_entrega is not None and not isinstance(direccion_entrega, str):
            return jsonify({"mensaje": "direccion_entrega debe ser texto"}), 400
        if isinstance(direccion_entrega, str):
            direccion_entrega = direccion_entrega.strip()
            if len(direccion_entrega) > 255:
                return jsonify({"mensaje": "direccion_entrega no puede superar los 255 caracteres"}), 400
            if direccion_entrega == "":
                direccion_entrega = None

        # recoge_en_local: el cliente pasa a buscar el pedido al local.
        # Booleano estricto (default False). Si es True: sin direccion y
        # valor_domicilio obligatoriamente 0.
        recoge_en_local = request.json.get("recoge_en_local", False)
        if not isinstance(recoge_en_local, bool):
            return jsonify({"mensaje": "recoge_en_local debe ser booleano"}), 400
        if recoge_en_local:
            if valor_domicilio > 0:
                return jsonify({"mensaje": "recoge_en_local no permite valor_domicilio mayor a 0"}), 400
            direccion_entrega = None

        
        
        formatos = [
            "%Y-%m-%dT%H:%M:%S.%fZ",  
            "%Y-%m-%dT%H:%M:%SZ",     
            "%Y-%m-%dT%H:%M:%S",      
            "%Y-%m-%d %H:%M:%S",      
            "%Y-%m-%d %H:%M",         
            "%Y-%m-%d",               
            ]
        
        fecha_convertida = None
        for formato in formatos:
            try:
                fecha_convertida = datetime.strptime(fecha_entrega, formato)
                break
            except ValueError:
                continue

        if not fecha_convertida:
            return jsonify({
        "mensaje": "formato de fecha incorrecto"
                }), 400

       
        if not detalle or len(detalle) == 0:
            return jsonify({"mensaje": "la venta debe tener al menos un producto"}), 400

        
        for item in detalle:
            if "producto_id" not in item:
                return jsonify({"mensaje": "cada producto debe tener producto_id"}), 400
            if "nombre_producto" not in item:
                return jsonify({"mensaje": "cada producto debe tener nombre_producto"}), 400
            if "cantidad" not in item:
                return jsonify({"mensaje": "cada producto debe tener cantidad"}), 400
            if "precio_unitario" not in item:
                return jsonify({"mensaje": "cada producto debe tener precio_unitario"}), 400
            if item["cantidad"] <= 0:
                return jsonify({"mensaje": "la cantidad debe ser mayor a 0"}), 400
            if item["precio_unitario"] <= 0:
                return jsonify({"mensaje": "el precio unitario debe ser mayor a 0"}), 400

        
        total_calculado = sum(
            item["cantidad"] * item["precio_unitario"] for item in detalle
        )
        total_esperado = round(total_calculado + valor_domicilio, 2)
        if total != total_esperado:
            return jsonify({
                "mensaje": (
                    f"el total {total} no coincide con el detalle "
                    f"{total_calculado} + domicilio {valor_domicilio} = {total_esperado}"
                )
            }), 400

        
        abonos_iniciales = []
        if "abonos_iniciales" in request.json:
            abonos_crudos = request.json["abonos_iniciales"]
            if not isinstance(abonos_crudos, list):
                return jsonify({"mensaje": "abonos_iniciales debe ser un array"}), 400
            for abono in abonos_crudos:
                if "monto" not in abono or abono["monto"] <= 0:
                    return jsonify({"mensaje": "cada abono debe tener monto mayor a 0"}), 400
                normalizado, error = _normalizar_abono_inicial(abono)
                if error:
                    return jsonify({"mensaje": error}), 400
                abonos_iniciales.append(normalizado)
        elif "abono_inicial" in request.json and request.json["abono_inicial"]:
            abono_antiguo = request.json["abono_inicial"]
            if abono_antiguo.get("monto", 0) > 0:
                normalizado, error = _normalizar_abono_inicial(abono_antiguo, "efectivo")
                if error:
                    return jsonify({"mensaje": error}), 400
                abonos_iniciales.append(normalizado)

        suma_abonos_productos = sum(a["monto"] for a in abonos_iniciales if not a["es_domicilio"])
        suma_abonos_domicilio = sum(a["monto"] for a in abonos_iniciales if a["es_domicilio"])

        if suma_abonos_domicilio > 0 and valor_domicilio == 0:
            return jsonify({"mensaje": "no se aceptan abonos de domicilio cuando valor_domicilio es 0"}), 400
        if suma_abonos_productos > total - valor_domicilio:
            return jsonify({"mensaje": "la suma de abonos de productos supera el total sin domicilio"}), 400
        if suma_abonos_domicilio > valor_domicilio:
            return jsonify({"mensaje": "la suma de abonos de domicilio supera valor_domicilio"}), 400

       
        cliente_db = obtener_cliente(id_cliente)
        if not cliente_db:
            return jsonify({"mensaje": f"el cliente con id {id_cliente} no existe"}), 404

        
        corte_db = obtener_corte(corte)
        if not corte_db:
            return jsonify({"mensaje": f"el corte con id {corte} no existe"}), 404
        if corte_db["estado"] == "cerrado":
            return jsonify({"mensaje": "no puedes registrar ventas en un corte cerrado"}), 400

       
        usuario_db = obtener_usuario(usuario)
        if not usuario_db:
            return jsonify({"mensaje": f"el usuario con id {usuario} no existe"}), 404

        
        if total <= 0:
            return jsonify({"mensaje": "el total debe ser mayor a 0"}), 400

        
        

        fecha_convertida = fecha_convertida.replace(tzinfo=ZoneInfo("America/Bogota"))
        fecha_utc = fecha_convertida.astimezone(ZoneInfo("UTC"))
        fecha_entrega = fecha_utc.strftime("%Y-%m-%d %H:%M:%S")

        p = registro(id_cliente, corte, usuario, fecha_entrega,
                     total, detalle, abonos_iniciales, observacion,
                     direccion_entrega, valor_domicilio, recoge_en_local)
        return jsonify({"mensaje": "venta registrada", "datos": p}), 201

    except Exception as e:
        return jsonify({"error": str(e)}), 500

def cntActualizar(id):
    try:
        
        venta = obtener_venta(id)
        if not venta:
            return jsonify({"mensaje": f"la venta con id {id} no existe"}), 404

        
        

        
        fecha_entrega = request.json.get("fecha_entrega", venta["fecha_entrega"])
        estado        = request.json.get("estado",        venta["estado"])

        # El campo "total" del payload se ignora: el total solo lo calcula
        # el backend (POST /ventas o PUT /ventas/<id>/detalle).
        
        estados_validos = ["pendiente", "entregada", "anulada"]
        if estado not in estados_validos:
            return jsonify({"mensaje": f"estado invalido, debe ser: {estados_validos}"}), 400

        
        formatos = [
            "%Y-%m-%dT%H:%M:%S.%fZ",
            "%Y-%m-%dT%H:%M:%SZ",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d",
            ]

        fecha_convertida = None
        for formato in formatos:
            try:
               fecha_convertida = datetime.strptime(fecha_entrega, formato)
               break
            except ValueError:
                continue

        if fecha_convertida:
            fecha_entrega = fecha_convertida.strftime("%Y-%m-%d %H:%M:%S")
            
        
                # Validar que el estado solo pueda cambiarse de pendiente a entregada
        if estado == 'entregada' and venta['estado'] != 'pendiente':
            return jsonify({"mensaje": "Solo se pueden entregar ventas pendientes"}), 400
        if estado == 'pendiente' and venta['estado'] != 'pendiente':
            return jsonify({"mensaje": "No se puede volver a estado pendiente"}), 400
       
        resultado = actualizar_venta(id, fecha_entrega, estado)
        return jsonify({"mensaje": "venta actualizada", "datos": resultado}), 200

    except VentaNoEntregable as e:
        return jsonify({"mensaje": str(e)}), 400
    except Exception as e:
        return jsonify({"error": str(e)}), 500


def cntAnular(id):
    try:
        
        venta = obtener_venta(id)
        if not venta:
            return jsonify({"mensaje": f"la venta con id {id} no existe"}), 404

        
        if venta["estado"] == "anulada":
            return jsonify({"mensaje": "la venta ya esta anulada"}), 400
        
        

        

        
        corte_abierto = obtener_corte_abierto()
        corte_futuro  = obtener_corte_futuro()
        cortes_validos = [corte_abierto["id"], corte_futuro["id"]]

        if venta["corte_id"] not in cortes_validos:
            return jsonify({
                "mensaje": "solo puedes anular ventas del corte actual o del corte futuro"
            }), 400

        resultado = anular_venta(id)
        return jsonify({"mensaje": "venta anulada correctamente", "datos": resultado}), 200

    except Exception as e:
        return jsonify({"error": str(e)}), 500