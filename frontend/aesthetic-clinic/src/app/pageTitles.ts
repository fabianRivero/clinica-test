/**
 * Page titles for the SPA.
 *
 * The document title used to be one static string ("aesthetic-clinic") for
 * every route, so a browser tab never told you where you were. Titles are
 * derived from the path through a single table: a new route gets a title by
 * adding one line here, instead of touching a dozen page components.
 */

/** Product name shown next to the page title. */
export const APP_NAME = 'Clínica Estética'

/**
 * Path pattern -> page title.
 *
 * Patterns are matched segment by segment: `:name` matches exactly one
 * segment. Literal paths must come BEFORE the parameterised ones that would
 * otherwise swallow them (`/cms/clientes/nuevo` before
 * `/cms/clientes/:clientId`).
 */
const ROUTE_TITLES: ReadonlyArray<readonly [pattern: string, title: string]> = [
  // Public
  ['/', 'Inicio'],
  ['/login', 'Iniciar sesión'],
  ['/tablet', 'Kiosco de tablet'],
  ['/verificacion/:token', 'Verificación de cita'],

  // Admin
  ['/cms', 'Panel de administración'],
  ['/cms/prospectos', 'Prospectos'],
  ['/cms/prospectos/nuevo', 'Nuevo prospecto'],
  ['/cms/prospectos/:prospectId/convertir', 'Convertir prospecto'],
  ['/cms/clientes', 'Clientes'],
  ['/cms/clientes/nuevo', 'Convertir prospecto'],
  ['/cms/clientes/:clientId/reactivar', 'Reactivar cliente'],
  ['/cms/clientes/:clientId', 'Ficha del cliente'],
  ['/cms/operaciones', 'Operaciones'],
  ['/cms/operaciones/:operationId', 'Detalle de la operación'],
  ['/cms/gastos/crear', 'Registrar gasto'],
  ['/cms/gastos/lista', 'Gastos'],
  ['/cms/disponibilidad/visibles', 'Disponibilidad visible'],
  ['/cms/disponibilidad/bloques', 'Bloques de disponibilidad'],
  ['/cms/disponibilidad/agendas', 'Agendas de disponibilidad'],
  ['/cms/pagos/qr', 'Pagos por QR'],
  ['/cms/pagos/pendientes', 'Pagos pendientes'],
  ['/cms/pagos/cuotas', 'Cuotas de pago'],
  ['/cms/reportes/clientes', 'Reporte de clientes'],
  ['/cms/reportes/prospectos', 'Reporte de prospectos'],
  ['/cms/reportes/ingresos', 'Reporte de ingresos'],
  ['/cms/reportes/gastos', 'Reporte de gastos'],
  ['/cms/backups', 'Backups'],
  ['/cms/mensajes/permisos', 'Permisos de mensajería'],
  ['/cms/mensajes/fichas', 'Fichas de mensajería'],
  ['/cms/mensajes/:ticketId', 'Detalle del mensaje'],
  ['/cms/catalogos/todos-los-servicios', 'Catálogo: todos los servicios'],
  ['/cms/catalogos/procedimientos-esteticos', 'Catálogo: procedimientos estéticos'],
  ['/cms/catalogos/tipos-servicio', 'Catálogo: tipos de servicio'],
  ['/cms/catalogos/tipos-procedimiento', 'Catálogo: tipos de procedimiento'],
  ['/cms/catalogos/patologias-cutaneas', 'Catálogo: patologías cutáneas'],
  ['/cms/catalogos/especialidades', 'Catálogo: especialidades'],
  ['/cms/catalogos/categorias-gasto', 'Catálogo: categorías de gasto'],
  ['/cms/catalogos/campos-ficha', 'Catálogo: campos de ficha'],
  ['/cms/catalogos/grupos-opciones', 'Catálogo: grupos de opciones'],
  ['/cms/catalogos/sectores', 'Catálogo: sectores'],
  ['/cms/catalogos/secciones-ficha', 'Catálogo: secciones de ficha'],
  ['/cms/catalogos/maquinaria', 'Catálogo: maquinaria'],
  ['/cms/equipo/crear', 'Crear colaborador'],
  ['/cms/equipo/gestionar', 'Gestionar equipo'],
  ['/cms/equipo/admin-sucursal/crear', 'Crear admin de sucursal'],
  ['/cms/equipo/admin-sucursal/gestionar', 'Admins de sucursal'],
  ['/cms/equipo/admin-sucursal/:userId', 'Detalle del admin de sucursal'],
  ['/cms/equipo/recuperar', 'Recuperar acceso'],
  ['/cms/notificaciones', 'Notificaciones'],
  ['/cms/sucursales/editar', 'Sucursales'],
  ['/cms/sucursales/historial', 'Historial de sucursales'],
  ['/cms/sucursales/crear', 'Crear sucursal'],

  // Worker
  ['/trabajador/agenda', 'Mi agenda'],
  ['/trabajador/mis-citas', 'Mis citas'],
  ['/trabajador/mensajes/fichas', 'Fichas de mensajería'],
  ['/trabajador/mensajes/nueva', 'Nuevo mensaje'],
  ['/trabajador/mensajes/:ticketId', 'Detalle del mensaje'],
  ['/trabajador/notificaciones', 'Notificaciones'],

  // Client
  ['/cliente', 'Mi panel'],
  ['/cliente/tratamientos', 'Mis tratamientos'],
  ['/cliente/pagos', 'Mis pagos'],
  ['/cliente/pagos/historial', 'Historial de pagos'],
  ['/cliente/reservas', 'Mis reservas'],
  ['/cliente/notificaciones', 'Notificaciones'],
]

/** Strip a trailing slash so `/login/` matches `/login`. */
function normalize(pathname: string): string {
  if (pathname.length > 1 && pathname.endsWith('/')) {
    return pathname.slice(0, -1)
  }
  return pathname
}

/** Return true when *pathname* matches *pattern* segment by segment. */
function matches(pattern: string, pathname: string): boolean {
  const patternSegments = pattern.split('/')
  const pathSegments = pathname.split('/')
  if (patternSegments.length !== pathSegments.length) return false
  return patternSegments.every(
    (segment, index) =>
      segment.startsWith(':') || segment === pathSegments[index],
  )
}

/**
 * Return the page title for a path.
 *
 * Unknown paths fall back to the app name: the title always says something
 * useful, never a raw route.
 */
export function titleForPath(pathname: string): string {
  const normalized = normalize(pathname)
  for (const [pattern, title] of ROUTE_TITLES) {
    if (matches(pattern, normalized)) return title
  }
  return APP_NAME
}
