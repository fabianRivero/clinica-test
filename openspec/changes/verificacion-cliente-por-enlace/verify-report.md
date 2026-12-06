# Verify report: Verificación de cita por enlace

Branch: `feature/verificacion-cliente-por-enlace`
Base: `main` (`eddd946`)

## Environment

The repository ships no `.env` (it is gitignored) and `config.settings`
reads `DJANGO_SECRET_KEY` from the environment **without a default**. A
missing key makes every session-based test fail, which is why an
un-bootstrapped checkout reports ~620 failures instead of the real baseline.
The test environment used here exports:

```
DJANGO_SETTINGS_MODULE=config.settings
DJANGO_USE_LOCAL_DB=1
DJANGO_SECRET_KEY=<test-only value>
DJANGO_DEBUG=1
```

Runner (WSL, Python 3.14.4, Django 5.2.8, pytest 9.2.0):

```
wsl -e bash /mnt/c/Users/Desktop/AppData/Local/Temp/opencode/clinica-test.sh [pytest args]
```

The backend suite cannot run natively on Windows: `backend/backups/services.py`
imports POSIX-only `fcntl`, so the Django app fails to import
(`ModuleNotFoundError: No module named 'fcntl'`). WSL is mandatory.

## Baseline (pristine `main` worktree)

Command:

```
wsl -e bash /mnt/c/Users/Desktop/AppData/Local/Temp/opencode/clinica-full-baseline.sh
```

Observed result:

```
57 failed, 984 passed, 3 skipped, 1 error, 16 subtests passed in 227.41s
```

The 57 failures + 1 error are **pre-existing** and spread over 11 unrelated
files (operation price plan, quota status rules, secciones de ficha,
profile update, operation suspension, operation observations/photos,
biometric migration rollback, appointment notes collection error). None of
them touch the verification flow.

## RED (before the implementation existed)

The new test module was copied into the pristine `main` worktree and run
there:

```
wsl -e bash .../clinica-test-baseline.sh tests/test_appointment_verification_link.py -q --tb=line
```

Observed result:

```
ImportError: cannot import name 'EnlaceVerificacionCita' from 'operations.models'
ERROR tests/test_appointment_verification_link.py
```

The feature does not exist on `main` — the tests cannot even be collected.

## GREEN (focused tests)

```
wsl -e bash .../clinica-test.sh tests/test_appointment_verification_link.py -q --tb=short
```

Observed result:

```
27 passed, 31 warnings in 16.63s
```

## Regression check (full suite on the branch)

```
wsl -e bash .../clinica-full-branch.sh
```

Observed result:

```
58 failed, 1010 passed, 3 skipped, 1 error, 16 subtests passed in 238.94s
```

Delta vs baseline: **+26 passed** (the new module) and **+1 failed**.
Diffing the two failure lists isolates that single extra failure:

```
accounts/tests/test_reset_pdf_baseline.py::SiblingNonModificationTests::test_sibling_files_have_no_uncommitted_changes
```

It is **not** a regression:

- the test shells out to `git status --porcelain` on three sibling files;
- the repo has no `.gitattributes`, and the working tree was checked out by
  Windows git (CRLF) while the suite runs under WSL git (no
  `core.autocrlf`), so git reports the whole file as modified;
- the three files are **byte-identical to `HEAD`** once CRLF is normalised
  (`git diff --ignore-cr-at-eol` is empty and the md5 of the CRLF-stripped
  file equals the md5 of the blob);
- on `main` the same test only *passed* because git could not run at all in
  that worktree from WSL (the worktree `.git` file holds a Windows path),
  so the assertion was satisfied by an empty stdout — a false pass.

**Net result: zero real regressions; the branch adds 27 passing tests.**

## Frontend

| Check | Command | Observed |
|---|---|---|
| Type check | `npx tsc -b --pretty false` | clean, no output |
| Lint | `npm run lint` | 135 problems (115 errors, 20 warnings) — **identical to the `main` baseline**, no new error |
| E2E (new spec) | `npx playwright test tests/e2e/verification-link.spec.ts` | `5 passed (5.0s)` |
| E2E (regression subset) | `npx playwright test tests/e2e/admin-cobrar-cita.spec.ts tests/e2e/admin-operation-closure.spec.ts tests/e2e/admin-prospect-origen.spec.ts` | 7 passed, 8 failed — all 8 failures are pre-existing rot (see below) |

### Lint baseline

`npm run lint` is **already red on `main`** (115 errors / 20 warnings, mostly
`@typescript-eslint/no-explicit-any` in `tests/e2e/*`). The branch reports the
exact same counts: the four new frontend modules
(`VerificationLinkPage.tsx`, `VerificationLinkModal.tsx`,
`publicVerification.ts`, `utils/verificationLink.ts`) lint clean.

### Pre-existing e2e failures (not caused by this change)

| Spec | Why it fails | Evidence |
|---|---|---|
| `admin-operation-closure.spec.ts` (4) | logs in with `admin.closure`, a user the seed never creates | the seeded users are `admin.demo`, `admin.general`, `admin.norte`, `admin.sur`, `diego.tatuajes`, `lucia.laser`, `paciente.demo`, `paciente.inactivo`, `rafael.consulta`, `sofia.manchas` |
| `admin-prospect-origen.spec.ts` (4) | waits for `data-testid="prospect-create-submit"`, an id that no longer exists in the app | `grep prospect-create src/**/*.tsx` returns nothing; the id only appears in the spec file |

Neither spec was touched by this change, and neither failure mode involves
the verification-link code path.

### E2E harness caveats (pre-existing)

- `tests/global-setup.ts` calls `bash "C:\...\backend\scripts\reset_test_db_local.sh"`,
  which Git Bash cannot launch with a Windows path, so the **whole** Playwright
  suite aborts before running on Windows. The runs above used a temporary
  config that skips the global setup (the new spec mocks the whole network,
  so it needs no seeded DB); that file was deleted after the run.
- `backend/scripts/reset_test_db_local.sh` also fails on its own:
  `seed_branch_test_scenarios` raises
  `ValidationError: {'monto_virtual': ['monto_virtual debe ser igual a monto_pagado para pagos virtuales.']}`.
  The repo already documents this in `playwright.realbackend.config.ts`.
- Port 5173 was occupied by an unrelated project (`C:\proyectos\final`); the
  frontend under test ran on 5175 with the API proxied to the Django dev
  server on 8010.

## Extra: fix del seed local (commit `43aba48`)

`backend/scripts/reset_test_db_local.sh` fallaba en `seed_branch_test_scenarios`
con `ValidationError: {'monto_virtual': ['monto_virtual debe ser igual a
monto_pagado para pagos virtuales.']}`: el comando creaba el `PagoRealizado`
sin el desglose de montos que `PagoRealizado.clean()` exige. Como el reset
aborta ahí, el entorno local se quedaba **sin operaciones ni citas** y no
había nada con qué probar la feature.

El commit declara `metodo_pago` / `monto_virtual` / `monto_fisico`
explícitamente. Verificado: el reset completa y carga 6 operaciones con sus
citas; `accounts/` mantiene los mismos 2 fallos preexistentes.

## Not verified

- The link was exercised end-to-end through the browser against the real
  Django server (the public spec mocks the API). The API contract itself is
  covered by the 27 backend tests, which do hit the real Django stack.
- WhatsApp delivery is out of scope: the admin copies the link and sends it
  by hand.
