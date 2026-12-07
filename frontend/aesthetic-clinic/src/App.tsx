import { Navigate, Outlet, Route, Routes, useLocation, useParams } from 'react-router-dom'

import { AdminLayout } from './layouts/AdminLayout'
import { ClientLayout } from './layouts/ClientLayout'
import {
  AdminAllServicesCatalogPage,
  AdminExpenseCategoriesCatalogPage,
  AdminFormFieldsCatalogPage,
  AdminMaquinariaCatalogPage,
  AdminOptionGroupsCatalogPage,
  AdminProcedureTypesCatalogPage,
  AdminProceduresCatalogPage,
  AdminSeccionesFichaCatalogPage,
  AdminSectorsCatalogPage,
  AdminServiceTypesCatalogPage,
  AdminSkinPathologiesCatalogPage,
  AdminSpecialtiesCatalogPage,
} from './pages/admin/AdminCatalogsPage'
import {
  AdminAvailabilityBlocksPage,
  AdminAvailabilitySchedulesPage,
  AdminAvailabilityVisiblePage,
} from './pages/admin/availability'
import { AdminClientDetailPage } from './pages/admin/client-detail'
import { AdminClientsPage } from './pages/admin/AdminClientsPage'
import { AdminDashboardPage } from './pages/admin/AdminDashboardPage'
import { AdminExpenseCreatePage, AdminExpenseListPage } from './pages/admin/expenses'
import { AdminOperationDetailPage } from './pages/admin/AdminOperationDetailPage'
import { AdminOperationsPage } from './pages/admin/AdminOperationsPage'
import { AdminPaymentsPage } from './pages/admin/AdminPaymentsPage'
import { AdminMessagingPermissionsPage, AdminMessagingTicketsPage } from './pages/admin/AdminTicketsPage'
import { AdminTicketDetailPage } from './pages/admin/AdminTicketDetailPage'
import { AdminProspectConvertPage } from './pages/admin/prospect-convert'
import { AdminProspectCreatePage } from './pages/admin/AdminProspectCreatePage'
import { AdminProspectsPage } from './pages/admin/AdminProspectsPage'
import { AdminReportClientsPage } from './pages/admin/reports/AdminReportClientsPage'
import { AdminReportProspectsPage } from './pages/admin/reports/AdminReportProspectsPage'
import { AdminReportIncomePage } from './pages/admin/reports/AdminReportIncomePage'
import { AdminReportExpensesPage } from './pages/admin/reports/AdminReportExpensesPage'
import { AdminStaffCreatePage, AdminStaffManagePage } from './pages/admin/AdminStaffPage'
import { AdminUserRecoveryPage } from './pages/admin/AdminUserRecoveryPage'
import { ForcePasswordChange } from './components/profile/ForcePasswordChange'
import { AdminBackupsPage } from './pages/admin/backups/AdminBackupsPage'
import { AdminBranchesPage } from './pages/admin/AdminBranchesPage'
import { AdminBranchHistoryPage } from './pages/admin/AdminBranchHistoryPage'
import { AdminBranchAdminsPage } from './pages/admin/AdminBranchAdminsPage'
import { AdminBranchAdminDetailPage } from './pages/admin/AdminBranchAdminDetailPage'
import { LoginPage } from './pages/auth/LoginPage'
import { TabletKioskPage } from './pages/tablet/TabletKioskPage'
import { VerificationLinkPage } from './pages/public/VerificationLinkPage'
import { ClientDashboardPage } from './pages/client/ClientDashboardPage'
import { ClientPaymentsPage } from './pages/client/ClientPaymentsPage'
import { ClientPaymentHistoryPage } from './pages/client/ClientPaymentHistoryPage'
import { ClientReservationsPage } from './pages/client/ClientReservationsPage'
import { ClientTreatmentsPage } from './pages/client/ClientTreatmentsPage'
import { SpecialistLayout } from './layouts/SpecialistLayout'
import { SpecialistAgendaPage } from './pages/specialist/SpecialistAgendaPage'
import { MyAppointmentsPage } from './pages/specialist/MyAppointmentsPage'
import { SpecialistMessageDetailPage, SpecialistMessagesCreatePage, SpecialistMessagesTicketsPage } from './pages/specialist/SpecialistMessagesPage'
import { useAuth } from './providers/AuthProvider'
import { NotificationsPage } from './pages/shared/NotificationsPage'
import { useDocumentTitle } from './hooks/useDocumentTitle'
import type { RoleKey } from './types/auth'

function AppLoadingScreen() {
  return (
    <div className="app-state-screen">
      <div className="app-state-screen__card">
        <strong>Validando sesión</strong>
        <p>Estamos comprobando tu acceso y preparando la interfaz.</p>
      </div>
    </div>
  )
}

function RootRedirect() {
  const { user, isLoading } = useAuth()

  if (isLoading) {
    return <AppLoadingScreen />
  }

  if (!user) {
    return <Navigate to="/login" replace />
  }

  return <Navigate to={user.dashboardPath} replace />
}

function LoginRoute() {
  const { user, isLoading } = useAuth()

  if (isLoading) {
    return <AppLoadingScreen />
  }

  if (user) {
    return <Navigate to={user.dashboardPath} replace />
  }

  return <LoginPage />
}

function RequireRole({ allowedRoles }: { allowedRoles: RoleKey[] }) {
  const { user, isLoading } = useAuth()
  const location = useLocation()

  if (isLoading) {
    return <AppLoadingScreen />
  }

  if (!user) {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />
  }

  if (!allowedRoles.includes(user.role)) {
    return <Navigate to={user.dashboardPath} replace />
  }

  return <Outlet />
}

/**
 * Wrapper for the public verification page. The `key` forces a remount when
 * the token changes so the page always starts from its loading state instead
 * of briefly showing the previous token's data.
 */
function VerificationLinkRoute() {
  const { token = '' } = useParams<{ token: string }>()
  return <VerificationLinkPage key={token} />
}

function App() {
  // The tab title follows the route: "Iniciar sesión · Clínica Estética".
  useDocumentTitle()

  return (
    <>
      <Routes>
        <Route path="/" element={<RootRedirect />} />
        <Route path="/login" element={<LoginRoute />} />
        <Route path="/tablet" element={<TabletKioskPage />} />
        {/* Public verification link: the token in the URL IS the credential,
            so this route lives outside every RequireRole guard. */}
        <Route path="/verificacion/:token" element={<VerificationLinkRoute />} />

        <Route element={<RequireRole allowedRoles={['ADMINISTRADOR']} />}>
        <Route path="/cms" element={<AdminLayout />}>
          <Route index element={<AdminDashboardPage />} />
          <Route path="prospectos" element={<AdminProspectsPage />} />
          <Route path="clientes" element={<AdminClientsPage />} />
          <Route path="clientes/nuevo" element={<AdminProspectConvertPage />} />
          <Route path="clientes/:clientId" element={<AdminClientDetailPage />} />
          <Route path="clientes/:clientId/reactivar" element={<AdminProspectConvertPage />} />
          <Route path="prospectos/nuevo" element={<AdminProspectCreatePage />} />
          <Route path="prospectos/:prospectId/convertir" element={<AdminProspectConvertPage />} />
          <Route path="operaciones" element={<AdminOperationsPage />} />
          <Route path="operaciones/:operationId" element={<AdminOperationDetailPage />} />
          <Route path="gastos" element={<Navigate to="/cms/gastos/lista" replace />} />
          <Route path="gastos/crear" element={<AdminExpenseCreatePage />} />
          <Route path="gastos/lista" element={<AdminExpenseListPage />} />
          <Route
            path="disponibilidad"
            element={<Navigate to="/cms/disponibilidad/visibles" replace />}
          />
          <Route path="disponibilidad/visibles" element={<AdminAvailabilityVisiblePage />} />
          <Route path="disponibilidad/bloques" element={<AdminAvailabilityBlocksPage />} />
          <Route path="disponibilidad/gestionar" element={<AdminAvailabilitySchedulesPage />} />
          <Route path="pagos" element={<Navigate to="/cms/pagos/qr" replace />} />
          <Route path="pagos/qr" element={<AdminPaymentsPage view="qr" />} />
          <Route path="pagos/pendientes" element={<AdminPaymentsPage view="pendientes" />} />
          <Route path="pagos/cuotas" element={<AdminPaymentsPage view="cuotas" />} />
          <Route path="reportes" element={<Navigate to="/cms/reportes/clientes" replace />} />
          <Route path="reportes/clientes" element={<AdminReportClientsPage />} />
          <Route path="reportes/prospectos" element={<AdminReportProspectsPage />} />
          <Route path="reportes/ingresos" element={<AdminReportIncomePage />} />
          <Route path="reportes/gastos" element={<AdminReportExpensesPage />} />
          <Route path="backups" element={<AdminBackupsPage />} />
          <Route path="mensajes" element={<Navigate to="/cms/mensajes/permisos" replace />} />
          <Route path="mensajes/permisos" element={<AdminMessagingPermissionsPage />} />
          <Route path="mensajes/fichas" element={<AdminMessagingTicketsPage />} />
          <Route path="mensajes/:ticketId" element={<AdminTicketDetailPage />} />
          <Route
            path="catalogos"
            element={<Navigate to="/cms/catalogos/todos-los-servicios" replace />}
          />
          <Route path="catalogos/todos-los-servicios" element={<AdminAllServicesCatalogPage />} />
          <Route path="catalogos/procedimientos-esteticos" element={<AdminProceduresCatalogPage />} />
          <Route path="catalogos/tipos-servicio" element={<AdminServiceTypesCatalogPage />} />
          <Route path="catalogos/tipos-procedimiento" element={<AdminProcedureTypesCatalogPage />} />
          <Route path="catalogos/patologias-cutaneas" element={<AdminSkinPathologiesCatalogPage />} />
          <Route path="catalogos/especialidades" element={<AdminSpecialtiesCatalogPage />} />
          <Route path="catalogos/categorias-gasto" element={<AdminExpenseCategoriesCatalogPage />} />
          <Route path="catalogos/campos-ficha" element={<AdminFormFieldsCatalogPage />} />
          <Route path="catalogos/grupos-opciones" element={<AdminOptionGroupsCatalogPage />} />
          <Route path="catalogos/sectores" element={<AdminSectorsCatalogPage />} />
          <Route path="catalogos/secciones-ficha" element={<AdminSeccionesFichaCatalogPage />} />
          <Route path="catalogos/maquinaria" element={<AdminMaquinariaCatalogPage />} />
          <Route path="equipo" element={<Navigate to="/cms/equipo/gestionar" replace />} />
          <Route path="equipo/crear" element={<AdminStaffCreatePage />} />
          <Route path="equipo/gestionar" element={<AdminStaffManagePage />} />
          <Route path="equipo/admin-sucursal/crear" element={<AdminBranchAdminsPage view="create" />} />
          <Route path="equipo/admin-sucursal/gestionar" element={<AdminBranchAdminsPage view="manage" />} />
          <Route path="equipo/admin-sucursal/:userId" element={<AdminBranchAdminDetailPage />} />
          <Route path="equipo/recuperar" element={<AdminUserRecoveryPage />} />
          <Route path="notificaciones" element={<NotificationsPage />} />
          <Route path="sucursales" element={<Navigate to="/cms/sucursales/editar" replace />} />
          <Route path="sucursales/editar" element={<AdminBranchesPage view="edit" />} />
          <Route path="sucursales/historial" element={<AdminBranchHistoryPage />} />
          <Route path="sucursales/crear" element={<AdminBranchesPage view="create" />} />
        </Route>
      </Route>
      <Route element={<RequireRole allowedRoles={['TRABAJADOR']} />}>
        <Route path="/trabajador" element={<SpecialistLayout />}>
          <Route index element={<Navigate to="/trabajador/agenda" replace />} />
          <Route path="agenda" element={<SpecialistAgendaPage />} />
          <Route path="mis-citas" element={<MyAppointmentsPage />} />
          <Route path="mensajes" element={<Navigate to="/trabajador/mensajes/fichas" replace />} />
          <Route path="mensajes/fichas" element={<SpecialistMessagesTicketsPage />} />
          <Route path="mensajes/nueva" element={<SpecialistMessagesCreatePage />} />
          <Route path="mensajes/:ticketId" element={<SpecialistMessageDetailPage />} />
          <Route path="notificaciones" element={<NotificationsPage />} />
        </Route>
      </Route>
      <Route element={<RequireRole allowedRoles={['CLIENTE']} />}>
        <Route path="/cliente" element={<ClientLayout />}>
          <Route index element={<ClientDashboardPage />} />
          <Route path="tratamientos" element={<ClientTreatmentsPage />} />
          <Route path="pagos" element={<ClientPaymentsPage />} />
          <Route path="pagos/historial" element={<ClientPaymentHistoryPage />} />
          <Route path="reservas" element={<ClientReservationsPage />} />
          <Route path="notificaciones" element={<NotificationsPage />} />
        </Route>
      </Route>
      <Route path="*" element={<RootRedirect />} />
    </Routes>
    <ForcePasswordChange />
    </>
  )
}

export default App
