# SnackFlow — Contexto técnico

Documento de traspaso para continuar el desarrollo en otra conversación. Proyecto de Jair Doria para el negocio **Delis**. Backend Flask + MySQL (MySQLdb, sin ORM, por cursores), frontend React + Vite con Zustand (un store por módulo) y una capa `api/*.js` sobre una instancia de axios. BD en Clever Cloud (Montreal), backend en Render (`snackflow-api.onrender.com`). Autenticación por JWT, usuario guardado en `localStorage` (no hay store de auth).

---

## 1. Lógica de cortes

- Tabla `cortes`: `id, numero, fecha_inicio, saldo_inicial, estado` (`'futuro' | 'abierto' | 'cerrado'`).
- Solo puede haber **un corte `abierto`** a la vez. Se busca con `SELECT ... WHERE estado='abierto' LIMIT 1`.
- Ventas, compras, préstamos, abonos y `movimientos_caja` se asocian a un `corte_id`.
- Un préstamo (y cada abono a un préstamo) se asocia automáticamente al corte **abierto en ese momento** — no lo manda el frontend.
- Las ventas se pueden asignar a un corte **futuro**. Mientras ese corte no esté abierto, sus abonos se suman a `cortes.saldo_inicial` en vez de insertarse en `movimientos_caja`.
  - Lo hacen los triggers de BD (no versionados; verificados con `information_schema.TRIGGERS` el 2026-12-17): `trg_abono_insert/update/delete` miran el estado del corte **de la venta** (`ventas.corte_id`), no el del abono. Futuro → `saldo_inicial ± monto`; si no → fila en `movimientos_caja` (`abono`, o `ajuste` con descripción `Correccion abono ID: …` / `Eliminacion abono ID: … de venta ID: …`, `referencia_id = venta_id`). `trg_venta_anular` hace lo mismo con `total_abonado`. Cambiar `ventas.corte_id` no dispara nada.
  - `abonos.corte_id` = corte en que entró el dinero: el front (`NuevoAbonoModal`) manda el corte abierto y desde el 2026-12-18 `POST /abonos` rechaza (400) un `corte_id` que no sea el abierto; los `abonos_iniciales` de `POST /ventas` también se guardan con el corte abierto (antes usaban el de la venta y, en ventas del futuro pagadas por transferencia, el balance contaba ese dinero dos veces al abrirse el corte; datos viejos: `fix_abonos_iniciales_corte_futuro.sql`). `balance_corte_actual` resta como `transferencia_adelantada` los abonos por transferencia con `a.corte_id <> v.corte_id`.
  - Ventas metidas por error en el corte abierto que eran del futuro: `fix_mover_ventas_a_corte_futuro.sql` (corrección manual de datos: deja la venta como si se hubiera creado en el futuro; no toca `abonos.corte_id` ni las compras de domicilio).
- `movimientos_caja` es el libro mayor de caja: `tipo` (`ingreso`/`egreso`), `concepto`, `monto`, `medio_pago`, `corte_id`, `referencia_id`.
- `balance_corte_actual()` calcula: `total_ventas` (**solo productos**: `SUM(total - valor_domicilio)`; el domicilio es dinero de paso), `ventas_productos`, `total_compras` (= `compras_insumos` + `compras_domicilios`), `domicilios_cobrados`/`domicilios_pagados`/`diferencia_domicilios`, `dinero_caja` (ingresos-egresos de `movimientos_caja`), `dinero_caja_real` (incluye `saldo_inicial`, excluye abonos de ventas futuras), `total_efectivo`/`total_transferencia` (calculado desde `abonos`−`compras` por `medio_pago`, **no** directamente desde `movimientos_caja` — hubo que sumarle a mano el neto de `prestamo`/`pago_prestamo` porque los préstamos no pasan por `abonos`/`compras`), `saldo_pendiente_ventas`, `saldo_pendiente_anteriores`. `resultado` = `ventas_productos - compras_insumos` (el domicilio queda fuera; su neto está en `diferencia_domicilios`).
- **Corte actual vs próximo corte (2026-12-18):** "dinero del próximo corte" = abonos de ventas (no anuladas) cuyo corte está en `futuro`, por medio de pago (se identifica por el corte de la **venta**). `efectivo_caja` ya lo excluía; `transferencia_cuentas` lo incluye (es saldo real del banco). `balance_corte_actual` agrega `efectivo_futuro`, `efectivo_cajon_total`, `transferencia_futuro`, `transferencia_corte`, `dinero_caja_corte` (= `efectivo_caja + transferencia_corte`, lo que muestra la card "Total en caja" en Balance y Dashboard), `dinero_futuro` y `corte_futuro` `{id, numero, cantidad_ventas, total_ventas, total_pagado, pagado_efectivo, pagado_transferencia, saldo_pendiente}`. `GET /medios-pago/saldos` agrega `saldo_corte`/`saldo_futuro` por cuenta y `total_corte`/`total_futuro`. Retiros y "vaciar cuentas" solo sacan la parte del corte actual (decisión del cliente: opción A). Los préstamos por transferencia también validan contra `saldo - saldo_futuro` de la cuenta (`obtener_saldo_cuenta`); en efectivo ya se validaba solo con `movimientos_caja` del corte abierto, que no incluye lo del próximo corte.
- Historial de cortes: al exportar/ver detalle de un corte hay que traer **todas** las páginas de ventas/compras (se corrigió un bug donde se limitaba a 100 registros).

## 2. Zona horaria

- Todo se guarda en **UTC** en la base de datos (`MYSQL_INIT_COMMAND` ya no fuerza `-05:00`).
- La conversión a hora Colombia (`America/Bogota`) se hace **solo en la capa de presentación** (frontend) o explícitamente con `zoneinfo` cuando el backend necesita saber "qué es hoy en Colombia" (ej. `pedidos_cocina_service.py`).
- Hubo un bug de doble conversión (se guardaba ya en hora Colombia pero se interpretaba como UTC al mostrar) — ya resuelto.

## 3. Inventario: bandejas + unidades sueltas

- Tabla `inventario`: `producto_id, stock_actual` (bandejas, puede ser negativo), `unidades_sueltas` (puede ser negativo), `stock_minimo`.
- `productos.unidades_por_bandeja` define la conversión.
- Fórmula estándar (se usa en todos lados: ventas, combos, producción, edición manual):
  ```
  total_unidades = stock_actual * unidades_por_bandeja + unidades_sueltas
  nuevas_bandejas = int(total_unidades / unidades_por_bandeja)   # trunca hacia 0, no floor
  nuevas_sueltas  = total_unidades - nuevas_bandejas * unidades_por_bandeja
  ```
- El descuento **no ocurre al crear la venta**, ocurre cuando `ventas.estado` pasa a `entregada` (acción del admin, `PUT /ventas/<id>`), vía `descontar_inventario_venta`.
- Productos simples: se descuentan bandejas directo (`stock_actual -= cantidad`), sin tocar `unidades_sueltas`.
- Combos: se descuenta en **unidades**, no en bandejas, usando la fórmula de arriba.
- Anular una venta revierte: trigger `trg_venta_anular` para productos simples, `revertir_inventario_detalle` + `_sumar_inventario` (Python) para combos.
- Edición manual de cantidades (`ModalEditarCantidades`, `cntActualizarCantidades`) normaliza con la misma fórmula y registra en `auditoria` (`datos_anteriores`/`datos_nuevos` en JSON).

## 4. Combos (catálogo vs. personalizados)

- `venta_detalle`: `producto_id` (NULL si es combo), `es_combo`, `combo_id`, `combo_productos` (JSON, solo si el combo fue **personalizado** en el momento de la venta).
- **Combo de catálogo**: `combo_id` con valor, `combo_productos = NULL`. Su composición vive en `combo_detalle` (`combo_id, producto_id, cantidad_unidades`).
- **Combo personalizado**: `combo_id = NULL`, `combo_productos` tiene el JSON `[{producto_id, cantidad_unidades}, ...]`.
- `descontar_inventario_venta` decide cuál de los dos casos usar mirando si `combo_productos` viene o no.

### Bug corregido recientemente
`actualizar_detalle_venta` (edición de una venta pendiente) borraba y reinsertaba `venta_detalle` **sin** `combo_productos`. Cualquier edición de una venta con combo personalizado (aunque fuera de otra línea) borraba su composición sin error visible — el panel de cocina lo mostraba vacío y el inventario no se descontaba bien.
**Ya corregido en backend:** `obtener_venta_detalle` devuelve `combo_productos` parseado; `actualizar_detalle_venta` lo persiste si `item["productos"]` viene; el controller valida su forma; `useEditarVentaStore.js` ya lo carga y lo reenvía.
**Resuelto en frontend:** `EditarVentaModal.jsx` ya permite **ver y editar la composición** de un combo (de catálogo o personalizado), replicando la UI de `nuevaVentaModal.jsx`:
- Botón por fila de combo que abre un sub-modal de composición (producto + `cantidad_unidades`, agregar/eliminar filas). No incluye campo de precio: el precio se sigue editando en la tabla principal (`precio_unitario`).
- Chip "Catálogo" / "Personalizado" junto al nombre del combo (según `productos` sea `null` o un array).
- Regla: si el combo de catálogo **no** se modifica (o la composición editada equivale a la del catálogo), se queda como catálogo (`combo_id` con valor, sin `productos`). Si la composición cambia, pasa a **personalizado** (`combo_id = null` + `productos`) y eso es lo que se descuenta del inventario. Nunca se envía `combo_id` junto con `productos`.
- La lógica vive en una acción del store (`actualizarComposicionCombo(index, productos | null)` en `useEditarVentaStore.js`); `guardarCambios` mantiene el mismo contrato de `PUT /ventas/<id>/detalle`.
- Los nombres de los productos de `combo_productos` se resuelven con la lista `productos` de `useNuevaVentaStore` (el JSON solo trae `producto_id` y `cantidad_unidades`).
**A verificar:** que el botón de editar (lápiz) en `Ventas.jsx` solo se muestre en ventas `pendiente`. Editar la composición de una venta ya `entregada` no revertiría ni reajustaría el inventario ya descontado.

## 5. Préstamos a clientes (v2, con abonos parciales)

- Tabla `prestamos`: `monto, total_abonado, saldo_pendiente, medio_pago` (con el que se prestó), `medio_pago_pago` (medio del último abono), `estado` (`pendiente`/`pagado`), `observacion`, `fecha`, `fecha_pago`, `usuario_pago_id`.
- Tabla `pagos_prestamos`: historial de cada abono individual (igual patrón que `abonos` para ventas).
- `movimientos_caja.concepto` incluye `'prestamo'` (egreso al prestar) y `'pago_prestamo'` (ingreso al abonar).
- Disponibilidad de caja para prestar se calcula sumando ingresos−egresos de `movimientos_caja` por `corte_id` + `medio_pago` (fuente única de verdad, no duplica lógica del balance). Para préstamos por `transferencia`, el disponible se valida contra `v_saldos_cuenta` (saldo de la cuenta elegida), y `POST /prestamos` guarda `medio_pago_id` en `prestamos` y en `movimientos_caja`.
- Un abono a préstamo se asocia al corte **abierto en el momento del abono**, no al corte original del préstamo (igual que los abonos de venta).
- `GET /prestamos/` devuelve además `resumen` (calculado por `resumen_prestamos()`), con los totales **globales** de toda la tabla `prestamos` (`total_prestado`, `total_abonado`, `saldo_por_cobrar`, `pendientes`, `pagados`); no dependen de `estado`, `q`, `cliente_id` ni de la paginación.
- Endpoints: `POST/GET /prestamos`, `GET/POST /prestamos/<id>/abonos`.

## 6. Autenticación y roles

- `usuarios.rol`: `enum('admin','cajero','cocina')`.
- Solo el admin principal (`id == 1`) puede crear usuarios nuevos.
- **Cambio de diseño clave:** `token_requerido` ahora **rechaza al rol `cocina` con 403 por defecto**. Así, todas las rutas existentes quedan cerradas para cocina sin tener que tocarlas una por una.
- `token_requerido_cocina` + `rol_requerido(['cocina','admin'])` son los únicos decoradores que sí dejan pasar a `cocina` — solo se usan en las rutas del panel de pedidos.
- **Usuario desde el token:** `POST /ventas`, `POST /abonos`, `POST/PUT /compras`, `POST /prestamos` y `POST /prestamos/<id>/abonos` ya no leen `usuario_id` del cuerpo; usan `g.usuario["id"]` (ignoran el valor enviado en el payload). Las rutas ya llevaban `@token_requerido`.
- Frontend: `RutaProtegida` en `App.jsx` acepta `rolesPermitidos` y redirige según el rol; el login redirige a `/cocina` o `/` según `res.data.usuario.rol`.
- El objeto `usuario` vive en `localStorage`, no en un store. Patrón usado en todo el código nuevo: `JSON.parse(localStorage.getItem('usuario') || 'null')?.id`.
- Claves de sesión en `localStorage`: **`access_token`** (JWT) y **`usuario`** (JSON con `id`, `nombre`, `rol`). Cualquier código que cierre sesión debe borrar exactamente esas dos claves.
- `Login.jsx`: si ya hay `access_token`, redirige según el rol (`cocina` → `/cocina`, resto → `/`) usando `replace`. Por eso entrar a `/login` con sesión iniciada no muestra el formulario: hay que cerrar sesión o borrar el `localStorage`.
- `api/axios.js`: el interceptor de respuesta ante un **401** limpia la sesión y manda a `/login`, **excepto** en `/auth/login` (ahí el 401 significa credenciales incorrectas y debe mostrarse el mensaje). El **403** no cierra sesión (es permiso denegado, como el de `cocina` en rutas del admin).
- **Pendiente:**
  - `useInactivityTimer()` corre en toda `RutaProtegida` y cerraría la sesión del panel de cocina tras 5 min sin clics. Se resolverá agregándole un parámetro de activación (`useInactivityTimer(rol !== 'cocina')`) para que solo aplique a `admin` y `cajero`.
  - Confirmar cuánto dura el JWT en el backend (si es de 1 hora, un turno completo de cocina lo vencería a la mitad aunque el temporizador esté desactivado, y el interceptor de 401 cerraría la sesión). Opciones: token más largo solo para el rol `cocina`, o refresh token.

## 7. Panel de Pedidos (cocina) — construido

Pantalla completamente separada del admin (ruta `/cocina`), sin sidebar ni módulos de SnackFlow visibles. Diseño de referencia provisto por el cliente en Figma (header oscuro con fecha/usuario/contadores, grilla de tarjetas, combo expandible, botón "Entregar" grande).

### Decisión de negocio importante (cambió a mitad del desarrollo)
Marcar "Entregar" desde el panel de cocina **no** descuenta inventario ni cambia `ventas.estado`. Solo dos columnas nuevas en `ventas`: `entregada_cocina_at`, `entregada_cocina_por`. El admin sigue siendo quien confirma de verdad (`PUT /ventas/<id>` con `estado=entregada`), exactamente como ya funcionaba — el descuento de inventario no se tocó.

### Backend (operativo, probado con datos reales)
- `GET /pedidos-cocina/` — pedidos pendientes del día (por `fecha_entrega` en hora Colombia), con detalle de productos/combos anidado. Por cada pedido devuelve además **celular**, **dirección** y **`saldo_pendiente`**. No expone precios por producto ni otros datos de dinero.
- `PUT /pedidos-cocina/<id>/entregar` — marca `entregada_cocina_at`. Protegido contra doble marcado con el propio `WHERE` del `UPDATE` (condición de carrera entre dos tablets).
- `GET /pedidos-cocina/por-confirmar` — para el admin: ventas que cocina ya entregó y el admin no ha confirmado. Alimenta el aviso "la venta {id} fue entregada en cocina".
- Acceso: solo `token_requerido_cocina` + `rol_requerido(['cocina','admin'])`; el resto de rutas del sistema rechaza a `cocina` con 403.
- **Reprogramación (2026-12-11):** si el admin cambia `fecha_entrega` con `PUT /ventas/<id>` y la venta sigue `pendiente`, se limpian `entregada_cocina_at/por`: el pedido vuelve al panel en su nueva hora y sale del aviso "por confirmar". Ver sección 14.

### Frontend (construido)
- **Archivos:** `src/pages/pedidos/panelcocina.jsx` (pantalla), `src/store/Usepedidoscocinastore.js` (estado, acción de entregar y polling/auto-refresco), `src/api/pedidoscocinaapi.js` (GET pedidos, PUT entregar).
- **Ruta:** `/cocina` en `App.jsx`, envuelta en `RutaProtegida rolesPermitidos={['cocina']}` y **sin** `Layout`. El login redirige al rol `cocina` a esta ruta; un `cocina` que intente entrar a `/` es devuelto a `/cocina`.
- **Estilos:** solo Tailwind, sin archivos CSS aparte.
- **Datos que muestra por pedido:** código (es el `id` del backend), celular, dirección y `saldo_pendiente` (el mismo valor en la card y en el modal; sin precios por producto), junto con el detalle de productos/combos.
- **Header:** chip con el texto "Cocina" y botón **"Cerrar sesión"** accesible sin sidebar. `cerrarSesion` borra `access_token` y `usuario` y navega a `/login` con `replace`.

### Pendiente del panel
- Que la sesión de `cocina` no se cierre por inactividad (ver sección 6).
- Confirmar la duración del JWT para turnos largos (ver sección 6).


### Aviso "por confirmar" en Ventas.jsx (admin) — resuelto
- Consume `GET /pedidos-cocina/por-confirmar` (array con `id` de la venta, `nombre_cliente`, `entregada_cocina_at` en UTC y `hora_local` ya en hora Colombia). Función `getPedidosPorConfirmar` en `api/pedidoscocinaapi.js` y store propio (`usePorConfirmarStore.js`), independiente de la lista `ventas` (que está paginada a 20 y filtrada por corte).
- **Banner** entre el header de Ventas y las KPI cards, solo si hay pedidos por confirmar: hasta 3 ítems con "Ver todos", y un botón "Confirmar" por ítem que reutiliza el modal de entrega existente (`setEntregarId`), sin tocar la lógica de `PUT /ventas/<id>` ni el descuento de inventario.
- **Chip** "En cocina · {hora_local}" junto al badge de Estado en la fila de cada venta que cocina ya entregó.
- Refresco silencioso cada ~30 s (pausado con `document.hidden`) y tras entregar o anular una venta.
- Si la petición falla (por ejemplo 403), el aviso simplemente no se muestra: no hay alertas ni cierre de sesión.
- **A decidir:** según la regla de acceso, `/pedidos-cocina/*` solo deja pasar a `cocina` y `admin`. Si el rol `cajero` también debe ver el aviso, hay que abrirle `GET /pedidos-cocina/por-confirmar` en el backend.

---

## 8. Módulos cotizados, no iniciados

Cotización enviada por **$600.000**, 3 semanas, anticipo 30%:
1. Panel de pedidos (arriba) — $150.000.
2. **Medios de pago personalizados** — $300.000. Reemplazar el `ENUM` fijo (`efectivo/transferencia/otro`) por una tabla `medios_pago` administrable (ej. "Nequi de Miguel"). Toca `ventas`/`abonos`, `compras`, `prestamos`, `pagos_prestamos`, `movimientos_caja`, y obliga a rediseñar el balance para sumar dinámicamente por cada medio configurado. Es el módulo más grande de los tres. *(Avance 2026-10-15/16: construido el CRUD backend de la tabla `medios_pago` — `routes/medios_pago.py`, `controllers/medios_pago_controller.py`, `services/medios_pago_services.py`, `models/medios_pago_model.py` — con auditoría, y `GET /medios-pago/saldos` sobre `v_saldos_cuenta`. POST /abonos, POST /ventas, PUT /abonos/<id>, POST/PUT /compras, POST /prestamos y POST /prestamos/<id>/abonos ya validan con `resolver_medio_pago` y guardan/actualizan `medio_pago_id`; `otro` dejó de ser válido en esos flujos. Agregado `GET /medios-pago/<id>/movimientos` (paginado, filtros `desde`/`hasta`, lee `v_movimientos_cuenta`). `GET /cortes/balance` ahora incluye `transferencia_cuentas`, `transferencia_adelantada`, `efectivo_caja` y `dinero_caja_total` (calculados con `medios_pago`/`v_saldos_cuenta`). Agregado `POST /medios-pago/<id>/retiros`: retiro de una cuenta de transferencia a ahorros (monto > 0 con máx. 2 decimales, descripción opcional de 255, usuario del token); valida cuenta existente/no de sistema, corte abierto y saldo en `v_saldos_cuenta` con `SELECT ... FOR UPDATE` sobre `medios_pago`, inserta en `retiros_cuentas` y audita en la misma transacción. Agregado `POST /medios-pago/retiros/vaciar`: retira el saldo completo de todas las cuentas de transferencia no de sistema con saldo > 0 en una sola transacción (FOR UPDATE, corte abierto, auditoría por cuenta); responde `{mensaje, cantidad, total, retiros}` y con cantidad 0 devuelve "No hay saldo para retirar". Pendiente migrar balance.)*
3. **Producción con selección de empleado** — $150.000. Pantalla tipo kiosco (sin contraseña) donde un empleado (entidad nueva, separada de `usuarios`) elige su nombre y registra lo producido. Reutiliza la lógica de bandejas/sueltas que ya existe (`_sumar_inventario`). Falta: tabla `empleados`, CRUD desde admin, la pantalla kiosco, y conectar con `auditoria` (hoy pensada para `usuarios`, no para `empleados`). *(Avance, verificado en código el 2026-12-11: ya existen la tabla `empleados` con CRUD de admin (`/empleados`) y el panel (`/produccion-empleados`): usuario de rol `produccion`, registro `pendiente` en `producciones_empleado` y aceptar/rechazar del admin, que es cuando se suma al inventario. Productos asignados por empleado: ver sección 16.)*

## 9. Bugs y patrones a vigilar (aprendizajes de esta conversación)

- **Endpoints con `LIMIT` fijo + filtro en frontend**: varios `getX(pagina, limite)` traían todo con un límite fijo (190-200) y filtraban en el cliente — se rompía al superar el límite. Corregido en clientes (parámetro `q` + debounce) y compras (mismo patrón). En ventas se optó por filtrar por `cliente_id` sin paginar, en vez de `q`, para el caso de "ver deudas de un cliente". **Inventario todavía tiene este problema pendiente de corregir.**
- **Cursores MySQL sin cerrar / `1226 max_user_connections`**: el `1226` era el tope de **5 conexiones por usuario** de Clever Cloud con 1 conexión nueva por request (sin pool). **Resuelto 2026-10-21** con pool por proceso en `utils/db.py` (`PoolMySQL` + `_liberar`): env `DB_POOL_SIZE=2` (conexiones por proceso), `DB_POOL_TIMEOUT=10`, `DB_POOL_ENABLED=1` (`0` devuelve el comportamiento original de Flask-MySQLdb). Los cursores se cierran siempre con `cursor_ctx` (`finally`).
- **Nombres de campo inconsistentes entre servicios de clientes**: unos devuelven `id`/`nombre`, otros (los que usan los modales de abonos y préstamos) devuelven `ID_Cliente`/`Cli_Nombre` (vía `cliente(...).toDic()`). **Nunca asumir el shape de un objeto sin confirmarlo con un dato real.**
- **`usuario_id` hardcodeado en `1`**: se fue corrigiendo módulo por módulo (ventas, compras, préstamos) reemplazándolo por el id real de `localStorage`. Revisar si queda en algún lado más.
- **`BIGINT UNSIGNED value is out of range`**: pasa cuando SQL crudo suma/resta una columna con signo (`stock_actual`) con una columna `UNSIGNED` (`cantidad`), y el resultado da negativo. MySQL promueve toda la expresión a unsigned. Corregido con `CAST(... AS SIGNED)` en `trg_produccion_insert` y `trg_venta_anular`. **Puede haber más casos sin descubrir** en cualquier trigger/SQL crudo que combine estos dos tipos.
- **Bucle de redirección + pantalla en blanco al cerrar sesión (panel de cocina):** `cerrarSesion` borraba la clave `'token'` en vez de `'access_token'`. El token seguía guardado, `Login` mandaba a `/`, y `RutaProtegida` (sin `usuario`, por tanto sin `rol`) se redirigía a sí misma en bucle, sin error en consola. **Regla:** las claves de sesión son `access_token` y `usuario`. Además, conviene que `RutaProtegida` limpie la sesión y mande a `/login` si hay token pero no hay rol.
- **401 del login vs. sesión vencida:** el interceptor de axios no debe actuar sobre el 401 de `/auth/login`, o se pierde el mensaje "Usuario o contraseña incorrectos".
- **Un 503 puntual en Render** (visto una vez, sin confirmar causa raíz) — sospecha de cold start del plan free o crash loop por conexiones agotadas. El componente de "conexiones agotadas" quedó mitigado el 2026-10-21 con el pool por proceso (ver bullet de cursores/1226).

## 10. Estructura de tablas relevantes (nombres exactos usados en el código)

`cortes(id, numero, fecha_inicio, saldo_inicial, estado)` · `retiros_cuentas(id, medio_pago_id, corte_id, usuario_id, monto, descripcion, fecha)` · `ventas(id, cliente_id, corte_id, usuario_id, fecha_venta, fecha_entrega, direccion_entrega, total, valor_domicilio, total_abonado, saldo_pendiente, estado, observacion, nombre_cliente, entregada_cocina_at, entregada_cocina_por)` · `venta_detalle(id, venta_id, producto_id, combo_id, nombre_producto, cantidad, precio_unitario, subtotal, es_combo, combo_productos)` · `abonos(id, venta_id, corte_id, usuario_id, monto, fecha, medio_pago, medio_pago_id, es_domicilio, observacion)` · `inventario(id, producto_id, stock_actual, unidades_sueltas, stock_minimo, updated_at)` · `productos(id, nombre, unidades_por_bandeja, ...)` · `combo_detalle(combo_id, producto_id, cantidad_unidades)` · `compras(id, proveedor_id, corte_id, usuario_id, fecha, medio_pago, total, descripcion, eliminada, categoria, venta_id)` · `movimientos_caja(id, corte_id, usuario_id, tipo, concepto, referencia_id, monto, descripcion, medio_pago)` · `prestamos(id, cliente_id, corte_id, usuario_id, monto, total_abonado, saldo_pendiente, medio_pago, medio_pago_pago, estado, observacion, fecha, fecha_pago, usuario_pago_id)` · `pagos_prestamos(id, prestamo_id, corte_id, usuario_id, monto, medio_pago, observacion, fecha)` · `usuarios(id, nombre, username, password_hash, rol, activo, created_at, updated_at)` · `auditoria(id, usuario_id, accion, tabla_afectada, registro_id, descripcion, datos_anteriores, datos_nuevos, fecha)` · `producciones(id, producto_id, cantidad, unidades_sueltas, usuario_id, fecha, observacion)` · `empleados(id, nombre, activo, created_at, updated_at)` · `empleado_productos(empleado_id, producto_id, created_at)`.

*Actualización 2026-10-23 (valor de domicilio):* `ventas.valor_domicilio DECIMAL(12,2) NOT NULL DEFAULT 0` y `abonos.es_domicilio TINYINT(1) NOT NULL DEFAULT 0`. En `POST /ventas`, `valor_domicilio` es opcional (>= 0, máx. 2 decimales, tope 1.000.000; ausente = 0); `abonos_iniciales[].es_domicilio` es booleano opcional (default false). Se valida `total = detalle + valor_domicilio`, que los abonos de productos no superen `total - valor_domicilio`, que los abonos de domicilio no superen `valor_domicilio` y que no haya abonos de domicilio si `valor_domicilio = 0`. El `INSERT` de ventas guarda `valor_domicilio` y el de abonos guarda `es_domicilio`; `saldo_pendiente` sigue siendo columna generada (`total - total_abonado`). `PUT /ventas/<id>/detalle` acepta `valor_domicilio` opcional (ausente = conserva el actual de la BD), valida contra lo ya pagado (`es_domicilio` 0/1) y guarda `total = detalle + valor_domicilio` en el mismo UPDATE con `SELECT ... FOR UPDATE`. `PUT /ventas/<id>` ya no escribe `ventas.total` (ignora el `total` del payload). `POST /abonos` acepta `es_domicilio` booleano opcional (default false) y valida el tope por tipo (productos vs domicilio, con mensaje del pendiente de ese tipo); `PUT /abonos/<id>` no permite cambiar `es_domicilio` y valida el monto contra el tope de su tipo excluyendo el monto anterior. Lecturas: `GET /ventas/<id>/detalle` y comprobante devuelven `valor_domicilio`, `domicilio_pagado`, `domicilio_pendiente`, `subtotal_productos`, `productos_pagado`, `productos_pendiente` (anulada = todo 0); `GET /ventas` devuelve `valor_domicilio` y `domicilio_pendiente` con un LEFT JOIN agregado (sin N+1); abonos devuelven `es_domicilio` bool; recibo devuelve `es_domicilio`, `valor_domicilio`, `domicilio_pendiente` y `productos_pendiente`. Pendiente: reportes.

*Actualización 2026-11-03 (paginación/búsqueda):* `GET /prestamos/` (`pagina`, `limite` ≤ 100, `q`, `estado`, `cliente_id`; respuesta objeto `{datos,total,pagina,limite,total_paginas,resumen}`, donde `resumen` trae los totales globales `total_prestado`/`total_abonado`/`saldo_por_cobrar`/`pendientes`/`pagados`), `GET /proveedores/` (`pagina`, `limite` ≤ 100, `q`), `GET /inventarios/` y `GET /productos/` (`q`, `limite` ≤ 200). Con esto el pendiente de inventario con filtro en frontend queda resuelto en backend.

*Actualización 2026-11-06 (valor del inventario):* `GET /inventarios/valor` (`@token_requerido`, admin/cajero; `cocina` recibe 403) devuelve `{valor_detal, valor_mayor}` (floats). Cálculo: `Σ GREATEST(stock_actual, 0) * precio` solo con bandejas completas (ignora `unidades_sueltas` y stock negativo), solo productos con `activo = 1`; `precio_detal` y `precio_almayor` son **por bandeja**. Los combos no entran (no tienen inventario propio). Sin cambios de esquema. Función `valor_inventario()` en `services/inventario_services.py`. No depende de paginación ni de `q` del listado.

*Actualización 2026-11-06 (compras):* `GET /compras/` ahora busca con `q` (máx. 100) en `descripcion`, nombre del proveedor o id exacto, y la respuesta agrega `resumen: {cantidad_compras, total_gastado}` calculado sobre **todas** las compras no eliminadas del corte consultado (`corte_id` o el abierto), sin importar `q` ni la página. Las cards del frontend deben leer `resumen` en vez de sumar la página.

*Actualización 2026-11-09 (ventas por día de la semana):* `GET /ventas/por-dia-semana?semanas=N` (`@token_requerido`; `cocina` recibe 403) suma `ventas.total` por día de la semana de los últimos 7×N días corridos (N 1–8, def. 3), según `fecha_entrega` (UTC en BD; el día local se saca con desfase fijo de 5 h porque Colombia no tiene DST) y estados `pendiente`/`entregada`. Con 3 semanas, el lunes suma los 3 lunes. Devuelve siempre 7 días y `mejor_dia`.

**Actualización 2026-11-09 (swagger):** `swagger.json` sincronizado. Nuevas rutas: `GET /inventarios/valor`, `GET /ventas/por-dia-semana`, `POST /medios-pago/{id}/retiros`, `POST /medios-pago/retiros/vaciar`. Contratos actualizados: `GET /prestamos/` (objeto paginado con `resumen`, params `pagina`/`limite`/`q`/`cliente_id`), `GET /proveedores/` (paginado con `q`), `GET /inventarios/` y `GET /productos/` (`q`, `limite` ≤ 200) y `GET /compras/` (`q` ampliado y `resumen`). Sin cambios de código.

*Actualización 2026-11-10 (serie diaria de ventas cobradas):* nuevo `GET /ventas/serie-diaria?modo=corte|dias&dias=N` (`@token_requerido`; `cocina` 403), para la gráfica "Ventas del corte". Mide **dinero cobrado**, no facturado: cada venta aporta su `total_abonado` (el total si ya está pagada, o solo lo abonado si sigue pendiente) al día de su `fecha_entrega`; las ventas sin abonos no aportan y se excluyen las anuladas. Agrupa con `DATE(DATE_SUB(fecha_entrega, INTERVAL 5 HOUR))` (desfase fijo de 5 h, sin DST) y rellena con 0 los días sin ventas. `modo=corte` (def.) = solo `corte_id` del corte **abierto** (las ventas del corte futuro entran cuando su corte se abra), del inicio del corte a hoy, extendido hasta el último día con datos si hay ventas ya abonadas con `fecha_entrega` futura; 404 si no hay corte abierto. `modo=dias` = últimos `dias` (1–366, def. 30) días corridos incluyendo hoy, sin filtrar por corte. Respuesta `{modo, desde, hasta, corte_id, corte_numero, corte_fecha_inicio, dias:[{fecha,total,cantidad}], total, cantidad}`; `total` es la suma de los puntos. Sin cambios de esquema ni SQL de migración. `swagger.json` actualizado.

---

## 11. Domicilios: compras `categoria='domicilio'` (2026-11-11)

Contexto: el pago al domiciliario se registraba como una compra normal a un proveedor llamado "domi", así que el domicilio inflaba ingresos y egresos y no se sabía a qué venta pertenecía. Ahora es una **categoría de compra** ligada a la venta. El proveedor sigue siendo libre (no se depende del nombre "domi").

### Esquema (SQL aparte, correr ANTES de desplegar)
`migracion_compras_domicilio.sql` (idempotente, con bloque de ROLLBACK y SELECT de comprobación):
- `compras.categoria ENUM('insumo','domicilio') NOT NULL DEFAULT 'insumo'` → todas las compras existentes quedan `insumo`.
- `compras.venta_id INT NULL` + índices `idx_compras_categoria` / `idx_compras_venta`. **Sin FK** (no se pudo verificar el tipo exacto de `ventas.id`); la integridad se valida en el service.

### Reglas
- `categoria='domicilio'` exige `venta_id` de una venta existente, no anulada y con `valor_domicilio > 0`. `categoria='insumo'` exige `venta_id` vacío. Errores: **400** con `{"mensaje": ...}`.
- Una venta puede tener **varias** compras de domicilio. Se considera pagado cuando `SUM(compras.total)` de las vigentes (`eliminada = 0`) `>= valor_domicilio`. La suma **puede superar** `valor_domicilio` (el domicilio puede costar más de lo cobrado): solo se valida `total > 0`.
- Anular una compra = `DELETE /compras/<id>` (baja lógica `eliminada = 1`): deja de contar y la venta vuelve a mostrar pendiente.
- **Anular una venta NO anula sus compras de domicilio** (regla elegida): el egreso ya ocurrió en el corte en que se hizo la compra y los cortes cerrados no se recalculan. La respuesta de `PUT /ventas/<id>/anulacion` lo informa en `datos.compras_domicilio`, `datos.compras_domicilio_total` y `datos.advertencia` para que el admin decida si elimina las compras a mano.
- **El egreso cuenta en el corte en que se hace la compra**, no en el de la venta. `cerrar_corte()` solo cambia estados (no recalcula nada), así que los cortes ya cerrados siguen consistentes porque el balance se calcula al vuelo.
- El monto lo escribe el usuario (el front sugiere `domicilio_pendiente_compra`).

### Ingresos sin domicilio
- `GET /cortes/balance`: `total_ventas` ahora es **solo productos** (`SUM(total - valor_domicilio)`) y es igual a `ventas_productos`. Campos nuevos: `ventas_productos`, `domicilios_cobrados` (abonos `es_domicilio = 1` del corte), `domicilios_pagados` (compras `domicilio` del corte), `diferencia_domicilios` (`cobrados - pagados`, puede ser negativa), `compras_insumos`, `compras_domicilios`. `total_compras` = insumos + domicilios (mismo número que antes). `resultado` = `ventas_productos - compras_insumos`.
- `GET /ventas/por-dia-semana`: suma `total - valor_domicilio`.
- `GET /ventas/serie-diaria`: ahora suma **abonos con `es_domicilio = 0`** (antes `total_abonado`, que incluía domicilio).
- `GET /cortes/ingresos-ventas`: excluye abonos `es_domicilio = 1`.
- La **caja no cambia**: `dinero_caja_total`, `efectivo_caja`, `total_efectivo`, `total_transferencia` y `transferencia_cuentas` siguen incluyendo el domicilio (entra por el medio con que se cobró y sale por el medio de la compra).
- `clientes_top` **no se tocó**: sigue sumando `ventas.total` porque mide consumo del cliente, no ingreso del negocio (documentado como decisión).

### Ventas: pago al domiciliario
`GET /ventas/` y `GET /ventas/<id>/detalle` agregan:
- `subtotal_productos` (total − valor_domicilio),
- `domicilio_pagado_compra`, `domicilio_pendiente_compra`, `domicilio_compra_completa` (bool).

No chocan con `domicilio_pagado`/`domicilio_pendiente`, que son el **cobro al cliente** (abonos `es_domicilio = 1`); los `*_compra` son el **pago al domiciliario**. En ventas anuladas los `*_compra` reflejan lo realmente pagado (histórico); el selector no lista anuladas.

Selector del modal de compras: `GET /ventas/con-domicilio?pagina&limite&q&solo_pendientes` (`@token_requerido`) — ventas no anuladas con `valor_domicilio > 0`, con búsqueda en servidor por id o nombre del cliente y paginación (límite ≤ 100).

### Compras
- `GET /compras/?categoria=insumo|domicilio` (filtro en servidor). Listado y detalle devuelven `categoria`, `venta_id`, `venta_cliente` (`LEFT JOIN` a `ventas`/`clientes`) y `venta_estado`.
- `resumen` global del corte ahora trae `por_categoria: {insumo: {cantidad, total}, domicilio: {cantidad, total}}` además de `cantidad_compras` y `total_gastado` (= suma de ambas).
- `POST /compras/` y `PUT /compras/<id>` aceptan `categoria` (def. `insumo` en POST) y `venta_id`. En `PUT`, si `categoria` no se envía se conserva la actual (y su `venta_id`), para que el frontend viejo no reclasifique una compra de domicilio por accidente.
- `swagger.json` actualizado con todo lo anterior.

---

## 12. Dashboard: productos sin movimiento (2026-11-12)

Métrica de la gráfica "Productos sin movimiento". Sin cambios de esquema.

- Endpoint: `GET /productos/sin-movimiento?dias=15&limite=5` (`@token_requerido`; `cocina` recibe 403). `dias` 1–365 (def. 15), `limite` 1–50 (def. 5).
- Universo: productos con `activo = 1` y stock total > 0 (`stock_actual * unidades_por_bandeja + unidades_sueltas`, sumando las filas de `inventario`).
- Movimiento: un producto cuenta como movido si aparece en una venta no anulada (`estado IN ('pendiente','entregada')`) como:
  - producto directo (`venta_detalle.es_combo = 0`),
  - componente de combo de catálogo (`venta_detalle.combo_id` → `combo_detalle`),
  - componente de combo personalizado (`venta_detalle.combo_productos` JSON, vía `JSON_TABLE`).
- Fecha: se usa `ventas.fecha_entrega`; el día local se obtiene con desfase fijo de 5 h (`DATE_SUB(..., INTERVAL 5 HOUR)`), igual que las demás métricas.
- `dias_sin_venta = DATEDIFF(hoy Colombia, última fecha local con movimiento)`. Solo se listan los que cumplen `dias_sin_venta >= dias`, ordenados de mayor a menor.
- Nunca vendido: `ultima_venta = null`, `nunca_vendido = true` y los días se cuentan desde `productos.created_at`; si se creó dentro del periodo, no aparece.
- Respuesta: `{dias, desde, hasta, limite, total, productos:[{id, nombre, dias_sin_venta, ultima_venta, nunca_vendido, stock_bandejas, unidades_sueltas, stock_unidades}]}`. `total` cuenta todos los que cumplen, no solo los `limite` devueltos.
- `swagger.json` actualizado. Sin migración SQL. `JSON_TABLE` requiere MySQL 8.x (el proyecto corre sobre MySQL 8 en Clever Cloud).

---

## 13. Dirección por pedido editable desde el modal de venta (2026-12-07)

Contexto: la dirección del pedido (`ventas.direccion_entrega`) ya se capturaba al **crear** la venta y cocina la prioriza sobre la del cliente, pero el modal de **editar venta** no tenía campo para cambiarla.

### Contrato
`PUT /ventas/<id>/detalle` (el mismo que usa el modal de editar venta) ahora acepta `direccion_entrega` **opcional**:
- **ausente** → conserva la dirección actual de la venta (compatibilidad con el frontend viejo).
- **string** → se hace `strip`, máximo 255 caracteres.
- `""` o `null` → se guarda `NULL`; cocina vuelve a mostrar la dirección registrada del cliente.
- Si el valor no es texto (número, booleano, etc.) → **400** `{"mensaje": "direccion_entrega debe ser texto"}`.

### Reglas
- Solo se escribe `ventas.direccion_entrega` de **esa venta**; **no** se toca `clientes.direccion`.
- No se aplica la regla del `POST /ventas` que copia la dirección al cliente cuando este no tenía (esa regla es solo para la primera dirección al crear).
- El cambio va dentro de la misma transacción y validaciones existentes de `actualizar_detalle_venta` (venta debe existir y estar `pendiente`, `SELECT ... FOR UPDATE`, `cursor_ctx`, `commit`).
- `GET /ventas/<id>/detalle` ya devolvía `direccion_entrega`; cocina ya hace `COALESCE(NULLIF(TRIM(v.direccion_entrega), ''), c.direccion)`.

### Archivos
- `controllers/venta_controller.py` → `cntActualizarDetalle` valida y normaliza el campo.
- `services/ventas_services.py` → `actualizar_detalle_venta(id, nuevo_detalle, valor_domicilio=None, direccion_entrega=None, actualizar_direccion=False)`.
- `swagger.json` → campo documentado en el body del `PUT`.
- **Sin cambios de esquema ni migración SQL** (la columna ya existe en producción y en la BD de prueba).

---

## 14. Reprogramar un pedido ya marcado "Entregado" en cocina (2026-12-11)

Caso real: cocina marcó "Entregar" un pedido de las 8 a.m.; el domiciliario lo llevó y el cliente dijo que era para las 2 p.m. El admin editó la hora de la venta (sin confirmar la entrega), pero el pedido **no volvió a aparecer** en el panel: el panel solo lista `estado='pendiente' AND entregada_cocina_at IS NULL`, y nada limpiaba esa marca. Se "resolvió" anulando la venta, lo que pierde la venta original y obliga a re-registrar abonos (riesgo de descuadre en el corte).

### Regla
- En `actualizar_venta` (`PUT /ventas/<id>`), si el estado final es `pendiente` y la `fecha_entrega` **cambia**, se ponen `entregada_cocina_at = NULL` y `entregada_cocina_por = NULL` (UPDATE condicional antes del UPDATE principal, comparando con `<=>` contra la fecha vieja).
- Si la fecha no cambia, o el admin confirma `entregada`, la marca se conserva.
- Sin cambios de esquema ni de contrato del endpoint.

---

## 15. Búsqueda en el listado de combos (2026-12-11)

`GET /combos/` estaba paginado (`page`, `per_page`), pero no tenía búsqueda ni `ORDER BY`. El frontend pedía solo la página 1 (`per_page` 15 en gestión de combos y 50 en los modales de venta) y filtraba por nombre en el navegador, así que un combo fuera de esa primera página nunca aparecía, ni siquiera buscándolo.

### Contrato actual
- Params: `page` (≥ 1, def. 1), `per_page` (1–200, def. 10) y `q` (opcional, máx. 100 caracteres). `q` filtra por `nombre LIKE %q%` **antes** de paginar.
- Respuesta: `{items, total, page, per_page, total_paginas}`. `total` cuenta solo los combos activos que coinciden con `q`. Los `items` no cambian de forma.
- `ORDER BY id ASC`, que hace estable la paginación.
- Los valores fuera de rango responden 400 con `mensaje`. Antes, `page=0` provocaba un 500 por OFFSET negativo.
- Sin cambios de esquema. Falta adaptar el frontend: búsqueda contra el servidor y paginación real en `combosmanager.jsx` y en `cargarCombos` de `useNuevaVentaStore.js`.

---

## 16. Productos asignados a cada empleado de producción (2026-12-11)

Pedido del cliente: cada empleado hace productos distintos. En el panel de producción no debería tener que buscar entre todos los productos, pero sí debe poder elegir otros si ese día hace algo diferente.

### Regla
- El admin asigna los productos al crear o editar el empleado (`producto_ids` en `POST /empleados/` y `PUT /empleados/<id>`). En el PUT, si no viene `producto_ids` no se toca nada; si viene una lista (incluso vacía), reemplaza las asignaciones.
- `GET /produccion-empleados/productos?empleado_id=N` devuelve **todos** los productos activos con `asignado: true/false`, con los asignados primero. El panel muestra los asignados y deja "ver otros productos". Si el empleado no tiene asignaciones, todos salen `asignado: false` y el panel muestra todos.
- La asignación **no restringe** el registro: `POST /produccion-empleados/` sigue aceptando cualquier producto activo.
- Un producto desactivado no se muestra (ni en el panel ni en `GET /empleados/`) y no se puede asignar (400). Su asignación se conserva oculta: al reemplazar solo se borran las de productos activos, así que reaparece si el producto se reactiva.
- Empleado inexistente o inactivo en `empleado_id` → 404. Sin `empleado_id`, el endpoint responde igual que antes (más el campo `asignado: false`).

### Esquema
- Tabla nueva `empleado_productos (empleado_id, producto_id, created_at)`, con PK compuesta y FKs a `empleados`/`productos`. Script: `migracion_empleado_productos.sql`; se corre a mano en prueba y luego en producción, **antes** de desplegar el backend.
- Las asignaciones de empleados no se registran en `auditoria` (el CRUD de empleados nunca lo hizo).

---

## 17. Mover una venta al próximo corte desde el modal de editar venta (2026-12-20)

La venta se puede crear en el corte abierto o en el próximo corte (`POST /ventas` recibe `corte_id`), pero el modal de editar venta no permitía cambiarlo después. Ahora `PUT /ventas/<id>/detalle` acepta `corte_id` **opcional** (el mismo endpoint que usa `EditarVentaModal`).

### Contrato
- **ausente** o igual al corte actual → conserva el corte (compatibilidad con el frontend actual).
- entero > 0 distinto → mueve la venta **solo del corte abierto al corte futuro (próximo corte)**.
  - `corte_id` no entero o ≤ 0 → **400** `{"mensaje": "corte_id debe ser un entero mayor a 0"}`.
  - corte inexistente → **404**.
  - venta que no está en el corte abierto, o corte destino que no está `futuro` → **400**.
  - inconsistencia entre `SUM(abonos)`/`movimientos_caja` y `total_abonado` → **400** y no cambia nada.
- `GET /ventas/<id>/detalle` ya devuelve `corte_id` para precargar el selector. El input visual del modal vive en el repositorio del frontend.

### Reglas del traspaso (mismas que `fix_mover_ventas_a_corte_futuro.sql`)
- Todo ocurre en la misma transacción de `actualizar_detalle_venta` (`FOR UPDATE` sobre la venta y el corte futuro).
- Valida que los movimientos de caja de sus abonos estén en el corte abierto y que su neto cuadre con `total_abonado`.
- Borra los `movimientos_caja` de los abonos de esa venta en el corte abierto (conceptos `abono`/`venta` y ajustes de corrección/eliminación de sus abonos).
- Suma `total_abonado` a `cortes.saldo_inicial` del corte futuro y actualiza `ventas.corte_id`.
- No toca `abonos.corte_id` (el dinero entró en el corte abierto, y `transferencia_adelantada` depende de ello), ni las compras de domicilio, ni el inventario.
- Registra en `auditoria` (usuario del token) con corte anterior, movimientos eliminados y monto sumado al saldo inicial.
- Una vez en el corte futuro no se puede devolver al abierto por este endpoint.

### Archivos
- `controllers/venta_controller.py` → `cntActualizarDetalle` valida `corte_id` (entero > 0; 404 si no existe) y pasa `usuario_id = g.usuario["id"]`.
- `services/ventas_services.py` → `actualizar_detalle_venta(..., corte_id=None, usuario_id=None)`.
- `swagger.json` actualizado.
- **Sin cambios de esquema ni migración SQL.**

---

## 18. `domicilios_cobrados` del balance atribuido al corte de la venta (2026-12-20)

Pedido del cliente: si un cliente paga el domicilio de una venta del próximo corte durante el corte abierto actual, ese cobro debe aparecer en `DOMICILIOS COBRADOS` al abrirse el corte de la venta (no quedarse en el corte donde entró el dinero).

- **Cambio:** en `services/cortes_services.py` → `balance_corte_actual()`, la consulta de `domicilios_cobrados` ahora filtra `v.corte_id = %s` (corte de la venta) en vez de `a.corte_id = %s` (corte del abono). Sigue exigiendo `a.es_domicilio = 1` y `v.estado IN ('pendiente', 'entregada')`.
- **Efecto:** al abrir el corte #13, los domicilios cobrados durante el #12 para ventas del #13 ya aparecen en `DOMICILIOS COBRADOS` del #13; en el #12 dejan de mostrarse. El dinero ya estaba en el `saldo_inicial` del #13 por el trigger de abonos, así que la caja no cambia; solo cambia la atribución del indicador.
- **Sin cambios en lo demás (decisión confirmada):** `domicilios_pagados` y `compras_domicilios` siguen siendo las compras `categoria='domicilio'` con `compras.corte_id = corte actual` (lo efectivamente pagado en el corte). `diferencia_domicilios = domicilios_cobrados - domicilios_pagados` puede salir negativa en un corte cuando se paga un domicilio cuyo cobro se atribuyó a otro corte.
- **Archivos:** `services/cortes_services.py`, `swagger.json` (descripción de `domicilios_cobrados`), `ESTRUCTURA_PROYECTO.md` y `diagnostico1.md`. Sin cambios de esquema ni migración SQL.

---

## 19. Pago al domiciliario obligatorio antes de marcar una venta como "entregada" (2026-12-21)

### Regla
- Una venta con `valor_domicilio > 0` **no puede pasar a `estado = 'entregada'`** hasta que el pago AL DOMICILIARIO esté completo: `SUM(compras.total)` con `categoria = 'domicilio'`, `eliminada = 0` y `venta_id` de esa venta debe ser `>= ventas.valor_domicilio`.
- Se aplica solo al paso `pendiente → entregada`; las ventas sin domicilio (`valor_domicilio = 0`) no se ven afectadas. El pago parcial no desbloquea (misma definición de "pagado" que `domicilio_compra_completa`).
- `PUT /ventas/<id>` responde **400** `{"mensaje": "No se puede marcar como entregada: falta pagar al domiciliario (pagado $X de $Y)"}` y no ejecuta ningún UPDATE ni descuenta inventario.

### Implementación
- `services/ventas_services.py`: clase `VentaNoEntregable`; `actualizar_venta` lee `estado, valor_domicilio` y valida con un `SELECT COALESCE(SUM(total), 0) FROM compras WHERE venta_id = %s AND categoria = 'domicilio' AND eliminada = 0` dentro de la misma transacción, antes de cualquier UPDATE.
- `controllers/venta_controller.py`: `cntActualizar` captura `VentaNoEntregable` → 400 con `mensaje`.
- `services/pedidos_cocina_service.py` → `entregadas_en_cocina_por_confirmar` agrega `valor_domicilio`, `domicilio_pagado_compra`, `domicilio_pendiente_compra` y `domicilio_compra_completa` (aditivo) para que el aviso "por confirmar" sepa si ya se puede confirmar la entrega.
- Frontend (repositorio `SNACK_FLOW`): botón `Motorbike` "Pagar domiciliario" dentro de la sección violeta **Domicilio → Pago al domiciliario** del modal detalle venta; `Entregar` deshabilitado con aviso mientras el pago esté incompleto; el modal de confirmación de entrega (abierto desde la tabla, el aviso por confirmar o el detalle) bloquea "Sí, entregar" y ofrece "Pagar domiciliario". `ModalCompra` acepta `zIndex` para abrirse sobre el detalle (`z-[70]`).
- `swagger.json`: contrato de `PUT /ventas/{id}` y campos nuevos de `GET /pedidos-cocina/por-confirmar`.
- **Sin cambios de esquema ni migración SQL.**

---

## 20. Filtro por proveedor en el listado de compras (2026-12-22)

### Problema
El filtro de **Proveedor** de `Compras.jsx` se aplicaba en el cliente sobre la página ya paginada (`compras.filter(...)`), así que el backend no lo conocía: `total`/`total_paginas` seguían contando todas las compras y el usuario debía recorrer páginas vacías hasta encontrar las del proveedor.

### Cambio
- `GET /compras/` acepta `proveedor_id` opcional (entero > 0). Se valida en `compra_controller.cntListadoCompra` (400 con `mensaje` si no es entero o es ≤ 0).
- `compra_services.listado_compra` agrega `AND c.proveedor_id = %s` al `COUNT` y al `SELECT` paginado. El `resumen` global del corte no cambia (sigue sin depender de `q`, `categoria`, `proveedor_id` ni página).
- Frontend (`SNACK_FLOW`): `getCompras` envía `proveedor_id`; `useComprasStore` guarda `proveedorFiltro` y lo conserva en las recargas; `Compras.jsx` filtra en servidor y elimina el `filter` local.
- `swagger.json` actualizado con el nuevo query param.
- **Sin cambios de esquema ni migración SQL.**

---

## 21. Venta con recogida en el local (`ventas.recoge_en_local`, 2026-12-30, rama `cambio_recoge_local`)

### Cambio
- **Esquema:** `ventas.recoge_en_local TINYINT(1) NOT NULL DEFAULT 0` (1 = el cliente pasa a buscar el pedido al local). Migración `migracion_ventas_recoge_en_local.sql` (idempotente, con rollback y comprobación); se corre **antes** de desplegar el backend.
- `POST /ventas/`: campo opcional `recoge_en_local` (booleano estricto, default `false`). Si es `true`: `direccion_entrega` se guarda `NULL` (no se aplica la regla que copia la dirección al cliente) y `valor_domicilio` debe ser `0` (si > 0 → 400). Se persiste en `registro()`.
- `GET /ventas/` (modelo `Ventas` y `to_dict`), `GET /ventas/<id>/detalle`, `GET /ventas/<id>` y `GET /pedidos-cocina/` devuelven `recoge_en_local` booleano (aditivo).
- `PUT /ventas/<id>/detalle`: sin cambios; no toca `recoge_en_local` (se conserva al editar).
- `swagger.json`: `recoge_en_local` en el body de `POST /ventas/` y en las respuestas de listado, detalle y `/pedidos-cocina/`.
- Frontend (`SNACK_FLOW`, rama `cambio_congelado`): dirección obligatoria precargada y editable en Nueva Venta, checkbox "El cliente pasa a buscar el pedido al local" (oculta/limpia domicilio), modal de confirmación de dirección/recogida antes de registrar, badge "Recoge en el local" en el panel de cocina y en el detalle de venta.

### Verificación
- `py_compile` de los archivos tocados, `json.load` de `swagger.json` y build del frontend. Falta probar contra la BD de prueba (correr la migración primero).

---

## 22. Observación editable desde cocina (2026-12-31, rama `feature/obser_cocina`)

- **Nuevo endpoint:** `PUT /pedidos-cocina/<id>/observacion` con `@token_requerido_cocina` + `@rol_requerido(["cocina","admin"])`. Body `{"observacion": texto | null}`; `observacion` es obligatorio en el body (400 si falta o no es texto/null), se hace `strip()` y vacío/espacios se guarda como `NULL`. Solo ventas `pendiente` y no eliminadas (404 si no existe, 400 si no está pendiente). Responde 200 `{"mensaje": "Observación actualizada", "datos": {"id", "observacion"}}`. Actualiza `ventas.observacion`; no toca estado, inventario ni auditoría.
- **`GET /pedidos-cocina/por-confirmar`:** agrega `observacion` a cada ítem (aditivo) para el aviso del admin.
- **`GET /ventas/<id>/detalle`:** agrega `observacion` (aditivo) desde `obtener_venta_detalle` (columna extra al final del SELECT, `venta[14]`).
- **Archivos:** `routes/pedidos_cocina_routes.py`, `controllers/pedidos_cocina_controller.py` (`cntActualizarObservacionPedido`), `services/pedidos_cocina_service.py` (`actualizar_observacion_cocina`, `entregadas_en_cocina_por_confirmar`), `services/ventas_services.py` (`obtener_venta_detalle`), `swagger.json`.
- **Frontend (rama `feature/obser_panel`):** panel de cocina con observación editable en tarjeta y modal; modal "por confirmar" con búsqueda (incluye observación) y observación por fila; detalle de venta muestra observación.
- **Sin cambios de esquema ni migración SQL.** Verificación: `py_compile`, `json.load` de `swagger.json` y build del frontend. Falta probar contra la BD de prueba.
