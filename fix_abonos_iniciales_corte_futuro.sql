-- =====================================================================
-- FIX MANUAL: abonos iniciales de ventas del corte FUTURO guardados con
-- corte_id = corte de la venta (deben llevar el corte en que entro el
-- dinero = el corte ABIERTO).
-- =====================================================================
-- NO lo ejecuta el codigo. Solo datos, sin cambio de esquema.
-- Pensado para phpMyAdmin: sin variables @, cada bloque es UNA ejecucion
-- (cada "Continuar" abre una conexion nueva).
--
-- Por que: POST /ventas guardaba los abonos_iniciales con el corte de la
-- venta. En una venta del corte futuro pagada por transferencia, cuando ese
-- corte se abre balance_corte_actual no la resta como
-- transferencia_adelantada (exige a.corte_id <> v.corte_id) y el dinero
-- queda contado dos veces: como efectivo (dentro de saldo_inicial) y en
-- transferencia_cuentas. El codigo ya se corrigio (ventas_services.registro
-- usa el corte abierto); este script corrige los abonos ya guardados.
--
-- Cambiar abonos.corte_id NO dispara nada: trg_abono_update solo actua si
-- cambia el monto o el medio de pago. saldo_inicial no se toca.
--
-- CUANDO: despues de desplegar el backend corregido y ANTES de cerrar el
-- corte abierto actual (el destino es el corte abierto).
-- Reemplazar el usuario admin (1) en las ejecuciones 2 y 3.
-- =====================================================================


-- ---------------------------------------------------------------------
-- EJECUCION 1. Respaldo = lista exacta de abonos a corregir
-- (falla si la tabla ya existe: borrarla o renombrarla antes)
-- ---------------------------------------------------------------------
CREATE TABLE bk_fix_abonos_corte AS
SELECT a.id AS abono_id, a.venta_id, a.corte_id AS corte_id_anterior,
       (SELECT id FROM cortes WHERE estado = 'abierto' LIMIT 1) AS corte_destino,
       a.monto, a.medio_pago, a.medio_pago_id, a.es_domicilio, a.created_at,
       NOW() AS corregido_at
FROM abonos a
JOIN ventas v ON v.id = a.venta_id
JOIN cortes c ON c.id = v.corte_id AND c.estado = 'futuro'
WHERE a.corte_id = v.corte_id
  AND v.estado <> 'anulada';


-- ---------------------------------------------------------------------
-- EJECUCION 2. Validar (todas las filas 'OK')
-- ---------------------------------------------------------------------
SELECT b.abono_id, b.venta_id, b.corte_id_anterior, b.corte_destino,
       b.monto, mp.nombre AS medio, mp.tipo, b.es_domicilio, b.created_at,
       CASE
         WHEN (SELECT COUNT(*) FROM cortes WHERE estado = 'abierto') <> 1
                                         THEN 'ERROR: no hay un unico corte abierto'
         WHEN b.corte_destino IS NULL    THEN 'ERROR: no hay corte abierto'
         WHEN NOT EXISTS (SELECT 1 FROM usuarios WHERE id = 1 AND rol = 'admin' AND activo = 1)
                                         THEN 'ERROR: usuario no es admin activo'
         ELSE 'OK'
       END AS validacion
FROM bk_fix_abonos_corte b
JOIN medios_pago mp ON mp.id = COALESCE(b.medio_pago_id, IF(b.medio_pago = 'transferencia', 2, 1))
ORDER BY b.venta_id, b.abono_id;

-- (Ejecucion aparte) Efectivo fantasma del corte futuro: lo que el balance
-- contaria como efectivo sin serlo cuando ese corte se abra.
-- ANTES del fix = suma de los abonos por transferencia de la lista; DESPUES = 0.
SELECT c.id AS corte_futuro, c.saldo_inicial,
       t.adelantada AS transferencia_adelantada,
       t.no_transferencia AS abonos_no_transferencia,
       c.saldo_inicial - t.adelantada - t.no_transferencia AS efectivo_fantasma
FROM cortes c
JOIN (SELECT v.corte_id,
             COALESCE(SUM(CASE WHEN mp.tipo = 'transferencia' AND a.corte_id <> v.corte_id
                               THEN a.monto ELSE 0 END), 0) AS adelantada,
             COALESCE(SUM(CASE WHEN mp.tipo <> 'transferencia'
                               THEN a.monto ELSE 0 END), 0) AS no_transferencia
      FROM abonos a
      JOIN ventas v ON v.id = a.venta_id AND v.estado <> 'anulada'
      JOIN medios_pago mp ON mp.id = COALESCE(a.medio_pago_id, IF(a.medio_pago = 'transferencia', 2, 1))
      GROUP BY v.corte_id) t ON t.corte_id = c.id
WHERE c.estado = 'futuro';

-- (Ejecucion aparte, diagnostico) El corte ABIERTO no deberia tener el mismo
-- problema: abonos por transferencia registrados cuando ese corte aun era
-- futuro. Si sale alguna fila, NO correr nada mas y revisarlo aparte.
SELECT a.id AS abono_id, a.venta_id, a.corte_id, a.monto, mp.nombre AS medio,
       a.created_at, c.fecha_inicio
FROM abonos a
JOIN ventas v ON v.id = a.venta_id AND v.estado <> 'anulada'
JOIN cortes c ON c.id = v.corte_id AND c.estado = 'abierto'
JOIN medios_pago mp ON mp.id = COALESCE(a.medio_pago_id, IF(a.medio_pago = 'transferencia', 2, 1))
WHERE a.corte_id = v.corte_id
  AND a.created_at < c.fecha_inicio
  AND mp.tipo = 'transferencia';


-- ---------------------------------------------------------------------
-- EJECUCION 3. Aplicar (todo junto, con su COMMIT). Si algo falla,
-- phpMyAdmin se detiene y la transaccion se descarta sola.
-- Repetirla no duplica nada: solo toca abonos que siguen en el corte anterior.
-- ---------------------------------------------------------------------
START TRANSACTION;

INSERT INTO auditoria (usuario_id, accion, tabla_afectada, registro_id,
                       descripcion, datos_anteriores, datos_nuevos)
SELECT 1, 'UPDATE', 'abonos', b.abono_id,
       CONCAT('Abono #', b.abono_id, ' de venta #', b.venta_id, ' pasa del corte ',
              b.corte_id_anterior, ' al corte ', b.corte_destino,
              ' (corte en que entro el dinero; ajuste manual en BD)'),
       JSON_OBJECT('corte_id', b.corte_id_anterior),
       JSON_OBJECT('corte_id', b.corte_destino)
FROM bk_fix_abonos_corte b
JOIN abonos a ON a.id = b.abono_id AND a.corte_id = b.corte_id_anterior;

UPDATE abonos a
JOIN bk_fix_abonos_corte b ON b.abono_id = a.id
SET a.corte_id = b.corte_destino
WHERE a.corte_id = b.corte_id_anterior;

COMMIT;


-- ---------------------------------------------------------------------
-- EJECUCION 4. Comprobar
-- ---------------------------------------------------------------------
-- a) Todos con corte_id = corte_destino:
SELECT b.abono_id, a.corte_id, b.corte_destino
FROM bk_fix_abonos_corte b JOIN abonos a ON a.id = b.abono_id;

-- b) Repetir la consulta "Efectivo fantasma" de la ejecucion 2: debe dar 0.


-- =====================================================================
-- ROLLBACK (una sola ejecucion). Valido mientras el corte destino siga
-- abierto. Cambiar el usuario admin (1).
-- =====================================================================
-- START TRANSACTION;
-- INSERT INTO auditoria (usuario_id, accion, tabla_afectada, registro_id,
--                        descripcion, datos_anteriores, datos_nuevos)
-- SELECT 1, 'UPDATE', 'abonos', b.abono_id,
--        CONCAT('Reversion: abono #', b.abono_id, ' vuelve al corte ', b.corte_id_anterior),
--        JSON_OBJECT('corte_id', b.corte_destino),
--        JSON_OBJECT('corte_id', b.corte_id_anterior)
-- FROM bk_fix_abonos_corte b
-- JOIN abonos a ON a.id = b.abono_id AND a.corte_id = b.corte_destino;
-- UPDATE abonos a
-- JOIN bk_fix_abonos_corte b ON b.abono_id = a.id
-- SET a.corte_id = b.corte_id_anterior
-- WHERE a.corte_id = b.corte_destino;
-- COMMIT;
--
-- LIMPIEZA (cuando ya no se necesite el respaldo):
-- DROP TABLE bk_fix_abonos_corte;
