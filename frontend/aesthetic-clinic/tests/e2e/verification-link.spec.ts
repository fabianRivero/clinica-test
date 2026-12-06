import { test, expect, type BrowserContext, type Page } from '@playwright/test';

/**
 * E2E coverage for the client verification link
 * (`verificacion-cliente-por-enlace`).
 *
 * Scope:
 *   - Public page `/verificacion/:token`: the client sees the minimal
 *     appointment detail and two actions (approve / reject). Approving
 *     flips the link to APROBADO and the page stops offering the actions.
 *     A link in a terminal state renders the explanation and no actions.
 *     An unknown token renders the "not found" block.
 *   - Admin modal: on `/cms/operaciones/:id`, a cita in
 *     `Realizada Pendiente de Verificación` shows the "Generar link de
 *     verificación" button; the modal generates the link and the copied
 *     URL points at `/verificacion/<token>` on the running origin.
 *
 * The whole spec mocks the network so it stays deterministic and does not
 * depend on the seeded DB (same approach as `admin-cobrar-cita`).
 */

const ADMIN_USER = 'admin.general';
const ADMIN_PASS = 'admin123456';

const OPERATION_ID = 42;
const CITA_ID = 101;
const TOKEN = 'tok3n-de-verificacion-abc';

type LinkState = 'PENDIENTE' | 'APROBADO' | 'RECHAZADO' | 'REVOCADO' | 'EXPIRADO';

type VerificationLink = {
  id: number;
  estado: LinkState;
  path: string;
  url: string;
  expiraEn: string | null;
  usadoEn: string | null;
  creadoEn: string | null;
  creadoPor: string;
  motivo: string;
};

const pendingLink: VerificationLink = {
  id: 7,
  estado: 'PENDIENTE',
  path: `/verificacion/${TOKEN}`,
  url: `http://localhost:5173/verificacion/${TOKEN}`,
  expiraEn: new Date(Date.now() + 7 * 24 * 3600 * 1000).toISOString(),
  usadoEn: null,
  creadoEn: new Date().toISOString(),
  creadoPor: ADMIN_USER,
  motivo: '',
};

const publicPayload = (estado: LinkState) => ({
  estado,
  expiraEn: pendingLink.expiraEn,
  cita: {
    codigo: `CIT-${String(CITA_ID).padStart(4, '0')}`,
    paciente: 'Maria',
    procedimiento: 'Laser facial',
    fechaHora: '30/09 10:00',
    sucursal: 'Sede Principal',
  },
  ...(estado === 'PENDIENTE' ? {} : { detail: 'Este enlace ya fue usado: la cita fue confirmada.' }),
});

const operationAppointment = {
  id: `CIT-${String(CITA_ID).padStart(4, '0')}`,
  rawId: CITA_ID,
  dateTime: '30/09 10:00',
  specialist: 'Dra. Test',
  status: 'Realizada Pendiente de Verificación',
  biometricStatus: 'Sin verificacion',
  canConfirmBiometric: false,
  canCancelFromVerification: true,
  canManage: false,
  hasRealTimeData: false,
  fotoAntesUrl: '',
  fotoDespuesUrl: '',
};

const operationDetail = {
  operation: {
    id: `OP-${String(OPERATION_ID).padStart(4, '0')}`,
    rawId: OPERATION_ID,
    patient: 'Paciente Demo',
    patientId: 7,
    availableAppointments: 3,
    procedure: 'Laser facial',
    serviceType: 'Estetico',
    procedureType: 'Laser',
    branch: 'Sede Principal',
    branchId: 1,
    sessions: '4 total | 0 confirmadas | 1 reservadas | 3 libres',
    nextAppointment: operationAppointment.dateTime,
    quotaStatus: 'Sin cuotas',
    status: 'En proceso',
    price: 'Bs 200.00',
    startDate: '01/09/2026',
    endDate: '',
    zonaGeneral: 'Rostro',
    zonaEspecifica: 'Mejilla',
    detallesOperacion: '',
    recomendaciones: '',
    medicalRecordDate: '01/09/2026',
    medicalRecordReason: '',
    medicalRecordNotes: '',
    documentPdfUrl: '',
    documentPdfName: '',
    hasBiometricEnrollment: false,
    appointments: [operationAppointment],
    quotas: [],
    fotosAntes: [],
    fotosDespues: [],
  },
};

/** Mocks the auth endpoints so the SPA boots as an admin. */
async function mockSession(context: BrowserContext) {
  const user = {
    id: 1,
    username: ADMIN_USER,
    fullName: 'Admin General',
    email: 'admin@demo.test',
    telefono: '',
    role: 'ADMINISTRADOR',
    dashboardPath: '/cms',
    isAdmin: true,
    isMainAdmin: true,
    isWorker: false,
    isClient: false,
    branchId: 1,
    branchName: 'Sede Principal',
    mustChangePassword: false,
  };

  // The session only exists AFTER the login POST. Returning a user from
  // `/api/auth/me/` straight away would make `/login` redirect away
  // before the form ever renders.
  let authenticated = false;

  await context.route('**/api/auth/csrf/', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ detail: 'ok', csrfToken: 'test-csrf-token' }),
    });
  });

  await context.route('**/api/auth/me/', async (route) => {
    if (!authenticated) {
      await route.fulfill({
        status: 401,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'No autenticado.' }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ user }),
    });
  });

  await context.route('**/api/auth/login/', async (route) => {
    authenticated = true;
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ user }),
    });
  });

  await context.route('**/api/admin/sucursales/**', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ branches: [] }),
    });
  });
}

async function mockPublicLink(context: BrowserContext, initialState: LinkState) {
  let state = initialState;

  await context.route('**/api/public/verificacion/**', async (route) => {
    const url = route.request().url();
    const method = route.request().method();

    if (method === 'POST') {
      if (url.includes('/aprobar/')) {
        state = 'APROBADO';
      } else if (url.includes('/rechazar/')) {
        state = 'RECHAZADO';
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          detail: state === 'APROBADO'
            ? 'Confirmacion registrada. Gracias por verificar tu cita.'
            : 'Rechazaste la verificacion. La cita sigue pendiente de verificacion.',
          estado: state,
        }),
      });
      return;
    }

    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(publicPayload(state)),
    });
  });
}

test.describe('Public verification link page', () => {
  test('client opens the link, approves the cita and the link stops being actionable', async ({ page, context }) => {
    await mockSession(context);
    await mockPublicLink(context, 'PENDIENTE');

    await page.goto(`/verificacion/${TOKEN}`);

    await expect(page.getByTestId('verification-link-body')).toBeVisible();
    await expect(page.getByText('Maria')).toBeVisible();
    await expect(page.getByText('Laser facial')).toBeVisible();
    await expect(page.getByTestId('verification-approve')).toBeVisible();
    await expect(page.getByTestId('verification-reject')).toBeVisible();

    await page.getByTestId('verification-approve').click();

    await expect(page.getByTestId('verification-link-outcome')).toContainText(
      'Confirmacion registrada',
    );
    // The link is single use: the actions are gone and the terminal state
    // is reported.
    await expect(page.getByTestId('verification-approve')).toHaveCount(0);
    await expect(page.getByTestId('verification-reject')).toHaveCount(0);
    await expect(page.getByTestId('verification-link-state')).toContainText('Confirmada');
  });

  test('client rejects the cita and the appointment stays pending', async ({ page, context }) => {
    await mockSession(context);
    await mockPublicLink(context, 'PENDIENTE');

    await page.goto(`/verificacion/${TOKEN}`);
    await page.getByTestId('verification-reject').click();

    await expect(page.getByTestId('verification-link-outcome')).toContainText(
      'Rechazaste la verificacion',
    );
    await expect(page.getByTestId('verification-approve')).toHaveCount(0);
    await expect(page.getByTestId('verification-link-state')).toContainText('Rechazada');
  });

  test('already used link renders the terminal state without actions', async ({ page, context }) => {
    await mockSession(context);
    await mockPublicLink(context, 'APROBADO');

    await page.goto(`/verificacion/${TOKEN}`);

    await expect(page.getByTestId('verification-link-state')).toContainText('Confirmada');
    await expect(page.getByTestId('verification-approve')).toHaveCount(0);
    await expect(page.getByTestId('verification-reject')).toHaveCount(0);
  });

  test('unknown token renders the not-found block', async ({ page, context }) => {
    await mockSession(context);
    await context.route('**/api/public/verificacion/**', async (route) => {
      await route.fulfill({
        status: 404,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'El enlace no existe o es invalido.' }),
      });
    });

    await page.goto(`/verificacion/token-inexistente`);

    await expect(page.getByTestId('verification-link-error')).toBeVisible();
    await expect(page.getByTestId('verification-link-body')).toHaveCount(0);
  });
});

test.describe('Admin verification link modal', () => {
  test.beforeEach(async ({ page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write']);
    await mockSession(context);
    await context.route('**/api/admin/operaciones/**', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(operationDetail),
      });
    });
    await login(page, context);
  });

  test('admin generates the link and copies it', async ({ page, context }) => {
    const enlace = pendingLink;

    await context.route('**/api/admin/citas/**/enlace-verificacion/**', async (route) => {
      const method = route.request().method();
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          detail: method === 'POST' ? 'Link generado.' : 'Link consultado.',
          enlace,
        }),
      });
    });

    await page.goto(`/cms/operaciones/${OPERATION_ID}`);

    await page.getByTestId(`generar-link-verificacion-operation-${CITA_ID}`).click();
    await expect(page.getByTestId('verification-link-modal')).toBeVisible();

    await page.getByTestId('verification-link-generate').click();
    await expect(page.getByTestId('verification-link-url')).toContainText(
      `/verificacion/${TOKEN}`,
    );

    await page.getByTestId('verification-link-copy').click();
    await expect(page.getByTestId('verification-link-notice')).toContainText('Link copiado');

    // The copied URL must point at the origin the admin is running on.
    const clipboard = await page.evaluate(() => navigator.clipboard.readText());
    expect(clipboard).toBe(`${new URL(page.url()).origin}/verificacion/${TOKEN}`);
  });
});

async function login(page: Page, context: BrowserContext): Promise<void> {
  await context.clearCookies();
  await page.goto('/login');
  await page.fill('input[name="username"]', ADMIN_USER);
  await page.fill('input[name="password"]', ADMIN_PASS);
  await page.click('button[type="submit"]');
  await expect(page).toHaveURL(/\/(admin|cms)/);
}
