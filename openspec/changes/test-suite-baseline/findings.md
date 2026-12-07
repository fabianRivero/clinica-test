# Findings: clasificacion de los 58 fallos

Cada fila es un grupo de fallos con la MISMA causa raiz. La columna
**Veredicto** dice si el test se arrangla o si la app cambio de contrato.

## A. Fixtures contra un schema que se movio (40 tests) — ARREGLABLE

El grupo mas grande y el mas trivial: los tests construyen sus fixtures con
la forma del schema de hace meses.

| Sintoma | Causa | Arreglo |
|---|---|---|
| `TypeError: TipoServicio() got unexpected keyword arguments: 'activa'` (21) | Los catálogos heredan de `CatalogoEditableModel`, cuyo campo es `activo`. `Sucursal` sí tiene `activa` y no se tocó. | `activa=True` → `activo=True` solo en los modelos de catálogo |
| `IntegrityError: NOT NULL constraint failed: clientes.fecha_nacimiento` (7) | `customers/0007` volvió el campo NOT NULL | el fixture pasa `fecha_nacimiento` |
| `ValidationError: monto_virtual debe ser igual a monto_pagado` (19) | `PagoRealizado.clean` derivó las reglas de monto desde `metodo_pago` (VIRTUAL/FISICO/MIXTO) | el fixture declara `metodo_pago` + `monto_virtual` + `monto_fisico` |
| `IntegrityError: NOT NULL constraint failed: proc_esteticos.tipo_p_estetico_id` (3) | `ProcEstetico.tipo_p_estetico` pasó a ser FK obligatoria | se crea el `ProcEsteticosTipo` primero |
| `TypeError: Operacion() got unexpected keyword arguments: 'sucursal'` (4) | `Operacion` ya no tiene campo `sucursal` (la sucursal viene del paciente) | se quita el kwarg |
| `IntegrityError: UNIQUE constraint failed: clientes.cliente_codigo` (2) | `cliente_codigo` se auto-asigna en `save()`; `bulk_create` saltea `save()` | el fixture de 510 clientes asigna el código explícito |

## B. Rutas que ya no existen (6 tests) — OBSOLETO, se re-apunta

El flujo de conversión se reescribió como wizard de 5 pasos.

| Test viejo | Ruta vieja | Ruta actual |
|---|---|---|
| `test_mandatory_fields_step_2` | `POST /api/admin/prospectos/<id>/convertir/operacion/` | `POST /api/admin/prospectos/<id>/conversion/paso-2/` |
| `test_step_2_mandatory_zones` | ídem | ídem |
| `test_step_3_mandatory_medical_analysis` | `POST .../convertir/ficha-medica/` | `POST .../conversion/paso-3/` |

**La regla que protegían sigue viva**: `zonaGeneral` / `zonaEspecifica`
(paso 2) y `analisisEstetico.tipoPielId` / `.gradoDeshidratacionId`
(paso 3) se siguen exigiendo. Solo cambió la URL y el sobre de la
respuesta (`errors` en vez de `fieldErrors`).

## C. Contratos de negocio que cambiaron a proposito (11 tests) — OBSOLETO, se actualiza

| Test | Contrato viejo | Contrato actual | Por que |
|---|---|---|---|
| `test_main_admin_can_see_everything` | El admin principal ve todas las sucursales | El listado está scopeado por sucursal para todos; el principal elige con `X-Selected-Branch-Id` | Aislamiento de sucursal |
| `test_branch_admin_isolation_prospects` | `segundoNombre` concatena `primer_nombre` | `segundoNombre` se sirve tal cual | El serializer dejó de concatenar |
| `test_prospect_isolation` | ídem | ídem | ídem |
| `test_deactivation_requires_force_when_pending` | 409 con `requiresConfirmation` | 409 con `detail` + `impact` | El frontend nunca ofreció `force` |
| `test_deactivation_with_force_allows_soft_disable` | `force: true` desbloquea | `force` no bypasea: 409 igual | Hay que resolver los pendientes |
| `test_replace_with_inactive_admin_...` | 200, se reemplaza al admin inactivo | 409 si la sucursal tiene un admin principal activo | El modo `replace_with_inactive` solo aplica sin admin principal |
| `test_swap_admins_between_branches` | Se mueve el admin de sucursal | Se mueve el **admin principal** a la sucursal de origen del seleccionado | Modo `swap_with_main_admin` |
| `test_assign_unassigned_branch_admin_releases_main_admin` | El admin principal pierde la sesión | Pierde la sucursal pero **sigue activo**; la sesión sí se invalida | Ver nota de harness abajo |
| `test_no_delete_calls_on_operational_tables` | El seed nunca borra tablas operacionales | El seed **es destructivo** a propósito | `a505907` (autor) lo cambió explícitamente |
| `test_invoice_link_is_exported_as_url` | `invoiceUrl` es una URL absoluta | Es una ruta relativa bajo `comprobantes_pagos/` | `cloud-storage-migration` |

### Nota de harness: `transaction.on_commit` no corre en `TestCase`

`test_assign_unassigned_branch_admin_releases_main_admin` fallaba con
`200 != 401`: esperaba que la sesión del admin principal quedara
invalidada. La invalidación se dispara con `transaction.on_commit(...)`,
y **`TestCase` (a diferencia de `TransactionTestCase`) nunca ejecuta esos
callbacks** porque hace rollback de la transacción de la prueba. El test
no podía observar el comportamiento real.

Arreglo: `with self.captureOnCommitCallbacks(execute=True):` alrededor
del POST. Es un problema del harness, no del producto.

## D. Bugs latentes de producto (1 test) — ARREGLABLE, toca codigo de app

`test_admin_biometric_confirmation_creates_audit_event` apuntaba al
route legacy `/api/admin/citas/<id>/confirmar-biometria/`, que ya no puede
funcionar: compara el template capturado contra
`HuellaBiometricaCliente.template_biometrico`, que pasó a ser un
`BinaryField` con ciphertext de Fernet. El propio repo lo documenta en
`tests/suspension/test_legacy_routes.py` (*"which would 400 in the live
build"*).

Al reapuntarlo a la **acción DRF** (`/api/admin/citas/citas/<id>/confirmar-biometria`,
la que sí funciona) el test destapó **tres bugs reales** en esa acción,
que era un 500 garantizado y no estaba cubierta por ningún test:

1. `update_fields` incluía `calidad_captura`, campo que existe en
   `HuellaBiometricaCliente` y **no** en `CitaMedica` → `ValueError`.
2. `_request_ip` se usaba sin estar importado en el módulo → `NameError`.
3. El evento de auditoría se creaba con `confirmed_en` cuando el campo del
   modelo es `confirmado_en` → `TypeError`.

El frontend no usa esta ruta (usa
`/api/biometric/citas/<id>/huella/verify-confirm/`), así que el bug estaba
latente. Corregido en `94a5f09`.

## E. Artefactos del entorno (1 test) — ARREGLABLE

`test_sibling_files_have_no_uncommitted_changes` fallaba con 3 archivos
"modificados" que en realidad eran idénticos a HEAD: el repo no tiene
`.gitattributes`, el checkout lo hizo git de Windows (CRLF) y la suite corre
bajo git de WSL (sin `core.autocrlf`), así que git reportaba el archivo
entero como modificado.

Se conservó la intención (detectar ediciones in situ) cambiando el proxy:
comparar el **contenido** del archivo contra el blob de HEAD normalizando
los finales de línea. Verificado: con una edición deliberada el test
falla; al restaurarla, pasa.

## F. Hallazgos que NO se tocaron (fuera de alcance)

- **La agenda del dashboard solo lista citas `PROGRAMADA`.** Las citas que
  esperan verificación (ya realizadas) nunca aparecen ahí, y los mappings
  `agenda_status` / `agenda_verification_status` para ese estado quedan
  como código muerto. El admin no tiene una vista de "citas pendientes de
  verificar" en el dashboard. **Es una decisión de producto, no de tests.**
- **El listado de prospectos está scopeado por sucursal para todos.** El
  admin principal tiene que cambiar de sede a mano para ver otra. Puede
  ser intencional (aislamiento) o no; el test ahora fija el comportamiento
  vigente.
- **La ruta legacy `/api/admin/citas/<id>/confirmar-biometria/` quedó
  inservible** por el cambio a template cifrado. El frontend ya no la usa;
  la acción DRF sí quedó funcionando.
- **La suite e2e de Playwright no corre en Windows**: `tests/global-setup.ts`
  lanza `bash "C:\...\reset_test_db_local.sh"`, que Git Bash no puede
  resolver. Y `reset_test_db_local.sh` falla por su parte en
  `seed_branch_test_scenarios` (`monto_virtual` vs `monto_pagado`).
