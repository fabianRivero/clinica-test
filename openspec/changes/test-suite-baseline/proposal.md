# Proposal: Recuperar la suite de tests backend

## Why

La suite backend estaba **roja desde antes de la feature del link de
verificación**: `main` fallaba con **57 tests + 1 error** repartidos en 11
archivos. Con ese ruido, cualquier cambio nuevo entra a ciegas — un test
que falla puede ser un bug recién introducido o ruido viejo, y no hay forma
de distinguirlos sin invertir una hora por test.

Este change clasifica cada fallo (arreglable vs. obsoleto), lo lleva al
contrato vigente y deja la suite en verde para que la señal vuelva a
servir.

## Alcance

- **Sí**: tests backend fixtures y assertions que quedaron atrás.
- **No**: cambios de comportamiento de producto, salvo los bugs latentes que
  los tests destaparon (ver `findings.md`, grupo D).
- **No**: la suite e2e de Playwright, que no corre en Windows por un problema
  del harness (documentado, no tocado).

## Resultado

| | main | esta rama |
|---|---|---|
| passed | 984 | **1070** |
| failed | 57 | **0** |
| error | 1 | **0** |
| skipped | 3 | 3 |

86 tests recuperados; 58 fallos eliminados; 2 tests nuevos (el 409 del
cambio de admin y la rama de reject del link de verificación ya contaban).

## Grupos de trabajo

1. **Fixtures contra el schema actual** (`b2f7dc1`) — 40 tests.
2. **Bug latente en la acción DRF de confirmación biométrica**
   (`94a5f09`) — 1 endpoint, 3 defectos.
3. **Contratos que se movieron** (`3f4c7b7`) — 17 tests.

## Rollback

- Cada commit es independiente y revertible por separado.
- `b2f7dc1` y `3f4c7b7` solo tocan tests; `94a5f09` toca una acción DRF.
