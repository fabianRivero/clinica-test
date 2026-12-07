# Verify report: suite de tests backend en verde

Branch: `fix/test-suite-baseline`
Base: `main` (`c9b3b29`)

## Entorno

El repo no versiona `.env` (está gitignored) y `config/settings.py` lee
`DJANGO_SECRET_KEY` **sin default**. Sin esa variable, cada test con
sesión muere con `ImproperlyConfigured: The SECRET_KEY setting must not be
empty.` y la suite reporta ~620 fallos en vez de 58.

Variables exportadas por el runner:

```
DJANGO_SETTINGS_MODULE=config.settings
DJANGO_USE_LOCAL_DB=1
DJANGO_SECRET_KEY=<valor de test>
DJANGO_DEBUG=1
BIOMETRIC_SUSPENDED=0
```

`BIOMETRIC_SUSPENDED=0` es obligatorio: python-dotenv **no** sobreescribe
variables que ya existen en el entorno, así que el `.env` local (que lo
pone en `1` para apagar el lector) se filtraría a la suite y sumaría ~40
fallos fantasma en el módulo biométrico.

Runner (WSL — el backend no arranca en Windows: `backups/services.py`
importa `fcntl`, POSIX-only):

```
wsl -e bash /mnt/c/Users/Desktop/AppData/Local/Temp/opencode/clinica-test.sh [args]
```

## Baseline (`main`)

```
57 failed, 984 passed, 3 skipped, 1 error, 16 subtests passed in 227.41s
```

## Resultado de la rama

```
1070 passed, 3 skipped, 729 warnings, 16 subtests passed in 242.60s
```

**0 fallos, 0 errores.** 86 tests recuperados respecto del baseline.

## Commits

| Commit | Alcance | Tests |
|---|---|---|
| `b2f7dc1` | Fixtures contra el schema actual | +40 |
| `94a5f09` | Bug latente en la acción DRF `confirmar-biometria` | 1 endpoint, 3 defectos |
| `3f4c7b7` | Contratos que se movieron + guard CRLF | +17 |

## Verificación por commit

```
wsl -e bash .../clinica-test.sh tests/test_appointment_confirmation_flows.py
  → 11 passed

wsl -e bash .../clinica-test.sh tests/test_branch_logic.py
  → 3 passed

wsl -e bash .../clinica-test.sh tests/test_branch_management_phase1.py tests/test_branch_management_phase2.py
  → 16 passed

wsl -e bash .../clinica-test.sh tests/test_clinic_business_logic.py
  → 6 passed

wsl -e bash .../clinica-test.sh config/tests/test_admin_reports.py
  → 19 passed

wsl -e bash .../clinica-test.sh tests/test_quota_status_rules.py
  → 4 passed

wsl -e bash .../clinica-test.sh tests/test_medical_prefill.py tests/test_profile_update.py
  → 13 passed

wsl -e bash .../clinica-test.sh tests/test_appointment_notes.py
  → 7 passed

wsl -e bash .../clinica-test.sh accounts/tests/test_seed_pdf_baseline.py
  → 8 passed

wsl -e bash .../clinica-test.sh accounts/tests/test_reset_pdf_baseline.py
  → 21 passed
```

## El guard de "archivos siblings" sigue detectando ediciones

El test se reescribió para comparar contenido contra el blob de HEAD en
vez de pedirle el estado a git (que reportaba archivos intactos como
modificados por los finales de línea). Comprobación deliberada:

```
# se añade una línea a env_guard.py
→ FAILED  Sibling files were modified: ['backend/accounts/management/_baselines/env_guard.py']
# se restaura el archivo
→ git status limpio, el test pasa
```

## No verificado

- **Suite e2e de Playwright**: no corre en Windows por dos problemas
  preexistentes del harness (`global-setup.ts` no puede lanzar el script
  bash con una ruta Windows; y `reset_test_db_local.sh` falla en
  `seed_branch_test_scenarios`). No se tocó ninguno de los dos.
- **Los hallazgos de producto** listados en `findings.md` (agenda del
  dashboard, scopeo por sucursal del listado de prospectos, ruta legacy
  biométrica) quedan sin resolver: son decisiones de producto, no de tests.
