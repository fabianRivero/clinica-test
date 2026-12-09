import { type ChangeEvent, type FormEvent, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { useConfirmDialog } from '../../../hooks/useConfirmDialog'
import { useNotifications } from '../../../providers/NotificationProvider'
import {
  cancelAdminProspectConversion,
  finalizeAdminProspectConversion,
  getAdminProspectConversion,
  saveAdminProspectConversionBiometricStep,
  saveAdminProspectConversionMedicalStep,
  saveAdminProspectConversionOperationStep,
  saveAdminProspectConversionUserStep,
  initializeAdminClientReactivation,
  cancelAdminClientReactivation,
  saveAdminClientReactivationUserStep,
  saveAdminClientReactivationOperationStep,
  saveAdminClientReactivationMedicalStep,
  saveAdminClientReactivationBiometricStep,
  finalizeAdminClientReactivation,
  initializeDirectClientConversion,
  cancelAdminDirectClientConversion,
  saveAdminDirectClientUserStep,
  saveAdminDirectClientOperationStep,
  saveAdminDirectClientMedicalStep,
  saveAdminDirectClientBiometricStep,
  finalizeAdminDirectClientCreation,
  getAdminPayments,
} from '../../../services/api/admin'
import { mergeDocumentFiles, recoverDraftDocuments } from '../../../services/api/medicalDocuments'
import type {
  ConversionStep,
  ProspectConversionBiometricData,
  ProspectConversionAntecedente,
  ProspectConversionCirugia,
  ProspectConversionFieldResponse,
  ProspectConversionImplante,
  ProspectConversionMedicalData,
  ProspectConversionOperationData,
  ProspectConversionResponse,
  ProspectConversionUserData,
} from '../../../types/prospectConversion'

import {
  blankBiometricData,
  buildDueDateList,
  emptyFieldResponse,
  getInitialStep,
  type FieldErrors,
} from './conversionHelpers'
import {
  enrollInit as biometricEnrollInit,
  prospectoEnrollInit as biometricProspectoEnrollInit,
  isBiometricSuspended,
} from '../../../services/fingerprint/biometricClient'
import { ensureSigningKey } from '../../../services/biometric/ed25519-key-manager'
import {
  BiometricHardwareError,
  BiometricQualityTooLow,
  captureFingerprint,
  enrollIdentity,
} from '../../../services/biometric/dp4500-capture-client'

/**
 * Wizard mode discriminator — matches the URL-derived value in
 * `AdminProspectConvertPage`. The wizard uses it to dispatch the
 * init / save / finalize calls against the right endpoint family
 * (`/prospectos/:id/conversion/...`, `/clientes/:id/reactivar/...`,
 * or `/clientes/directo/...`).
 */
type WizardMode = 'prospect' | 'reactivation' | 'direct'

type UseConversionWizardParams = {
  prospectId: string
  clientId: string
  mode: WizardMode
}

type UseConversionWizardReturn = {
  data: ProspectConversionResponse | null
  isLoading: boolean
  error: string | null
  isSaving: boolean
  isCancelling: boolean
  submitError: string | null
  fieldErrors: FieldErrors
  activeStep: ConversionStep
  setActiveStep: (step: ConversionStep) => void
  password: string
  confirmPassword: string
  showPassword: boolean
  showConfirmPassword: boolean
  userForm: ProspectConversionUserData | null
  operationForm: ProspectConversionOperationData | null
  medicalForm: ProspectConversionMedicalData | null
  biometricForm: ProspectConversionBiometricData
  biometricStatus: string | null
  biometricModalOpen: boolean
  biometricModalSubjectName: string
  biometricSuspended: boolean
  medicalDocumentFiles: File[]
  paymentQrImageUrl: string
  qrModalOpen: boolean
  shouldRegisterFirstPayment: boolean
  firstPaymentReceipt: File | null
  firstPaymentDetails: string
  firstPaymentMethod: 'VIRTUAL' | 'FISICO' | 'MIXTO'
  firstPaymentFisico: string
  firstPaymentVirtual: string
  selectedService: ProspectConversionResponse['serviceConfigs'][number] | null
  firstPaymentAmount: string
  today: string
  hasPassword: boolean
  setPassword: (value: string) => void
  setConfirmPassword: (value: string) => void
  setShowPassword: (value: boolean) => void
  setShowConfirmPassword: (value: boolean) => void
  setMedicalForm: (value: ProspectConversionMedicalData) => void
  setShouldRegisterFirstPayment: (value: boolean) => void
  setFirstPaymentReceipt: (value: File | null) => void
  setFirstPaymentDetails: (value: string) => void
  setFirstPaymentMethod: (value: 'VIRTUAL' | 'FISICO' | 'MIXTO') => void
  setFirstPaymentFisico: (value: string) => void
  setFirstPaymentVirtual: (value: string) => void
  setQrModalOpen: (value: boolean) => void
  handleUserChange: (event: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => void
  handleOrigenChange: (value: 'NUEVO' | 'RECURRENTE_PRE_SISTEMA') => void
  handleNameBlur: () => void
  handleOperationChange: (event: ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) => void
  updateDueDate: (index: number, value: string) => void
  handleMedicalChange: (event: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => void
  handleMedicalDocumentChange: (event: ChangeEvent<HTMLInputElement>) => void
  handleRemoveMedicalDocument: (index: number) => void
  updateAntecedente: (index: number, key: keyof ProspectConversionAntecedente, value: string) => void
  updateImplante: (index: number, key: keyof ProspectConversionImplante, value: string) => void
  updateCirugia: (index: number, key: keyof ProspectConversionCirugia, value: string) => void
  updateFieldResponse: (fieldId: number, updater: (current: ProspectConversionFieldResponse) => ProspectConversionFieldResponse) => void
  updateAnalisisField: (key: 'tipoPielId' | 'gradoDeshidratacionId' | 'grosorPielId', value: string) => void
  togglePatologia: (patologiaId: number, checked: boolean) => void
  updateAlergiaProducto: (index: number, value: string) => void
  handleSaveStep1: (event: FormEvent) => Promise<void>
  handleSaveStep2: (event: FormEvent) => Promise<void>
  handleSaveStep3: (event: FormEvent) => Promise<void>
  handleOpenBiometricModal: () => void
  handleCloseBiometricModal: () => void
  handleConfirmCapture: () => Promise<{
    success: boolean
    errorMessage?: string
    calidadCaptura?: number
  }>
  handleSaveBiometricStep: (event: FormEvent) => Promise<void>
  handleFinalize: (event: FormEvent) => Promise<void>
  handleCancelDraft: () => Promise<void>
  canGoToStep: (step: ConversionStep) => boolean
  applyResponse: (response: ProspectConversionResponse) => void
  resetFeedback: () => void
  ConfirmDialogModal: ReturnType<typeof useConfirmDialog>['ConfirmDialog']
}

export function useConversionWizard({ prospectId, clientId, mode }: UseConversionWizardParams): UseConversionWizardReturn {
  const isReactivation = mode === 'reactivation'
  const isDirect = mode === 'direct'
  const navigate = useNavigate()
  const { confirm, ConfirmDialog: ConfirmDialogModal } = useConfirmDialog()
  const { showNotification } = useNotifications()

  /**
   * Direct-mode service calls ALL require the draft PK. If we somehow
   * reach a step without it (e.g. the initialize response didn't carry
   * `draftId` because the backend is stale), surface that as a
   * recoverable submission error instead of firing a request with an
   * undefined path segment (`/api/.../undefined/paso-1/` → 404).
   * Captured at call-site so the existing `catch` blocks in
   * `handleSave1` / `handleSave2` / `handleSave3` / `handleSaveBiometricStep`
   * / `handleFinalize` / `handleCancelDraft` pick it up via
   * `submitError`.
   */
  const requireDirectDraftId = <T>(draftId: number | null, fn: () => Promise<T>): Promise<T> => {
    if (draftId === null || !Number.isFinite(draftId)) {
      const message = 'No se pudo obtener el identificador del borrador de creación directa. Recarga la página para reintentarlo.'
      setSubmitError(message)
      return Promise.reject(new Error(message))
    }
    return fn()
  }

  // Build-time flag, immutable for the lifetime of this bundle.
  const biometricSuspended = isBiometricSuspended()

  const [data, setData] = useState<ProspectConversionResponse | null>(null)
  // Direct-mode draft PK. The backend's initialize endpoint surfaces this
  // via the response payload (`draftId`) so every subsequent step /
  // finalize / cancel call can build the URL family
  // `/api/admin/clientes/directo/<directId>/<step>/`. This is a
  // direct-only concern; prospect and reactivation flows route via the URL
  // params (`prospectId` / `clientId`) instead.
  const [directDraftId, setDirectDraftId] = useState<number | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [isSaving, setIsSaving] = useState(false)
  const [isCancelling, setIsCancelling] = useState(false)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({})
  const [activeStep, setActiveStep] = useState<ConversionStep>(1)
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [showConfirmPassword, setShowConfirmPassword] = useState(false)
  const [medicalDocumentFiles, setMedicalDocumentFiles] = useState<File[]>([])
  const [userForm, setUserForm] = useState<ProspectConversionUserData | null>(null)
  const [operationForm, setOperationForm] = useState<ProspectConversionOperationData | null>(null)
  const [medicalForm, setMedicalForm] = useState<ProspectConversionMedicalData | null>(null)
  const [biometricForm, setBiometricForm] = useState<ProspectConversionBiometricData>(blankBiometricData)
  const [biometricStatus, setBiometricStatus] = useState<string | null>(null)
  const [biometricModalOpen, setBiometricModalOpen] = useState(false)
  const [paymentQrImageUrl, setPaymentQrImageUrl] = useState('')
  const [qrModalOpen, setQrModalOpen] = useState(false)
  const [shouldRegisterFirstPayment, setShouldRegisterFirstPayment] = useState(false)
  const [firstPaymentReceipt, setFirstPaymentReceipt] = useState<File | null>(null)
  const [firstPaymentDetails, setFirstPaymentDetails] = useState('')
  const [firstPaymentMethod, setFirstPaymentMethod] = useState<'VIRTUAL' | 'FISICO' | 'MIXTO'>('VIRTUAL')
  const [firstPaymentFisico, setFirstPaymentFisico] = useState('')
  const [firstPaymentVirtual, setFirstPaymentVirtual] = useState('')

  const firstPaymentAmount = useMemo(() => {
    // MIXTO always reflects fisico + virtual, independent of the (possibly
    // null) cuotasTotales — the admin writes both parts directly and we just
    // display the running total so they can verify the breakdown matches the
    // cuota they're about to register.
    if (firstPaymentMethod === 'MIXTO') {
      const fisico = Number(firstPaymentFisico || '0')
      const virtual = Number(firstPaymentVirtual || '0')
      if (!Number.isFinite(fisico) || !Number.isFinite(virtual)) return '0.00'
      return (fisico + virtual).toFixed(2)
    }
    if (!operationForm) return '0.00'
    const total = Number(operationForm.precioTotal)
    const cuotas = Number(operationForm.cuotasTotales)
    const basePerCuota =
      Number.isFinite(total) && Number.isFinite(cuotas) && cuotas > 0
        ? (total / cuotas).toFixed(2)
        : Number.isFinite(total)
          ? total.toFixed(2)
          : '0.00'
    if (firstPaymentMethod === 'FISICO') {
      return firstPaymentFisico || basePerCuota
    }
    return firstPaymentVirtual || basePerCuota
  }, [operationForm, firstPaymentMethod, firstPaymentFisico, firstPaymentVirtual])

  useEffect(() => {
    let cancelled = false

    async function load() {
      setIsLoading(true)
      setError(null)
      try {
        const response = isReactivation
          ? await initializeAdminClientReactivation(clientId)
          : isDirect
            ? await initializeDirectClientConversion()
            : await getAdminProspectConversion(prospectId)

        if (cancelled) return
        setData(response)
        // Direct mode: capture the draft PK so step / finalize / cancel
        // calls can build their URLs. Only meaningful while `mode ===
        // 'direct'` — the backend skips this field for prospect /
        // reactivation payloads.
        setDirectDraftId(isDirect && typeof response.draftId === 'number' ? response.draftId : null)
        setUserForm(response.draft.userData)
        if (response.draft.userData.hasPassword) {
          setPassword('********')
          setConfirmPassword('********')
        }
        const draftOpData = { ...response.draft.operationData }
        if (!draftOpData.fechaInicio) {
          draftOpData.fechaInicio = new Date().toLocaleDateString('en-CA')
        }
        setOperationForm(draftOpData)

        setMedicalForm(_normalizeMedicalData(response.draft.medicalData))
        setBiometricForm(response.draft.biometricData)
        setMedicalDocumentFiles(
          await recoverDraftDocuments(response.draft.documents),
        )
        setActiveStep(getInitialStep(response.draft))
        const now = new Date()
        const month = now.getMonth() + 1
        const year = now.getFullYear()
        const paymentsResponse = await getAdminPayments(month, year)
        setPaymentQrImageUrl(paymentsResponse.paymentQrConfig?.qrImageUrl || '')
      } catch (requestError) {
        if (!cancelled) {
          setError(requestError instanceof Error ? requestError.message : 'No se pudo cargar la conversion.')
        }
      } finally {
        if (!cancelled) {
          setIsLoading(false)
        }
      }
    }

    void load()
    return () => {
      cancelled = true
    }
  }, [prospectId, clientId, mode])

  const selectedService =
    data && operationForm?.serviceConfigId
      ? data.serviceConfigs.find((item) => String(item.id) === String(operationForm.serviceConfigId)) || null
      : null

  const today = new Date().toLocaleDateString('en-CA')

  /**
   * Backfill defensivo para slots que se agregaron al schema del wizard
   * despues de commits anteriores. Si el backend devuelve un `medicalData`
   * de un borrador legacy o de un cliente con fichas antiguas, los campos
   * nuevos podrian llegar `undefined`. Inicializamos esos slots con
   * valores vacios para que el formulario siempre pueda renderizar sin
   * lanzar errores de tipos. Solo aplica al objeto raiz; el resto del
   * schema del backend es estable y se asume correcto.
   */
  const _normalizeMedicalData = (
    medicalData: ProspectConversionMedicalData,
  ): ProspectConversionMedicalData => ({
    ...medicalData,
    analisisEstetico: {
      ...medicalData.analisisEstetico,
      alergiasProductos: medicalData.analisisEstetico.alergiasProductos || [],
    },
  })

  const hasPassword = !!userForm?.hasPassword

  const canGoToStep = (step: ConversionStep) => {
    if (!data) return false
    if (step === 1) return true
    if (step === 2) return data.draft.stepUserCompleted || activeStep === 2
    if (step === 3) return data.draft.stepOperationCompleted || activeStep === 3
    if (step === 4) return data.draft.stepMedicalCompleted || activeStep === 4
    return data.draft.stepBiometricCompleted || activeStep === 5
  }

  const applyResponse = (response: ProspectConversionResponse) => {
    setData(response)
    setUserForm(response.draft.userData)
    setOperationForm(response.draft.operationData)
    setMedicalForm(_normalizeMedicalData(response.draft.medicalData))
    setBiometricForm(response.draft.biometricData)
  }

  const resetFeedback = () => {
    setSubmitError(null)
    setFieldErrors({})
  }

  /**
   * Build a slug-safe username from the prospecto's first + last name when
   * the prospect has no CI. The admin can still edit the input manually
   * — this only seeds an empty field on the empty→non-empty transition of
   * `primerNombre` or `apellidoPaterno`.
   *
   * Strips accents (NFD → drop combining marks), lowercases, and replaces
   * any run of non-`[a-z0-9._@+-]` characters with `_`. Trims leading
   * and trailing underscores so the value never starts or ends with a
   * separator.
   */
  const buildUsernameFromName = (firstName: string, lastName: string) => {
    const combined = `${firstName}${lastName}`.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
    const slug = combined.replace(/[^a-z0-9._@+-]+/g, '_').replace(/^_+|_+$/g, '')
    return slug
  }

  const handleUserChange = (event: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
    if (!userForm) return
    const { name, value } = event.target
    const nextForm = { ...userForm, [name]: name === 'nroHijos' ? Number(value || 0) : value }

    // CI path: username + password + confirm-password mirror the current CI
    // value on every keystroke. When the admin clears the CI we clear the
    // three dependents so they don't keep stale values from a previous CI.
    // Manual edits inside those fields are intentionally overwritten on the
    // next CI change (single source of truth: the CI input).
    if (name === 'ci') {
      nextForm.username = value
      setPassword(value)
      setConfirmPassword(value)
    }

    setUserForm(nextForm)
    setFieldErrors((current) => ({ ...current, [name]: '' }))
    setSubmitError(null)
  }

  /**
   * Updates the direct-mode origin radio value. Lifted into
   * ``userForm.origen`` so the wizard shares a single draft payload
   * across all three modes (per the design's "Wizard data shape"
   * decision). Clears any stale `origen` field error so the radio
   * re-enables the "Siguiente" control as soon as the admin makes a
   * selection.
   */
  const handleOrigenChange = (value: 'NUEVO' | 'RECURRENTE_PRE_SISTEMA') => {
    setUserForm((current) => (current ? { ...current, origen: value } : current))
    setFieldErrors((current) => ({ ...current, origen: '' }))
    setSubmitError(null)
  }

  /**
   * Fires when `primerNombre` or `apellidoPaterno` loses focus. Seeding the
   * username on blur — not on every keystroke — avoids the slug getting
   * frozen mid-typing (e.g. "Juan" + "G" producing "juang" before the
   * admin finishes the last name). Only fills when username is empty AND
   * CI is empty; a manual edit to the field is preserved.
   */
  const handleNameBlur = () => {
    if (!userForm) return
    if (userForm.ci) return
    if (userForm.username) return
    if (!userForm.primerNombre || !userForm.apellidoPaterno) return
    const slug = buildUsernameFromName(userForm.primerNombre, userForm.apellidoPaterno)
    if (!slug) return
    setUserForm((current) => (current ? { ...current, username: slug } : current))
  }

  const handleOperationChange = (event: ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) => {
    if (!operationForm) return
    const { name, value } = event.target
    const nextValue =
      name === 'cuotasTotales' || name === 'sesionesTotales'
        ? Number(value || 0)
        : value

    const nextForm: ProspectConversionOperationData = {
      ...operationForm,
      [name]: nextValue,
    }

    if (name === 'cuotasTotales') {
      nextForm.fechasVencimientoCuotas = buildDueDateList(
        Number(value || 0),
        operationForm.fechasVencimientoCuotas,
      )
    }

    if (name === 'serviceConfigId' && data) {
      const nextService = data.serviceConfigs.find((item) => String(item.id) === value)
      if (nextService) {
        nextForm.precioTotal = nextService.basePrice
      }
    }

    setOperationForm(nextForm)
    setFieldErrors((current) => ({ ...current, [name]: '' }))
    setSubmitError(null)
  }

  const updateDueDate = (index: number, value: string) => {
    if (!operationForm) return
    const nextDueDates = [...operationForm.fechasVencimientoCuotas]
    nextDueDates[index] = value
    setOperationForm({
      ...operationForm,
      fechasVencimientoCuotas: nextDueDates,
    })
    setFieldErrors((current) => ({
      ...current,
      [`fechasVencimientoCuotas.${index}`]: '',
      fechasVencimientoCuotas: '',
    }))
    setSubmitError(null)
  }

  const handleMedicalChange = (event: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
    if (!medicalForm) return
    const { name, value, type } = event.target
    setMedicalForm({
      ...medicalForm,
      [name]: type === 'checkbox' ? (event.target as HTMLInputElement).checked : value,
    })
    setSubmitError(null)
  }

  const handleMedicalDocumentChange = (event: ChangeEvent<HTMLInputElement>) => {
    const selected = Array.from(event.target.files || [])
    const { files, error } = mergeDocumentFiles(medicalDocumentFiles, selected)
    setMedicalDocumentFiles(files)
    setFieldErrors((current) => ({
      ...current,
      documentoFicha: error,
    }))
    setSubmitError(null)
    // Se vacia el input para que volver a elegir el mismo archivo vuelva a
    // disparar el evento (el navegador no repite el change si no cambia).
    event.target.value = ''
  }

  const handleRemoveMedicalDocument = (index: number) => {
    setMedicalDocumentFiles((current) => current.filter((_, position) => position !== index))
    setFieldErrors((current) => ({
      ...current,
      documentoFicha: '',
    }))
    setSubmitError(null)
  }

  const updateAntecedente = (index: number, key: keyof ProspectConversionAntecedente, value: string) => {
    if (!medicalForm) return
    const nextItems = [...medicalForm.antecedentes]
    nextItems[index] = { ...nextItems[index], [key]: value }
    setMedicalForm({ ...medicalForm, antecedentes: nextItems })
  }

  const updateImplante = (index: number, key: keyof ProspectConversionImplante, value: string) => {
    if (!medicalForm) return
    const nextItems = [...medicalForm.implantes]
    nextItems[index] = { ...nextItems[index], [key]: value }
    setMedicalForm({ ...medicalForm, implantes: nextItems })
  }

  const updateCirugia = (index: number, key: keyof ProspectConversionCirugia, value: string) => {
    if (!medicalForm) return
    const nextItems = [...medicalForm.cirugias]
    nextItems[index] = { ...nextItems[index], [key]: value }
    setMedicalForm({ ...medicalForm, cirugias: nextItems })
  }

  const updateFieldResponse = (fieldId: number, updater: (current: ProspectConversionFieldResponse) => ProspectConversionFieldResponse) => {
    if (!medicalForm) return
    const currentValue = medicalForm.fieldResponses[String(fieldId)] || emptyFieldResponse()
    setMedicalForm({
      ...medicalForm,
      fieldResponses: {
        ...medicalForm.fieldResponses,
        [String(fieldId)]: updater(currentValue),
      },
    })
  }

  const updateAnalisisField = (
    key: 'tipoPielId' | 'gradoDeshidratacionId' | 'grosorPielId',
    value: string,
  ) => {
    if (!medicalForm) return
    setMedicalForm({
      ...medicalForm,
      analisisEstetico: {
        ...medicalForm.analisisEstetico,
        [key]: value,
      },
    })
    setFieldErrors((current) => ({
      ...current,
      [`analisisEstetico.${key}`]: '',
    }))
    setSubmitError(null)
  }

  const togglePatologia = (patologiaId: number, checked: boolean) => {
    if (!medicalForm) return
    const currentIds = medicalForm.analisisEstetico.patologiaIds
    setMedicalForm({
      ...medicalForm,
      analisisEstetico: {
        ...medicalForm.analisisEstetico,
        patologiaIds: checked
          ? [...currentIds, patologiaId]
          : currentIds.filter((item) => item !== patologiaId),
      },
    })
    setFieldErrors((current) => ({
      ...current,
      'analisisEstetico.patologiaIds': '',
    }))
    setSubmitError(null)
  }

  const updateAlergiaProducto = (index: number, value: string) => {
    if (!medicalForm) return
    const currentList = medicalForm.analisisEstetico.alergiasProductos || []
    if (index < 0 || index >= currentList.length) return
    const nextList = [...currentList]
    nextList[index] = value
    setMedicalForm({
      ...medicalForm,
      analisisEstetico: {
        ...medicalForm.analisisEstetico,
        alergiasProductos: nextList,
      },
    })
    setFieldErrors((current) => ({
      ...current,
      [`analisisEstetico.alergiasProductos.${index}`]: '',
    }))
    setSubmitError(null)
  }

  const handleSaveStep1 = async (event: FormEvent) => {
    event.preventDefault()
    if (!userForm) return

    resetFeedback()
    // Direct-mode origin radio is required per the
    // ``admin-prospect-conversion › Step 1 ReadOnly Behavior Per Mode``
    // spec. Block the save with a `origen` field error so the wizard
    // stays on step 1 instead of bouncing off the backend's unknown-
    // value 400 (and so the highlighted control matches the spec's
    // "Direct step 1 blocks advancing without an origin choice"
    // scenario). Prospect and reactivation never carry ``origen``.
    if (isDirect && !userForm.origen) {
      setFieldErrors({ origen: 'Selecciona si el cliente ya fue paciente de la clínica.' })
      return
    }
    if ((!userForm.hasPassword && !password) || (password && password !== confirmPassword)) {
      setFieldErrors({
        password:
          !userForm.hasPassword && !password
            ? 'Debes definir una contraseña para la nueva cuenta.'
            : 'La confirmación de contraseña no coincide.',
      })
      return
    }

    setIsSaving(true)
    try {
      const response = isReactivation
        ? await saveAdminClientReactivationUserStep(clientId, { ...userForm, password: password || undefined })
        : isDirect
          ? await requireDirectDraftId(directDraftId, () =>
              saveAdminDirectClientUserStep(directDraftId as number, { ...userForm, password: password || undefined }),
            )
          : await saveAdminProspectConversionUserStep(prospectId, { ...userForm, password: password || undefined })
      applyResponse(response)
      setPassword('')
      setConfirmPassword('')
      setActiveStep(2)
    } catch (requestError) {
      if (requestError instanceof Error && 'fieldErrors' in requestError) {
        const maybeFieldErrors = (requestError as Error & { fieldErrors?: FieldErrors }).fieldErrors
        if (maybeFieldErrors) {
          setFieldErrors(maybeFieldErrors)
        }
      }
      setSubmitError(requestError instanceof Error ? requestError.message : 'No se pudo guardar el paso 1.')
    } finally {
      setIsSaving(false)
    }
  }

  const handleSaveStep2 = async (event: FormEvent) => {
    event.preventDefault()
    if (!operationForm) return

    const finalForm = {
      ...operationForm,
      fechaInicio: today
    }

    resetFeedback()
    setIsSaving(true)
    try {
      const response = isReactivation
        ? await saveAdminClientReactivationOperationStep(clientId, finalForm)
        : isDirect
          ? await requireDirectDraftId(directDraftId, () =>
              saveAdminDirectClientOperationStep(directDraftId as number, finalForm),
            )
          : await saveAdminProspectConversionOperationStep(prospectId, finalForm)
      applyResponse(response)
      setActiveStep(3)
    } catch (requestError) {
      if (requestError instanceof Error && 'fieldErrors' in requestError) {
        const maybeFieldErrors = (requestError as Error & { fieldErrors?: FieldErrors }).fieldErrors
        if (maybeFieldErrors) {
          setFieldErrors(maybeFieldErrors)
        }
      }
      setSubmitError(requestError instanceof Error ? requestError.message : 'No se pudo guardar el paso 2.')
    } finally {
      setIsSaving(false)
    }
  }

  const handleSaveStep3 = async (event: FormEvent) => {
    event.preventDefault()
    if (!medicalForm) return

    resetFeedback()

    // El documento escaneado ya no es obligatorio: la ficha se puede
    // cerrar sin el PDF (el backend lo acepta y, si viene, lo valida).

    setIsSaving(true)
    try {
      const saveResponse = isReactivation
        ? await saveAdminClientReactivationMedicalStep(clientId, medicalForm, medicalDocumentFiles)
        : isDirect
          ? await requireDirectDraftId(directDraftId, () =>
              saveAdminDirectClientMedicalStep(directDraftId as number, medicalForm, medicalDocumentFiles),
            )
          : await saveAdminProspectConversionMedicalStep(prospectId, medicalForm, medicalDocumentFiles)
      applyResponse(saveResponse)
      setActiveStep(4)
    } catch (requestError) {
      if (requestError instanceof Error && 'fieldErrors' in requestError) {
        const maybeFieldErrors = (requestError as Error & { fieldErrors?: FieldErrors }).fieldErrors
        if (maybeFieldErrors) {
          setFieldErrors(maybeFieldErrors)
        }
      }
      setSubmitError(requestError instanceof Error ? requestError.message : 'No se pudo guardar el paso 3.')
    } finally {
      setIsSaving(false)
    }
  }

  const handleConfirmCapture = async (): Promise<{
    success: boolean
    errorMessage?: string
    calidadCaptura?: number
  }> => {
    resetFeedback()
    // When the build flag is on, the wizard must skip the capture
    // round-trip entirely. We still mark the local step as "captured"
    // so the existing UX (continue / finalize) stays usable. The
    // backend finalize handler skips the biometric upsert in this
    // mode, so an empty template is acceptable.
    if (biometricSuspended) {
      setBiometricForm((current) => ({
        ...current,
        provider: current.provider || 'DIGITAL_PERSONA',
        template: '',
        quality: 0,
        deviceSerial: '',
        capturedAt: new Date().toISOString(),
        consentAccepted: current.consentAccepted,
      }))
      setBiometricStatus('Captura omitida: huella biometrica suspendida.')
      return { success: true }
    }
    setBiometricStatus('Capturando huella en el lector DigitalPersona 4500...')
    /**
     * Phase 2A DP4500 enroll — best-effort sidecar to the legacy
     * DigitalPersona capture. Mints the user_external_id UUID the
     * workstation will sign against for every subsequent cita
     * check-in (Phase 2B). The legacy capture stays the source of
     * truth for step 4 today; any failure here MUST NOT block the
     * operator — the UUID is persisted in `biometricForm.externalId`
     * regardless so the backend finalize handler can retry the
     * enrollment on its own time.
     *
     * Template bytes are intentionally empty for now: real DP4500
     * template acquisition is Phase 4 (the host-app integration
     * design §Q1 decision). We are exercising the wire contract
     * (pubkey enroll + UUID mint + server ack), not the fingerprint
     * image transport.
     *
     * Returns `true` on full success, `false` if the enroll was
     * deferred (network down, 503, etc.). The caller decides which
     * status string to surface to the operator based on this flag.
     *
     * Declared at function scope (not inside the `try`) so the
     * `catch` recovery for NO_AGENT can mint a UUID + enroll the
     * DP4500 sidecar when the legacy endpoint reports no reader
     * configured for this sucursal. That branch exercises the
     * Phase 2A4 wire contract end-to-end in dev where the
     * physical DigitalPersona reader is not installed.
     */
    const enrollDp4500 = async (externalId: string): Promise<boolean> => {
      try {
        const signingKey = await ensureSigningKey()
        const digest = await crypto.subtle.digest('SHA-256', signingKey.publicKeyRaw)
        const fingerprintHex = Array.from(new Uint8Array(digest))
          .map((byte) => byte.toString(16).padStart(2, '0'))
          .join('')
        // Phase 3: capture a real fingerprint sample via the
        // vendorized DigitalPersona Web SDK. On success the template
        // bytes replace the Phase 2A4 empty-string placeholder; on
        // `BiometricHardwareError` (no reader / WebChannel host
        // down / SDK init failure) we fall through with `templateB64`
        // = '' so the legacy enroll endpoint still receives a valid
        // request — the Phase 2A4 NO_AGENT dev path remains intact.
        // On `BiometricQualityTooLow` we surface the retry hint to
        // the operator and abort the enroll.
        let templateB64 = ''
        if (!biometricSuspended) {
          try {
            const captured = await captureFingerprint()
            templateB64 = captured.templateB64
          } catch (captureErr) {
            if (captureErr instanceof BiometricQualityTooLow) {
              setBiometricStatus('Calidad insuficiente. Vuelve a intentarlo.')
              return false
            }
            // BiometricHardwareError (or any other capture-time
            // error) → fall through with templateB64 = ''. The wire
            // contract for `enrollIdentity` already supports empty
            // templates (Phase 2A4 placeholder); the NO_AGENT path
            // below (lines 842-859) is the dev escape hatch when the
            // legacy endpoint itself reports no reader.
            if (!(captureErr instanceof BiometricHardwareError)) {
              // Unknown capture error: log + fall through with empty
              // template so the wizard step stays unblocked.
              console.warn('captureFingerprint() fallo:', captureErr)
            }
          }
        }
        await enrollIdentity(externalId, templateB64, signingKey, fingerprintHex, 'DP_PROPRIETARY')
        return true
      } catch {
        // Best-effort: swallow so the wizard step stays unblocked.
        // `externalId` is already preserved in `biometricForm` for
        // finalize to retry the enroll later.
        return false
      }
    }
    try {
      if (isReactivation) {
        const existingClientId = Number(clientId)
        if (!Number.isFinite(existingClientId)) {
          const message = 'No se pudo determinar el cliente para la captura.'
          setBiometricStatus(message)
          return { success: false, errorMessage: message }
        }
        const result = await biometricEnrollInit(existingClientId, {
          consentimiento_aceptado: biometricForm.consentAccepted,
        })
        const externalId = crypto.randomUUID()
        const dp4500Enrolled = await enrollDp4500(externalId)
        setBiometricForm({
          provider: 'DIGITAL_PERSONA',
          template: `digital-persona-${result.huella_id}`,
          quality: result.calidad_captura,
          deviceSerial: result.device_serial,
          capturedAt: new Date().toISOString(),
          consentAccepted: biometricForm.consentAccepted,
          externalId,
        })
        setBiometricStatus(
          dp4500Enrolled
            ? `Huella capturada con calidad ${result.calidad_captura}.`
            : 'Captura legacy OK; enroll DP4500 diferido.',
        )
        return { success: true, calidadCaptura: result.calidad_captura }
      }

      // Prospect path: capture against the prospect before it has a
      // cliente row. The finalize handler re-attaches the row to the
      // newly-created cliente atomically.
      const prospectIdValue = Number(prospectId)
      if (!Number.isFinite(prospectIdValue)) {
        const message = 'No se pudo determinar el prospecto para la captura.'
        setBiometricStatus(message)
        return { success: false, errorMessage: message }
      }
      const result = await biometricProspectoEnrollInit(prospectIdValue, {
        consentimiento_aceptado: biometricForm.consentAccepted,
      })
      const externalId = crypto.randomUUID()
      const dp4500Enrolled = await enrollDp4500(externalId)
      setBiometricForm({
        provider: 'DIGITAL_PERSONA',
        template: `digital-persona-${result.huella_id}`,
        quality: result.calidad_captura,
        deviceSerial: result.device_serial,
        capturedAt: new Date().toISOString(),
        consentAccepted: biometricForm.consentAccepted,
        externalId,
      })
      setBiometricStatus(
        dp4500Enrolled
          ? `Huella capturada con calidad ${result.calidad_captura}.`
          : 'Captura legacy OK; enroll DP4500 diferido.',
      )
      return { success: true, calidadCaptura: result.calidad_captura }
    } catch (requestError) {
      const message =
        requestError instanceof Error
          ? requestError.message
          : 'No se pudo capturar la huella.'
      // Phase 2A4 dev recovery: when the legacy enroll endpoint reports
      // that no reader is configured for this sucursal (NO_AGENT), the
      // physical DigitalPersona 4500 is simply not installed in dev —
      // that is expected, not an operator error. We still want to
      // exercise the DP4500 sidecar end-to-end (UUID mint + pubkey
      // enroll + server ack), so we mint the externalId, run the
      // sidecar, and report success. For Phase 2A4 the legacy capture
      // is not the source of truth — real template acquisition is
      // Phase 4 (host-app integration design §Q1).
      if (message.includes('No hay ningun lector')) {
        const externalId = crypto.randomUUID()
        const dp4500Enrolled = await enrollDp4500(externalId)
        setBiometricForm({
          provider: 'DIGITAL_PERSONA',
          template: '',
          quality: 0,
          deviceSerial: '',
          capturedAt: new Date().toISOString(),
          consentAccepted: biometricForm.consentAccepted,
          externalId,
        })
        setBiometricStatus(
          dp4500Enrolled
            ? 'DP4500 enroll OK; legacy omitido (sin lector).'
            : 'Captura legacy omitida (sin lector); enroll DP4500 diferido.',
        )
        return { success: true }
      }
      setSubmitError(message)
      setBiometricStatus(message)
      return { success: false, errorMessage: message }
    }
  }

  const handleOpenBiometricModal = () => {
    resetFeedback()
    setBiometricModalOpen(true)
  }

  const handleCloseBiometricModal = () => {
    setBiometricModalOpen(false)
  }

  const handleSaveBiometricStep = async (event: FormEvent) => {
    event.preventDefault()

    resetFeedback()
    // While the build flag is on we deliberately skip capture; an
    // empty template is the explicit contract for the suspended
    // finalize path. We still write the step so the wizard advances.
    if (!biometricForm.template && !biometricSuspended && !biometricForm.externalId) {
      setFieldErrors({ template: 'Debes capturar la huella biometrica antes de continuar.' })
      return
    }
    setIsSaving(true)
    try {
      const biometricResponse = isReactivation
        ? await saveAdminClientReactivationBiometricStep(clientId, biometricForm)
        : isDirect
          ? await requireDirectDraftId(directDraftId, () =>
              saveAdminDirectClientBiometricStep(directDraftId as number, biometricForm),
            )
          : await saveAdminProspectConversionBiometricStep(prospectId, biometricForm)
      applyResponse(biometricResponse)
      setActiveStep(5)
    } catch (requestError) {
      if (requestError instanceof Error && 'fieldErrors' in requestError) {
        const maybeFieldErrors = (requestError as Error & { fieldErrors?: FieldErrors }).fieldErrors
        if (maybeFieldErrors) {
          setFieldErrors(maybeFieldErrors)
        }
      }
      setSubmitError(requestError instanceof Error ? requestError.message : 'No se pudo guardar la biometria.')
    } finally {
      setIsSaving(false)
    }
  }

  const handleFinalize = async (event: FormEvent) => {
    event.preventDefault()
    resetFeedback()
    if (shouldRegisterFirstPayment && !firstPaymentAmount) {
      setFieldErrors({ primerPagoMonto: 'No se pudo calcular el monto del primer pago.' })
      return
    }

    const shouldContinue = await confirm({
      title: 'Confirmar finalizacion',
      message: '¿Estás seguro de que toda la información es correcta para finalizar el proceso?',
      tone: 'warning',
    })
    if (!shouldContinue) {
      return
    }
    setIsSaving(true)
    try {
      const firstPaymentPayload = shouldRegisterFirstPayment
        ? {
            paymentMethod: firstPaymentMethod,
            montoFisico: firstPaymentFisico || undefined,
            montoVirtual: firstPaymentVirtual || undefined,
            receiptFile: firstPaymentReceipt,
            amount: firstPaymentAmount,
            details: firstPaymentDetails,
          }
        : undefined
      const finalizeResponse = isReactivation
        ? await finalizeAdminClientReactivation(clientId, medicalDocumentFiles, firstPaymentPayload)
        : isDirect
          ? await requireDirectDraftId(directDraftId, () =>
              finalizeAdminDirectClientCreation(
                directDraftId as number,
                medicalDocumentFiles,
                firstPaymentPayload,
              ),
            )
          : await finalizeAdminProspectConversion(prospectId, medicalDocumentFiles, firstPaymentPayload)
      const notificationTitle = isReactivation
        ? 'Reactivación exitosa'
        : isDirect
          ? 'Creación exitosa'
          : 'Conversión exitosa'
      showNotification({
        title: notificationTitle,
        message: `${finalizeResponse.detail} Cliente: ${finalizeResponse.client.name}. Operación: ${finalizeResponse.operation.procedure}.`,
        tone: 'success',
        duration: 6000,
      })
      const successRoute = isReactivation
        ? `/cms/clientes/${clientId}`
        : isDirect
          ? '/cms/clientes'
          : '/cms/prospectos'
      navigate(successRoute, {
        replace: true,
      })
    } catch (requestError) {
      if (requestError instanceof Error && 'fieldErrors' in requestError) {
        const maybeFieldErrors = (requestError as Error & { fieldErrors?: FieldErrors }).fieldErrors
        if (maybeFieldErrors) {
          setFieldErrors(maybeFieldErrors)
        }
      }
      setSubmitError(requestError instanceof Error ? requestError.message : 'No se pudo finalizar la conversion.')
    } finally {
      setIsSaving(false)
    }
  }

  const handleCancelDraft = async () => {
    if (isSaving || isCancelling) return

    const shouldCancel = await confirm({
      title: 'Cancelar conversion',
      message: 'Se eliminara todo el borrador de conversion guardado hasta ahora. ¿Deseas continuar?',
      tone: 'danger',
    })

    if (!shouldCancel) {
      return
    }

resetFeedback()
      setIsCancelling(true)
    try {
      if (isReactivation) {
        await cancelAdminClientReactivation(clientId)
      } else if (isDirect) {
        await requireDirectDraftId(directDraftId, () =>
          cancelAdminDirectClientConversion(directDraftId as number),
        )
      } else {
        await cancelAdminProspectConversion(prospectId)
      }
      showNotification({
        title: 'Borrador descartado',
        message: 'El borrador de conversion fue cancelado correctamente.',
        tone: 'info',
      })
      const cancelRoute = isReactivation
        ? `/cms/clientes/${clientId}`
        : isDirect
          ? '/cms/clientes'
          : '/cms/prospectos'
      navigate(cancelRoute, {
        replace: true,
      })
    } catch (requestError) {
      setSubmitError(
        requestError instanceof Error
          ? requestError.message
          : 'No se pudo cancelar la conversion.',
      )
    } finally {
      setIsCancelling(false)
    }
  }

  return {
    data,
    isLoading,
    error,
    isSaving,
    isCancelling,
    submitError,
    fieldErrors,
    activeStep,
    setActiveStep,
    password,
    confirmPassword,
    showPassword,
    showConfirmPassword,
    setPassword,
    setConfirmPassword,
    setShowPassword,
    setShowConfirmPassword,
    userForm,
    operationForm,
    medicalForm,
    setMedicalForm,
    biometricForm,
    biometricStatus,
    biometricModalOpen,
    biometricModalSubjectName:
      data?.prospect?.name
      ?? data?.client?.name
      ?? (userForm ? `${userForm.primerNombre} ${userForm.apellidoPaterno}`.trim() : '')
      ?? '',
    biometricSuspended,
    medicalDocumentFiles,
    paymentQrImageUrl,
    qrModalOpen,
    shouldRegisterFirstPayment,
    firstPaymentReceipt,
    firstPaymentDetails,
    firstPaymentMethod,
    firstPaymentFisico,
    firstPaymentVirtual,
    setShouldRegisterFirstPayment,
    setFirstPaymentReceipt,
    setFirstPaymentDetails,
    setFirstPaymentMethod,
    setFirstPaymentFisico,
    setFirstPaymentVirtual,
    setQrModalOpen,
    selectedService,
    firstPaymentAmount,
    today,
    hasPassword,
    handleUserChange,
    handleOrigenChange,
    handleNameBlur,
    handleOperationChange,
    updateDueDate,
    handleMedicalChange,
    handleMedicalDocumentChange,
    handleRemoveMedicalDocument,
    updateAntecedente,
    updateImplante,
    updateCirugia,
    updateFieldResponse,
    updateAnalisisField,
    togglePatologia,
    updateAlergiaProducto,
    handleSaveStep1,
    handleSaveStep2,
    handleSaveStep3,
    handleOpenBiometricModal,
    handleCloseBiometricModal,
    handleConfirmCapture,
    handleSaveBiometricStep,
    handleFinalize,
    handleCancelDraft,
    canGoToStep,
    applyResponse,
    resetFeedback,
    ConfirmDialogModal,
  }
}
