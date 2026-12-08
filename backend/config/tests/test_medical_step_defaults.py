"""Tests for the defaults of the medical step (step 3 of the wizard).

The step used to demand an answer for EVERY field of the medical-record
template, no matter what the ``requerido`` flag said: 13 questions for a
depilation, 9 for a tattoo removal. These tests pin the new contract:

* a field that is not required and has no default stays empty;
* a field that is not required but has a default is completed by the system;
* a field that IS required still blocks the step;
* the three shared analysis catalogs fall back to their neutral default;
* the ficha date falls back to today.
"""

from datetime import date

from django.test import TestCase

from catalogs.models import (
    GradoDeshidratacion,
    GrupoOpciones,
    GrosorPiel,
    OpcionCatalogo,
    ProcEstetico,
    ProcEsteticosTipo,
    Sector,
    ServicioConfig,
    TipoPiel,
    TipoServicio,
)
from clinical.models import FichaCampo, FichaSeccion
from config.prospect_conversion_views import (
    DEFAULT_GRADO_DESHIDRATACION_NOMBRE,
    DEFAULT_GROSOR_PIEL_NOMBRE,
    DEFAULT_TIPO_PIEL_NOMBRE,
    _validate_medical_step,
)


class MedicalStepDefaultsTests(TestCase):
    def setUp(self):
        # Las migraciones ya crean los sectores y los catalogos base: se
        # reutilizan en vez de duplicarlos.
        self.sector, _ = Sector.objects.get_or_create(
            codigo="DEP", defaults={"nombre": "Depilacion"}
        )
        self.tipo_proc = ProcEsteticosTipo.objects.create(tipo="Laser")
        self.proc = ProcEstetico.objects.create(
            tipo_p_estetico=self.tipo_proc, proceso="Depilacion laser"
        )
        self.tipo_servicio = TipoServicio.objects.create(tipo="Tratamiento estetico")
        self.servicio = ServicioConfig.objects.create(
            tipo_servicio=self.tipo_servicio,
            proc_estetico=self.proc,
            sector=self.sector,
            precio_base="750.00",
        )

        self.grupo = GrupoOpciones.objects.create(codigo="SI_NO", nombre="Si / No")
        self.opcion_no = OpcionCatalogo.objects.create(
            grupo=self.grupo, codigo="NO", nombre="No", valor="No", orden=2
        )

        self.seccion = FichaSeccion.objects.create(
            sector=self.sector, codigo="PUNTO_D", nombre="Evaluacion", orden=1
        )
        # A select with a default option.
        self.campo_select = FichaCampo.objects.create(
            seccion=self.seccion,
            codigo="BRONCEADO",
            etiqueta="Bronceado",
            tipo_campo=FichaCampo.TipoCampo.SELECCION,
            grupo_opciones=self.grupo,
            opcion_defecto=self.opcion_no,
            orden=1,
        )
        # A text field with a literal default.
        self.campo_texto = FichaCampo.objects.create(
            seccion=self.seccion,
            codigo="TIPO_DEPILACION",
            etiqueta="Tipo de depilacion",
            tipo_campo=FichaCampo.TipoCampo.TEXTO,
            valor_defecto_texto="Sin especificar",
            orden=2,
        )
        # A text field with no default at all.
        self.campo_sin_default = FichaCampo.objects.create(
            seccion=self.seccion,
            codigo="OBSERVACION",
            etiqueta="Observacion",
            tipo_campo=FichaCampo.TipoCampo.TEXTO,
            orden=3,
        )
        # A field the template marks as required.
        self.campo_requerido = FichaCampo.objects.create(
            seccion=self.seccion,
            codigo="FIRMA",
            etiqueta="Firma",
            tipo_campo=FichaCampo.TipoCampo.TEXTO,
            requerido=True,
            orden=4,
        )

        # The shared catalogs.
        self.tipo_piel, _ = TipoPiel.objects.get_or_create(
            nombre=DEFAULT_TIPO_PIEL_NOMBRE, defaults={"orden": 1}
        )
        self.grado, _ = GradoDeshidratacion.objects.get_or_create(
            nombre=DEFAULT_GRADO_DESHIDRATACION_NOMBRE, defaults={"orden": 1}
        )
        self.grosor, _ = GrosorPiel.objects.get_or_create(
            nombre=DEFAULT_GROSOR_PIEL_NOMBRE, defaults={"orden": 1}
        )

    def _payload(self, **overrides):
        payload = {
            "fechaFicha": "",
            "analisisEstetico": {
                "tipoPielId": "",
                "gradoDeshidratacionId": "",
                "grosorPielId": "",
                "patologiaIds": [],
                "alergiasProductos": [],
            },
            "antecedentes": [],
            "implantes": [],
            "cirugias": [],
            "fieldResponses": {},
        }
        payload.update(overrides)
        return payload

    def _payload_con_el_requerido_respondido(self):
        """The blank scenario: everything optional is blank, the required one is answered."""
        payload = self._payload()
        payload["fieldResponses"] = {
            str(self.campo_requerido.id): {
                "valueText": "Firmado en la clinica",
                "valueNumber": "",
                "valueDate": "",
                "valueBoolean": None,
                "detail": "",
                "optionIds": [],
            }
        }
        return payload

    def test_a_blank_step_is_accepted_and_the_defaults_are_written(self):
        medical_data, errors = _validate_medical_step(
            self._payload_con_el_requerido_respondido(), self.servicio
        )

        self.assertFalse(errors)
        self.assertIsNotNone(medical_data)
        responses = medical_data["fieldResponses"]

        # The select got its default option.
        self.assertEqual(responses[str(self.campo_select.id)]["optionIds"], [self.opcion_no.pk])
        # The text field got its literal default.
        self.assertEqual(
            responses[str(self.campo_texto.id)]["valueText"], "Sin especificar"
        )
        # The field with no default stays empty.
        self.assertNotIn(str(self.campo_sin_default.id), responses)

    def test_a_required_field_still_blocks_the_step(self):
        medical_data, errors = _validate_medical_step(self._payload(), self.servicio)

        self.assertIsNone(medical_data)
        self.assertIn(
            f"fieldResponses.{self.campo_requerido.id}.required", errors
        )
        self.assertIn("Debes completar el campo Firma.", errors[f"fieldResponses.{self.campo_requerido.id}.required"])

    def test_the_shared_catalogs_fall_back_to_their_default(self):
        medical_data, errors = _validate_medical_step(
            self._payload_con_el_requerido_respondido(), self.servicio
        )

        self.assertFalse(errors)
        analisis = medical_data["analisisEstetico"]
        self.assertEqual(analisis["tipoPielId"], str(self.tipo_piel.pk))
        self.assertEqual(analisis["gradoDeshidratacionId"], str(self.grado.pk))
        self.assertEqual(analisis["grosorPielId"], str(self.grosor.pk))

    def test_the_catalogs_the_professional_chooses_are_kept(self):
        otro_piel, _ = TipoPiel.objects.get_or_create(
            nombre="Grasa", defaults={"orden": 2}
        )

        payload = self._payload_con_el_requerido_respondido()
        payload["analisisEstetico"]["tipoPielId"] = str(otro_piel.pk)

        medical_data, errors = _validate_medical_step(payload, self.servicio)

        self.assertFalse(errors)
        self.assertEqual(medical_data["analisisEstetico"]["tipoPielId"], str(otro_piel.pk))

    def test_the_ficha_date_falls_back_to_today(self):
        medical_data, errors = _validate_medical_step(
            self._payload_con_el_requerido_respondido(), self.servicio
        )

        self.assertFalse(errors)
        self.assertEqual(medical_data["fechaFicha"], date.today().isoformat())

    def test_an_answered_field_is_never_overwritten_by_the_default(self):
        """What the professional answered wins over the default."""
        opcion_si = OpcionCatalogo.objects.create(
            grupo=self.grupo, codigo="SI", nombre="Si", valor="Si", orden=1
        )
        payload = self._payload_con_el_requerido_respondido()
        payload["fieldResponses"][str(self.campo_select.id)] = {
            "valueText": "",
            "valueNumber": "",
            "valueDate": "",
            "valueBoolean": None,
            "detail": "",
            "optionIds": [opcion_si.pk],
        }

        medical_data, errors = _validate_medical_step(payload, self.servicio)

        self.assertFalse(errors)
        responses = medical_data["fieldResponses"]
        self.assertEqual(responses[str(self.campo_select.id)]["optionIds"], [opcion_si.pk])
