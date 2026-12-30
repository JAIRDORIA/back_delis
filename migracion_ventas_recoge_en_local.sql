-- ============================================================================
-- SnackFlow / Delis  ->  Ventas: el cliente pasa a buscar el pedido al local
-- Motor: MySQL 8.x (Clever Cloud).  NO MariaDB.
-- ----------------------------------------------------------------------------
-- ORDEN DE EJECUCION
--   1) Correr la seccion "MIGRACION" en la BD de PRUEBA y verificar con los
--      SELECT de "COMPROBACION".
--   2) Correr la MISMA seccion "MIGRACION" en PRODUCCION.
--   3) SOLO DESPUES desplegar el backend nuevo (el codigo lee esta columna;
--      si se despliega antes, POST/GET /ventas/, /ventas/<id>/detalle y
--      GET /pedidos-cocina/ fallan).
-- ----------------------------------------------------------------------------
-- QUE HACE
--   ventas.recoge_en_local  TINYINT(1) NOT NULL DEFAULT 0
--       -> 1 = el cliente pasa a buscar el pedido al local (sin direccion de
--          entrega y con valor_domicilio = 0).
--       -> las ventas existentes quedan en 0 (envio a domicilio/direccion).
-- ----------------------------------------------------------------------------
-- NOTAS
--   * Idempotente: el ALTER solo se ejecuta si la columna no existe.
--   * No hay backfill que recalcular: el DEFAULT 0 ya llena las filas
--     existentes (se incluye un UPDATE defensivo por si la columna llegara a
--     existir nullable de una corrida parcial).
--   * Los cortes ya cerrados NO se recalculan.
-- ============================================================================

-- ---------------------------------------------------------------------------
-- MIGRACION
-- ---------------------------------------------------------------------------
DELIMITER $$

DROP PROCEDURE IF EXISTS snackflow_mig_ventas_recoge_en_local $$
CREATE PROCEDURE snackflow_mig_ventas_recoge_en_local()
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME   = 'ventas'
          AND COLUMN_NAME  = 'recoge_en_local'
    ) THEN
        ALTER TABLE ventas
            ADD COLUMN recoge_en_local TINYINT(1) NOT NULL DEFAULT 0
            AFTER direccion_entrega;
    END IF;
END $$

DELIMITER ;

CALL snackflow_mig_ventas_recoge_en_local();

DROP PROCEDURE snackflow_mig_ventas_recoge_en_local;

-- Backfill defensivo (no hace nada si la columna ya es NOT NULL y tiene default)
UPDATE ventas SET recoge_en_local = 0 WHERE recoge_en_local IS NULL;

-- ---------------------------------------------------------------------------
-- COMPROBACION (correr despues de la migracion; todo debe salir OK)
-- ---------------------------------------------------------------------------
-- 1) Columna creada
SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT
FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA = DATABASE()
  AND TABLE_NAME   = 'ventas'
  AND COLUMN_NAME  = 'recoge_en_local';

-- 2) Ninguna venta existente quedo sin valor (debe devolver 0)
SELECT COUNT(*) AS ventas_sin_recoge_en_local FROM ventas WHERE recoge_en_local IS NULL;

-- 3) Reparto actual (informativo)
SELECT recoge_en_local, COUNT(*) AS cantidad
FROM ventas
GROUP BY recoge_en_local;

-- ---------------------------------------------------------------------------
-- ROLLBACK  (ejecutar SOLO si hay que revertir el backend anterior)
-- El backend viejo ignora la columna, asi que el rollback es opcional y solo
-- se hace si se quiere dejar la tabla exactamente como estaba.
-- ---------------------------------------------------------------------------
-- ALTER TABLE ventas DROP COLUMN recoge_en_local;
--
-- Verificacion del rollback (debe devolver 0 filas):
-- SELECT COLUMN_NAME FROM information_schema.COLUMNS
--  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'ventas'
--    AND COLUMN_NAME = 'recoge_en_local';
