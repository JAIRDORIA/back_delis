-- =====================================================================
-- FIX MANUAL: mover ventas del corte ABIERTO al corte FUTURO (con abonos)
-- =====================================================================
-- NO lo ejecuta el codigo. Correr a mano, primero en la BD de prueba.
-- No cambia el esquema: solo datos (+ tablas auxiliares de respaldo).
--
-- Deja los datos como si la venta se hubiera creado desde el inicio en el
-- corte futuro, replicando lo que hacen los triggers de `abonos`
-- (trg_abono_insert/update/delete):
--   * venta de corte abierto/cerrado -> cada abono genera filas en
--     movimientos_caja (concepto 'abono' y 'ajuste' al editar/borrar).
--   * venta de corte FUTURO -> el abono NO va a movimientos_caja: suma a
--     cortes.saldo_inicial del corte futuro.
--
-- Por cada venta a mover:
--   1. Borra (con respaldo) sus filas de movimientos_caja generadas por
--      abonos en el corte abierto ('abono', 'venta' y los 'ajuste' de
--      "Correccion abono ID" / "Eliminacion abono ID ... de venta ID X").
--   2. Suma ventas.total_abonado a cortes.saldo_inicial del corte futuro.
--   3. Cambia ventas.corte_id al corte futuro.
--   4. Registra el cambio en auditoria.
--
-- NO se toca abonos.corte_id: queda el corte en que entro el dinero (el
-- abierto), igual que cuando el front registra un abono a una venta futura
-- (POST /abonos manda el corte abierto). balance_corte_actual depende de eso
-- para restar la `transferencia_adelantada` cuando el corte futuro se abra.
-- Las compras de domicilio ligadas a la venta tampoco se mueven (el pago al
-- domiciliario ya salio en el corte abierto). Inventario no depende del corte.
-- =====================================================================


-- ---------------------------------------------------------------------
-- PASO 0. Identificar las ventas (solo lectura)
-- ---------------------------------------------------------------------
SELECT c.id AS corte_id, c.numero, c.estado, c.saldo_inicial
FROM cortes c WHERE c.estado IN ('abierto', 'futuro') ORDER BY c.numero;

SELECT v.id, v.nombre_cliente, v.fecha_venta, v.fecha_entrega, v.estado,
       v.total, v.valor_domicilio, v.total_abonado, v.saldo_pendiente
FROM ventas v
JOIN cortes c ON c.id = v.corte_id AND c.estado = 'abierto'
WHERE v.estado <> 'anulada'
ORDER BY v.fecha_entrega DESC;


-- ---------------------------------------------------------------------
-- PASO 1. Parametros
-- ---------------------------------------------------------------------
-- id del usuario admin que hace el ajuste (para auditoria).
SET @usuario_id := NULL;

SELECT id INTO @corte_abierto FROM cortes WHERE estado = 'abierto' LIMIT 1;
SELECT id INTO @corte_futuro  FROM cortes WHERE estado = 'futuro'
ORDER BY numero ASC LIMIT 1;

CREATE TABLE fix_mover_ventas (venta_id INT UNSIGNED NOT NULL PRIMARY KEY);
-- Reemplazar por los ids reales de las ventas a mover:
INSERT INTO fix_mover_ventas (venta_id) VALUES (0) /* , (0), (0) */;


-- ---------------------------------------------------------------------
-- PASO 2. Respaldo (tambien es la lista exacta de lo que se va a tocar)
-- Falla si ya existen: renombrar o borrar respaldos de una corrida anterior.
-- ---------------------------------------------------------------------
CREATE TABLE bk_mover_corte_ventas AS
SELECT v.id AS venta_id, v.corte_id AS corte_id_anterior,
       @corte_futuro AS corte_destino, v.total_abonado, NOW() AS movida_at
FROM ventas v
JOIN fix_mover_ventas f ON f.venta_id = v.id;

CREATE TABLE bk_mover_corte_mov AS
SELECT m.*
FROM movimientos_caja m
JOIN fix_mover_ventas f ON f.venta_id = m.referencia_id
WHERE m.concepto IN ('abono', 'venta')
   OR (m.concepto = 'ajuste'
       AND (m.descripcion LIKE 'Correccion abono ID:%'
            OR m.descripcion LIKE CONCAT('Eliminacion abono ID: % de venta ID: ', f.venta_id)));


-- ---------------------------------------------------------------------
-- PASO 3. Validaciones (solo lectura). TODO debe salir OK antes de seguir.
-- ---------------------------------------------------------------------
SELECT @usuario_id AS usuario_id,
       (SELECT rol FROM usuarios WHERE id = @usuario_id AND activo = 1) AS rol_usuario,  -- debe ser 'admin'
       @corte_abierto AS corte_abierto,                                                    -- no NULL
       @corte_futuro  AS corte_futuro;                                                     -- no NULL

SELECT f.venta_id,
       CASE
         WHEN v.id IS NULL                              THEN 'ERROR: no existe'
         WHEN v.corte_id <> @corte_abierto              THEN 'ERROR: no es del corte abierto'
         WHEN v.estado = 'anulada'                      THEN 'ERROR: anulada'
         WHEN COALESCE(ab.suma, 0) <> v.total_abonado   THEN 'ERROR: SUM(abonos) <> total_abonado'
         WHEN COALESCE(mv.neto, 0) <> v.total_abonado   THEN 'ERROR: neto movimientos_caja <> total_abonado'
         WHEN COALESCE(mv.fuera, 0) > 0                 THEN 'ERROR: hay movimientos en otro corte'
         ELSE 'OK'
       END AS validacion,
       v.estado, v.total, v.total_abonado, ab.suma AS suma_abonos,
       mv.neto AS neto_movimientos, mv.filas AS filas_a_borrar
FROM fix_mover_ventas f
LEFT JOIN ventas v ON v.id = f.venta_id
LEFT JOIN (SELECT venta_id, SUM(monto) AS suma FROM abonos GROUP BY venta_id) ab
       ON ab.venta_id = f.venta_id
LEFT JOIN (SELECT referencia_id,
                  SUM(CASE WHEN tipo = 'ingreso' THEN monto ELSE -monto END) AS neto,
                  SUM(corte_id <> @corte_abierto) AS fuera,
                  COUNT(*) AS filas
           FROM bk_mover_corte_mov GROUP BY referencia_id) mv
       ON mv.referencia_id = f.venta_id;

-- Detalle de lo que se va a borrar de movimientos_caja:
SELECT * FROM bk_mover_corte_mov ORDER BY referencia_id, id;


-- ---------------------------------------------------------------------
-- PASO 4. Aplicar (una sola transaccion)
-- ---------------------------------------------------------------------
START TRANSACTION;

SELECT id, estado, saldo_inicial INTO @f_id, @f_estado, @f_saldo_antes
FROM cortes WHERE id = @corte_futuro FOR UPDATE;

DELETE m FROM movimientos_caja m
JOIN bk_mover_corte_mov b ON b.id = m.id;

UPDATE cortes
SET saldo_inicial = saldo_inicial
    + (SELECT COALESCE(SUM(total_abonado), 0) FROM bk_mover_corte_ventas)
WHERE id = @corte_futuro AND estado = 'futuro';

UPDATE ventas v
JOIN bk_mover_corte_ventas b ON b.venta_id = v.id
SET v.corte_id = b.corte_destino
WHERE v.corte_id = b.corte_id_anterior;

INSERT INTO auditoria (usuario_id, accion, tabla_afectada, registro_id,
                       descripcion, datos_anteriores, datos_nuevos)
SELECT @usuario_id, 'UPDATE', 'ventas', b.venta_id,
       CONCAT('Venta #', b.venta_id, ' movida del corte ', b.corte_id_anterior,
              ' al corte futuro ', b.corte_destino, ' con sus abonos (ajuste manual en BD)'),
       JSON_OBJECT('corte_id', b.corte_id_anterior,
                   'movimientos_caja_borrados',
                   (SELECT JSON_ARRAYAGG(m.id) FROM bk_mover_corte_mov m
                    WHERE m.referencia_id = b.venta_id)),
       JSON_OBJECT('corte_id', b.corte_destino,
                   'suma_a_saldo_inicial', b.total_abonado)
FROM bk_mover_corte_ventas b;

-- Comprobacion dentro de la transaccion:
SELECT @f_saldo_antes AS saldo_inicial_antes,
       (SELECT saldo_inicial FROM cortes WHERE id = @corte_futuro) AS saldo_inicial_despues,
       (SELECT SUM(total_abonado) FROM bk_mover_corte_ventas) AS sumado;          -- despues = antes + sumado

SELECT v.id, v.corte_id, v.total_abonado FROM ventas v
JOIN bk_mover_corte_ventas b ON b.venta_id = v.id;                                -- corte_id = corte futuro

SELECT COUNT(*) AS movimientos_restantes FROM movimientos_caja m
JOIN bk_mover_corte_mov b ON b.id = m.id;                                         -- 0

-- Invariante del corte futuro: saldo_inicial = abonos de sus ventas vivas
-- (se cumple si todo lo del futuro paso por los triggers).
SELECT c.saldo_inicial,
       (SELECT COALESCE(SUM(total_abonado), 0) FROM ventas
        WHERE corte_id = c.id AND estado <> 'anulada') AS abonado_ventas_futuro
FROM cortes c WHERE c.id = @corte_futuro;

-- Si todo cuadra:
COMMIT;
-- Si algo no cuadra, en lugar de COMMIT:
-- ROLLBACK;


-- ---------------------------------------------------------------------
-- LIMPIEZA (cuando ya no se necesite el respaldo)
-- ---------------------------------------------------------------------
-- DROP TABLE fix_mover_ventas;
-- DROP TABLE bk_mover_corte_mov;
-- DROP TABLE bk_mover_corte_ventas;


-- =====================================================================
-- ROLLBACK (despues del COMMIT). Solo valido mientras el corte destino
-- siga 'futuro' y las ventas movidas no tengan abonos nuevos/editados
-- (comprobar que total_abonado no cambio). Usa las tablas bk_*.
-- =====================================================================
-- SET @usuario_id := NULL;  -- admin que revierte
--
-- SELECT b.venta_id, b.total_abonado AS antes, v.total_abonado AS ahora,
--        c.estado AS estado_corte_destino
-- FROM bk_mover_corte_ventas b
-- JOIN ventas v ON v.id = b.venta_id
-- JOIN cortes c ON c.id = b.corte_destino;   -- antes = ahora y estado = 'futuro'
--
-- START TRANSACTION;
-- UPDATE cortes c
-- JOIN (SELECT corte_destino, SUM(total_abonado) AS s
--       FROM bk_mover_corte_ventas GROUP BY corte_destino) b ON b.corte_destino = c.id
-- SET c.saldo_inicial = c.saldo_inicial - b.s
-- WHERE c.estado = 'futuro';
-- UPDATE ventas v
-- JOIN bk_mover_corte_ventas b ON b.venta_id = v.id
-- SET v.corte_id = b.corte_id_anterior
-- WHERE v.corte_id = b.corte_destino;
-- INSERT INTO movimientos_caja SELECT * FROM bk_mover_corte_mov;
-- INSERT INTO auditoria (usuario_id, accion, tabla_afectada, registro_id,
--                        descripcion, datos_anteriores, datos_nuevos)
-- SELECT @usuario_id, 'UPDATE', 'ventas', b.venta_id,
--        CONCAT('Reversion: venta #', b.venta_id, ' vuelve al corte ', b.corte_id_anterior),
--        JSON_OBJECT('corte_id', b.corte_destino),
--        JSON_OBJECT('corte_id', b.corte_id_anterior)
-- FROM bk_mover_corte_ventas b;
-- COMMIT;
