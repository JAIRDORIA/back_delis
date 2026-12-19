from flask import jsonify, request, g
from datetime import datetime
from services.abono_services import (
    listado_abonos, registro, obtener_abono,
    actualizar_abono, eliminar_abono,generar_recibo,
    obtener_suma_abonos_por_tipo, obtener_es_domicilio_abono
)
from services.ventas_services import obtener_venta
from services.cortes_services import obtener_corte, obtener_corte_abierto
from services.usuarios_servicies import obtener_usuario
from services.medios_pago_services import resolver_medio_pago, MedioPagoInvalido

def cntListado():
    try:
        pagina = request.args.get("pagina", 1, type=int)
        limite = request.args.get("limite", 20, type=int)

        if pagina < 1:
            return jsonify({"mensaje": "la pagina debe ser mayor a 0"}), 400
        if limite < 1 or limite > 200:
            return jsonify({"mensaje": "el limite debe ser entre 1 y 101"}), 400

        datos = listado_abonos(pagina, limite)
        return jsonify(datos), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500

def cntregistrar():
    try:
        requeridos = ["venta_id", "corte_id",
                      "monto", "fecha", "medio_pago"]
        faltantes = [x for x in requeridos if x not in request.json]
        if faltantes:
            return jsonify({"mensaje": f"faltan los siguientes campos {faltantes}"}), 400

        vacios = [x for x in requeridos if request.json[x] == ""
                  or request.json[x] is None]
        if vacios:
            return jsonify({"mensaje": f"los siguientes campos estan vacios {vacios}"}), 400

        id_venta   = request.json["venta_id"]
        corte      = request.json["corte_id"]
        usuario    = g.usuario["id"]
        monto      = request.json["monto"]
        fecha      = request.json["fecha"]
        medio_pago    = request.json["medio_pago"]
        medio_pago_id = request.json.get("medio_pago_id")
        obs           = request.json.get("observacion", None)

        es_domicilio = request.json.get("es_domicilio", False)
        if not isinstance(es_domicilio, bool):
            return jsonify({"mensaje": "es_domicilio debe ser true o false"}), 400

        try:
            medio_pago, medio_pago_id = resolver_medio_pago(medio_pago, medio_pago_id)
        except MedioPagoInvalido as e:
            return jsonify({"mensaje": e.mensaje}), 400

        venta_db = obtener_venta(id_venta)
        if not venta_db:
            return jsonify({"mensaje": f"la venta con id {id_venta} no existe"}), 404

        

        if venta_db["estado"] == "anulada":
            return jsonify({"mensaje": "no puedes abonar a una venta anulada"}), 400

        corte_db = obtener_corte(corte)
        if not corte_db:
            return jsonify({"mensaje": f"el corte con id {corte} no existe"}), 404
        # El abono va al corte en que entra el dinero: siempre el abierto
        # (balance_corte_actual depende de esto para transferencia_adelantada).
        if corte_db["estado"] != "abierto":
            return jsonify({"mensaje": "solo puedes registrar abonos en el corte abierto"}), 400


        usuario_db = obtener_usuario(usuario)
        if not usuario_db:
            return jsonify({"mensaje": f"el usuario con id {usuario} no existe"}), 404

        if monto <= 0:
            return jsonify({"mensaje": "el monto debe ser mayor a 0"}), 400

        if monto > venta_db["saldo_pendiente"]:
            return jsonify({
                "mensaje": f"el abono de ${monto} supera el saldo pendiente de ${venta_db['saldo_pendiente']}"
            }), 400

        # Tope por tipo: productos vs domicilio.
        pagado_productos, pagado_domicilio = obtener_suma_abonos_por_tipo(id_venta)
        if es_domicilio:
            pendiente = venta_db["valor_domicilio"] - pagado_domicilio
            tipo = "domicilio"
        else:
            pendiente = (venta_db["total"] - venta_db["valor_domicilio"]) - pagado_productos
            tipo = "productos"
        if monto > pendiente:
            return jsonify({
                "mensaje": f"el abono de ${monto} supera lo pendiente de {tipo}: ${pendiente}"
            }), 400

        try:
            fecha = datetime.strptime(fecha, "%d/%m/%Y")
        except ValueError:
            return jsonify({"mensaje": "formato de fecha incorrecto, use DD/MM/YYYY"}), 400

        

        fecha = fecha.strftime("%Y-%m-%d")

        p = registro(id_venta, corte, usuario, monto, fecha, obs,
                     medio_pago, medio_pago_id, es_domicilio)
        return jsonify({"mensaje": "abono registrado", "datos": p}), 201

    except Exception as e:
        return jsonify({"error": str(e)}), 500


def cntGenerarRecibo(id):
    try:
        abono = obtener_abono(id)
        if not abono:
            return jsonify({"mensaje": f"el abono con id {id} no existe"}), 404

        resultado = generar_recibo(id)
        return jsonify(resultado), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    
    
def cntActualizar(id):
    try:
        requeridos = ["monto", "fecha", "medio_pago"]
        faltantes = [x for x in requeridos if x not in request.json]
        if faltantes:
            return jsonify({"mensaje": f"faltan los siguientes campos {faltantes}"}), 400

        vacios = [x for x in requeridos if request.json[x] == ""
                  or request.json[x] is None]
        if vacios:
            return jsonify({"mensaje": f"los siguientes campos estan vacios {vacios}"}), 400

        monto         = request.json["monto"]
        fecha         = request.json["fecha"]
        medio_pago    = request.json["medio_pago"]
        medio_pago_id = request.json.get("medio_pago_id")
        observacion   = request.json.get("observacion", None)

        abono = obtener_abono(id)
        if not abono:
            return jsonify({"mensaje": f"el abono con id {id} no existe"}), 404

        venta = obtener_venta(abono["venta_id"])
        if not venta:
            return jsonify({"mensaje": "la venta asociada no existe"}), 404

        if venta["estado"] != "pendiente":
            return jsonify({"mensaje": "no puedes editar un abono de una venta que no esta pendiente"}), 400

        if monto <= 0:
            return jsonify({"mensaje": "el monto debe ser mayor a 0"}), 400

        # es_domicilio no se puede cambiar; si llega distinto al guardado, 400.
        es_domicilio_actual = obtener_es_domicilio_abono(id)
        if "es_domicilio" in request.json:
            es_domicilio_nuevo = request.json["es_domicilio"]
            if not isinstance(es_domicilio_nuevo, bool):
                return jsonify({"mensaje": "es_domicilio debe ser true o false"}), 400
            if (1 if es_domicilio_nuevo else 0) != es_domicilio_actual:
                return jsonify({"mensaje": "no se puede cambiar es_domicilio de un abono"}), 400

        # Tope por tipo, excluyendo el monto anterior de este mismo abono.
        pagado_productos, pagado_domicilio = obtener_suma_abonos_por_tipo(venta["id"])
        if es_domicilio_actual == 1:
            pendiente = venta["valor_domicilio"] - (pagado_domicilio - abono["monto"])
            tipo = "domicilio"
        else:
            pendiente = (venta["total"] - venta["valor_domicilio"]) - (pagado_productos - abono["monto"])
            tipo = "productos"

        maximo = venta["saldo_pendiente"] + abono["monto"]
        if monto > maximo:
            return jsonify({"mensaje": f"el monto no puede superar {maximo}"}), 400
        if monto > pendiente:
            return jsonify({
                "mensaje": f"el monto no puede superar lo pendiente de {tipo}: ${pendiente}"
            }), 400

        try:
            fecha_dt = datetime.strptime(fecha, "%d/%m/%Y")
        except ValueError:
            return jsonify({"mensaje": "formato de fecha incorrecto, use DD/MM/YYYY"}), 400

        

        fecha = fecha_dt.strftime("%Y-%m-%d")

        resultado = actualizar_abono(id, monto, fecha, observacion, medio_pago, medio_pago_id)
        return jsonify({"mensaje": "abono actualizado", "datos": resultado}), 200

    except MedioPagoInvalido as e:
        return jsonify({"mensaje": e.mensaje}), 400
    except Exception as e:
        return jsonify({"error": str(e)}), 500


def cntEliminar(id):
    try:
        abono = obtener_abono(id)
        if not abono:
            return jsonify({"mensaje": f"el abono con id {id} no existe"}), 404

        venta = obtener_venta(abono["venta_id"])
        if not venta:
            return jsonify({"mensaje": "la venta asociada no existe"}), 404

        if venta["estado"] != "pendiente":
            return jsonify({"mensaje": "no puedes eliminar un abono de una venta que no esta pendiente"}), 400

        corte_abierto = obtener_corte_abierto()
        if abono["corte_id"] != corte_abierto["id"]:
            return jsonify({"mensaje": "solo puedes eliminar abonos del corte actual"}), 400

        resultado = eliminar_abono(id)
        return jsonify(resultado), 200

    except Exception as e:
        return jsonify({"error": str(e)}), 500