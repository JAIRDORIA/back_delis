"""
Controller: panel de cocina.
"""
from datetime import datetime
from flask import request, jsonify, g

from services.pedidos_cocina_service import (
    pedidos_del_dia, marcar_entregado_cocina, estado_para_cocina,
    entregadas_en_cocina_por_confirmar, actualizar_observacion_cocina,
)


def cntListarPedidosCocina():
    try:
        fecha = request.args.get("fecha", None, type=str)   # 'YYYY-MM-DD', opcional (por defecto hoy Colombia)
        if fecha:
            try:
                datetime.strptime(fecha, "%Y-%m-%d")
            except ValueError:
                return jsonify({"mensaje": "formato de fecha incorrecto, use YYYY-MM-DD"}), 400

        return jsonify(pedidos_del_dia(fecha)), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


def cntEntregarPedido(id):
    """
    Deja constancia de que cocina entrego el pedido. NO cambia ventas.estado
    y NO descuenta inventario: eso solo lo hace el admin desde el modulo de
    ventas (PUT /ventas/<id> con estado='entregada'), como ya funcionaba antes.
    """
    try:
        fila = estado_para_cocina(id)
        if not fila:
            return jsonify({"mensaje": f"el pedido con id {id} no existe"}), 404

        estado, marca_previa = fila
        if estado != "pendiente":
            return jsonify({"mensaje": "Solo se pueden entregar pedidos pendientes"}), 400
        if marca_previa is not None:
            return jsonify({"mensaje": "Este pedido ya fue marcado como entregado en cocina"}), 400

        usuario_id = g.usuario["id"]
        marcado = marcar_entregado_cocina(id, usuario_id)
        if not marcado:
            # otro dispositivo lo marco justo antes (condicion de carrera)
            return jsonify({"mensaje": "Este pedido ya fue entregado en cocina"}), 409

        return jsonify({
            "mensaje": "Pedido marcado como entregado en cocina",
            "datos": {"id": id},
        }), 200

    except Exception as e:
        return jsonify({"error": str(e)}), 500


def cntPedidosPorConfirmar():
    """
    Para el panel admin: ventas que cocina ya entrego pero que el admin aun no
    confirma (no ha dado clic en 'Entregar' desde el modulo de ventas).
    Alimenta el aviso 'la venta {id} fue entregada en cocina'.
    """
    try:
        return jsonify(entregadas_en_cocina_por_confirmar()), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


def cntActualizarObservacionPedido(id):
    """
    Edita la observacion de un pedido desde el panel de cocina.
    Body: {"observacion": "texto" | null}; vacio o solo espacios => NULL.
    Solo pedidos pendientes y no eliminados.
    """
    try:
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or "observacion" not in data:
            return jsonify({"mensaje": "el campo observacion es obligatorio (texto o null)"}), 400

        observacion = data.get("observacion")
        if observacion is not None and not isinstance(observacion, str):
            return jsonify({"mensaje": "observacion debe ser texto o null"}), 400
        if isinstance(observacion, str):
            observacion = observacion.strip() or None

        resultado = actualizar_observacion_cocina(id, observacion)
        if resultado == "no_existe":
            return jsonify({"mensaje": f"el pedido con id {id} no existe"}), 404
        if resultado == "no_pendiente":
            return jsonify({"mensaje": "Solo se pueden editar observaciones de pedidos pendientes"}), 400

        return jsonify({
            "mensaje": "Observación actualizada",
            "datos": {"id": id, "observacion": observacion},
        }), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500