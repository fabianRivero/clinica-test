import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { AdminStaffTabs } from '../../components/admin/AdminStaffTabs'
import { DataState } from '../../components/admin/DataState'
import { PageHeader } from '../../components/admin/PageHeader'
import { SectionCard } from '../../components/admin/SectionCard'
import { StatusBadge } from '../../components/admin/StatusBadge'
import { useNotifications } from '../../providers/NotificationProvider'

import {
  createAdminBranchAdmin,
  getAdminBranchAdmins,
  toggleAdminBranchAdmin,
  updateAdminBranchAdmin,
  type AdminBranchAdminItem,
} from '../../services/api/admin'

type AdminItem = AdminBranchAdminItem

export function AdminBranchAdminsPage({ view }: { view: 'create' | 'manage' }) {
  const { showNotification } = useNotifications()
  const navigate = useNavigate()
  const [rows, setRows] = useState<AdminItem[]>([])
  const [error, setError] = useState<string | null>(null)
  const [userEdited, setUserEdited] = useState({ username: false, password: false })
  const [saving, setSaving] = useState(false)
  const [togglingId, setTogglingId] = useState<number | null>(null)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [savingId, setSavingId] = useState<number | null>(null)
  const [editForm, setEditForm] = useState({ username: '', email: '', telefono: '', password: '' })
  const [form, setForm] = useState({
    ci: '',
    username: '',
    email: '',
    telefono: '',
    primerNombre: '',
    segundoNombre: '',
    apellidoPaterno: '',
    apellidoMaterno: '',
    password: '',
    fechaNacimiento: '',
  })

  async function load() {
    try {
      setError(null)
      const res = await getAdminBranchAdmins()
      setRows(res.admins)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'No se pudo cargar admins de sucursal')
    }
  }

  useEffect(() => {
    void load()
  }, [])

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault()
    setSaving(true)
    try {
      await createAdminBranchAdmin(form)
      showNotification({ title: 'Administrador creado', message: 'El admin de sucursal se creo correctamente.', tone: 'success' })
      setUserEdited({ username: false, password: false })
      setForm({ ci: '', username: '', email: '', telefono: '', primerNombre: '', segundoNombre: '', apellidoPaterno: '', apellidoMaterno: '', password: '', fechaNacimiento: '' })
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'No se pudo crear admin de sucursal')
      showNotification({
        title: 'No se pudo crear',
        message: err instanceof Error ? err.message : 'No se pudo crear admin de sucursal.',
        tone: 'danger',
      })
    } finally {
      setSaving(false)
    }
  }

  /** Opens the inline editor for a branch admin, prefilled with its data. */
  function startEditing(row: AdminItem) {
    setError(null)
    setEditingId(row.id)
    setEditForm({
      username: row.username || '',
      email: row.email || '',
      telefono: row.telefono || '',
      password: '',
    })
  }

  /** Saves the edited data. An empty password leaves the current one. */
  async function handleSaveEdit(e: React.FormEvent, row: AdminItem) {
    e.preventDefault()
    setSavingId(row.id)
    setError(null)
    try {
      await updateAdminBranchAdmin(row.id, {
        username: editForm.username.trim(),
        email: editForm.email.trim(),
        telefono: editForm.telefono.trim(),
        password: editForm.password,
      })
      showNotification({
        title: 'Admin de sucursal actualizado',
        message: `${row.fullName} quedo con los datos nuevos.`,
        tone: 'success',
      })
      setEditingId(null)
      await load()
    } catch (err) {
      const message = err instanceof Error ? err.message : 'No se pudo guardar.'
      setError(message)
      showNotification({ title: 'No se pudo guardar', message, tone: 'danger' })
    } finally {
      setSavingId(null)
    }
  }

  async function handleToggleActive(row: AdminItem) {
    const nextActive = !row.isActive
    setTogglingId(row.id)
    try {
      const response = await toggleAdminBranchAdmin(row.id, nextActive)
      // Reemplazamos la fila con la version devuelta por el backend para
      // reflejar cambios colaterales (sucursal limpiada al inactivar, etc.).
      setRows((current) => current.map((r) => (r.id === row.id ? response.admin : r)))
      showNotification({
        title: nextActive ? 'Administrador activado' : 'Administrador desactivado',
        message: `${row.fullName} ahora esta ${nextActive ? 'activo' : 'inactivo'}.`,
        tone: 'success',
      })
    } catch (err) {
      showNotification({
        title: nextActive ? 'No se pudo activar' : 'No se pudo desactivar',
        message: err instanceof Error ? err.message : 'Intenta nuevamente en unos segundos.',
        tone: 'danger',
      })
    } finally {
      setTogglingId(null)
    }
  }


  return (
    <section className="page-stack">
      <PageHeader
        eyebrow="Equipo clinico"
        title="Administradores de sucursal"
        description="Gestionados solo por administrador principal."
      />
      <AdminStaffTabs />

      {error ? <p className="error-text">{error}</p> : null}

      {view === 'create' ? (
        <SectionCard
          eyebrow="Edicion"
          title="Crear admin de sucursal"
          description="Crea un admin de sucursal (inactivo por defecto)."
        >
        <form className="form-grid" onSubmit={handleCreate}>
            <label className="field">
              <span>CI <span className="_text-danger">*</span></span>
              <input className="input" required value={form.ci} onChange={(e) => {
                const ci = e.target.value
                setForm((v) => ({
                  ...v,
                  ci,
                  username: userEdited.username ? v.username : ci,
                  password: userEdited.password ? v.password : ci,
                }))
              }} />
            </label>
            <label className="field">
              <span>Nombre de usuario <span className="_text-danger">*</span></span>
              <input className="input" required value={form.username} onChange={(e) => {
                setUserEdited((v) => ({ ...v, username: true }))
                setForm((v) => ({ ...v, username: e.target.value }))
              }} />
            </label>
            <label className="field">
              <span>Email</span>
              <input className="input" type="email" value={form.email} onChange={(e) => setForm((v) => ({ ...v, email: e.target.value }))} />
            </label>
            <label className="field">
              <span>Contraseña <span className="_text-danger">*</span></span>
              <input className="input" type="password" required               value={form.password}
              onChange={(e) => {
                setUserEdited(() => ({ username: true, password: true }))
                setForm((prev) => ({ ...prev, password: e.target.value }))
              }} />
            </label>
            <label className="field">
              <span>Primer nombre <span className="_text-danger">*</span></span>
              <input className="input" required value={form.primerNombre} onChange={(e) => setForm((v) => ({ ...v, primerNombre: e.target.value }))} />
            </label>
            <label className="field">
              <span>Segundo nombre</span>
              <input className="input" value={form.segundoNombre} onChange={(e) => setForm((v) => ({ ...v, segundoNombre: e.target.value }))} />
            </label>
            <label className="field">
              <span>Apellido paterno <span className="_text-danger">*</span></span>
              <input className="input" required value={form.apellidoPaterno} onChange={(e) => setForm((v) => ({ ...v, apellidoPaterno: e.target.value }))} />
            </label>
            <label className="field">
              <span>Apellido materno</span>
              <input className="input" value={form.apellidoMaterno} onChange={(e) => setForm((v) => ({ ...v, apellidoMaterno: e.target.value }))} />
            </label>
            <label className="field">
              <span>Teléfono</span>
              <input className="input" type="tel" inputMode="numeric" pattern="[0-9]+" value={form.telefono} onChange={(e) => setForm((v) => ({ ...v, telefono: e.target.value }))} />
            </label>
            <label className="field">
              <span>Fecha de nacimiento <span className="_text-danger">*</span></span>
              <input className="input" type="date" required value={form.fechaNacimiento} onChange={(e) => setForm((v) => ({ ...v, fechaNacimiento: e.target.value }))} />
            </label>
          <div className="form-actions field--full">
            <button className="button button--primary" type="submit" disabled={saving}>Crear admin sucursal</button>
          </div>
        </form>
        </SectionCard>
      ) : null}

      {view === 'manage' ? (
        <SectionCard
          eyebrow="Edicion"
          title="Admins de sucursal actuales"
          description="Seguimiento de admins creados y sucursal asignada. El estado se gestiona al asignar o retirar sucursal."
        >
          {rows.length ? (
            <div className="catalog-admin-grid">
              {rows.map((row) => (
                <article className="catalog-admin-card" key={row.id}>
                  <div className="catalog-admin-card__content">
                    <div className="catalog-admin-card__header">
                      <h3>{row.fullName}</h3>
                      <div className="table-actions">
                        <StatusBadge tone={row.isActive ? 'success' : 'neutral'}>
                          {row.isActive ? 'Activo' : 'Inactivo'}
                        </StatusBadge>
                      </div>
                    </div>

                    <div className="table-muted">Usuario: {row.username}</div>
                    <div className="table-muted">Sucursal: {row.branchName || 'Sin sucursal'}</div>

                    {editingId === row.id ? (
                      <form className="form-grid" onSubmit={(e) => void handleSaveEdit(e, row)}>
                        <label className="field">
                          <span>Nombre de usuario <span className="_text-danger">*</span></span>
                          <input
                            className="input"
                            required
                            value={editForm.username}
                            onChange={(e) => setEditForm((v) => ({ ...v, username: e.target.value }))}
                          />
                        </label>
                        <label className="field">
                          <span>Email</span>
                          <input
                            className="input"
                            type="email"
                            value={editForm.email}
                            onChange={(e) => setEditForm((v) => ({ ...v, email: e.target.value }))}
                          />
                        </label>
                        <label className="field">
                          <span>Teléfono</span>
                          <input
                            className="input"
                            type="tel"
                            inputMode="numeric"
                            pattern="[0-9]+"
                            value={editForm.telefono}
                            onChange={(e) => setEditForm((v) => ({ ...v, telefono: e.target.value }))}
                          />
                        </label>
                        <label className="field">
                          <span>Nueva contraseña</span>
                          <input
                            className="input"
                            type="password"
                            autoComplete="new-password"
                            placeholder="Vacío = no cambia"
                            value={editForm.password}
                            onChange={(e) => setEditForm((v) => ({ ...v, password: e.target.value }))}
                          />
                        </label>
                        <div className="form-actions field--full">
                          <button
                            className="button button--ghost"
                            type="button"
                            onClick={() => setEditingId(null)}
                          >
                            Cancelar
                          </button>
                          <button
                            className="button button--primary"
                            type="submit"
                            disabled={savingId === row.id}
                          >
                            {savingId === row.id ? 'Guardando...' : 'Guardar cambios'}
                          </button>
                        </div>
                      </form>
                    ) : (
                      <div className="catalog-admin-card__actions">
                        <button className="button button--ghost button--compact" type="button" onClick={() => navigate(`/cms/equipo/admin-sucursal/${row.id}`)}>Detalles</button>
                        <button
                          className="button button--ghost button--compact"
                          type="button"
                          onClick={() => startEditing(row)}
                        >
                          Editar
                        </button>
                        <button
                          aria-label={row.isActive ? `Desactivar ${row.fullName}` : `Activar ${row.fullName}`}
                          className={`button button--compact ${row.isActive ? 'button--warning' : 'button--success'}`}
                          disabled={togglingId === row.id}
                          type="button"
                          onClick={() => void handleToggleActive(row)}
                        >
                          {togglingId === row.id
                            ? row.isActive
                              ? 'Desactivando...'
                              : 'Activando...'
                            : row.isActive
                              ? 'Desactivar'
                              : 'Activar'}
                        </button>
                      </div>
                    )}

                  </div>
                </article>
              ))}
            </div>
          ) : (
            <DataState
              title="Sin admins de sucursal"
              message="Todavia no hay administradores de sucursal registrados en la base conectada."
            />
          )}
        </SectionCard>
      ) : null}
    </section>
  )
}
