-- ============================================================================
-- SnackFlow / Delis  ->  Productos asignados a cada empleado de produccion
-- Motor: MySQL 8.x (Clever Cloud).  NO MariaDB.
-- ----------------------------------------------------------------------------
-- ORDEN DE EJECUCION
--   1) Correr la seccion "MIGRACION" en la BD de PRUEBA y verificar con los
--      SELECT de "COMPROBACION".
--   2) Correr la MISMA seccion "MIGRACION" en PRODUCCION.
--   3) SOLO DESPUES desplegar el backend nuevo (GET/POST/PUT /empleados y
--      GET /produccion-empleados/productos leen esta tabla; si se despliega
--      antes, esos endpoints responden 500 "Table ... doesn't exist").
-- ----------------------------------------------------------------------------
-- QUE HACE
--   Crea la tabla puente empleado_productos (empleado_id, producto_id):
--     * PK compuesta (empleado_id, producto_id) -> sin asignaciones repetidas.
--     * Indice por producto_id.
--     * FKs a empleados(id) y productos(id) con ON DELETE CASCADE (en la
--       practica nunca se dispara: empleados y productos usan borrado logico).
--   No modifica ninguna tabla existente ni datos existentes.
-- ----------------------------------------------------------------------------
-- NOTAS
--   * El tipo de empleado_id / producto_id se copia de information_schema
--     (COLUMN_TYPE de empleados.id y productos.id). Desde el repo no se puede
--     saber si son INT, INT UNSIGNED o BIGINT, y una FK con tipo distinto falla.
--   * Idempotente: si la tabla ya existe no hace nada.
--   * Requiere que empleados y productos sean InnoDB (necesario para la FK).
--   * Si un producto asignado se desactiva, la fila se conserva; el backend
--     simplemente no lo muestra mientras productos.activo = 0.
-- ============================================================================

-- ---------------------------------------------------------------------------
-- PRE-CHEQUEO (informativo; ambas tablas deben salir con ENGINE = InnoDB)
-- ---------------------------------------------------------------------------
SELECT t.TABLE_NAME, t.ENGINE, c.COLUMN_TYPE AS tipo_id
FROM information_schema.TABLES t
JOIN information_schema.COLUMNS c
  ON c.TABLE_SCHEMA = t.TABLE_SCHEMA AND c.TABLE_NAME = t.TABLE_NAME AND c.COLUMN_NAME = 'id'
WHERE t.TABLE_SCHEMA = DATABASE()
  AND t.TABLE_NAME IN ('empleados', 'productos');

-- ---------------------------------------------------------------------------
-- MIGRACION
-- ---------------------------------------------------------------------------
DELIMITER $$

DROP PROCEDURE IF EXISTS snackflow_mig_empleado_productos $$
CREATE PROCEDURE snackflow_mig_empleado_productos()
BEGIN
    DECLARE v_tipo_empleado VARCHAR(64);
    DECLARE v_tipo_producto VARCHAR(64);

    IF NOT EXISTS (
        SELECT 1 FROM information_schema.TABLES
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME   = 'empleado_productos'
    ) THEN
        SELECT COLUMN_TYPE INTO v_tipo_empleado
        FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME   = 'empleados'
          AND COLUMN_NAME  = 'id';

        SELECT COLUMN_TYPE INTO v_tipo_producto
        FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME   = 'productos'
          AND COLUMN_NAME  = 'id';

        SET @snackflow_sql = CONCAT(
            'CREATE TABLE empleado_productos (',
            '  empleado_id ', v_tipo_empleado, ' NOT NULL,',
            '  producto_id ', v_tipo_producto, ' NOT NULL,',
            '  created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,',
            '  PRIMARY KEY (empleado_id, producto_id),',
            '  KEY idx_empleado_productos_producto (producto_id),',
            '  CONSTRAINT fk_empleado_productos_empleado FOREIGN KEY (empleado_id)',
            '    REFERENCES empleados (id) ON DELETE CASCADE,',
            '  CONSTRAINT fk_empleado_productos_producto FOREIGN KEY (producto_id)',
            '    REFERENCES productos (id) ON DELETE CASCADE',
            ') ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci'
        );

        PREPARE snackflow_stmt FROM @snackflow_sql;
        EXECUTE snackflow_stmt;
        DEALLOCATE PREPARE snackflow_stmt;
        SET @snackflow_sql = NULL;
    END IF;
END $$

DELIMITER ;

CALL snackflow_mig_empleado_productos();

DROP PROCEDURE snackflow_mig_empleado_productos;

-- ---------------------------------------------------------------------------
-- COMPROBACION (correr despues de la migracion)
-- ---------------------------------------------------------------------------
-- 1) Tabla y columnas (empleado_id/producto_id con el mismo tipo que los id)
SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_KEY
FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA = DATABASE()
  AND TABLE_NAME   = 'empleado_productos'
ORDER BY ORDINAL_POSITION;

-- 2) Llaves foraneas (deben salir 2 filas)
SELECT CONSTRAINT_NAME, COLUMN_NAME, REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME
FROM information_schema.KEY_COLUMN_USAGE
WHERE TABLE_SCHEMA = DATABASE()
  AND TABLE_NAME   = 'empleado_productos'
  AND REFERENCED_TABLE_NAME IS NOT NULL;

-- 3) Tabla vacia al inicio (debe devolver 0)
SELECT COUNT(*) AS asignaciones FROM empleado_productos;

-- ---------------------------------------------------------------------------
-- ROLLBACK  (ejecutar SOLO despues de volver a desplegar el backend anterior;
-- el backend nuevo falla sin esta tabla). Borra todas las asignaciones.
-- ---------------------------------------------------------------------------
-- DROP TABLE IF EXISTS empleado_productos;
--
-- Verificacion del rollback (debe devolver 0 filas):
-- SELECT TABLE_NAME FROM information_schema.TABLES
--  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'empleado_productos';
