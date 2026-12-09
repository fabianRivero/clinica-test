"""Tests for the documents kept by the conversion wizard's draft.

The draft stored the uploaded file in a single ``FileField``; each document
is now a row of ``ProspectoConversionBorradorDocumento``.
"""

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from customers.models import (
    ProspectoConversionBorrador,
    ProspectoConversionBorradorDocumento,
)


class BorradorDocumentosTests(TestCase):
    def setUp(self):
        self.borrador = ProspectoConversionBorrador.objects.create()

    def test_a_draft_can_hold_several_documents(self):
        primero = ProspectoConversionBorradorDocumento.objects.create(
            borrador=self.borrador,
            archivo=SimpleUploadedFile("consentimiento.pdf", b"%PDF-1.4"),
            orden=1,
        )
        segundo = ProspectoConversionBorradorDocumento.objects.create(
            borrador=self.borrador,
            archivo=SimpleUploadedFile("analisis.jpg", b"\xff\xd8\xff"),
            orden=2,
        )

        self.assertEqual(self.borrador.documentos.count(), 2)
        self.assertEqual(
            list(self.borrador.documentos.order_by("orden").values_list("id", flat=True)),
            [primero.pk, segundo.pk],
        )

    def test_deleting_the_draft_deletes_its_documents(self):
        ProspectoConversionBorradorDocumento.objects.create(
            borrador=self.borrador, archivo=SimpleUploadedFile("a.pdf", b"a")
        )
        self.assertEqual(ProspectoConversionBorradorDocumento.objects.count(), 1)

        self.borrador.delete()

        self.assertEqual(ProspectoConversionBorradorDocumento.objects.count(), 0)

    def test_the_legacy_single_document_column_is_gone(self):
        """The single-document column was removed in migration 0021."""
        self.assertFalse(
            any(
                field.name == "documento_pdf"
                for field in ProspectoConversionBorrador._meta.get_fields()
            )
        )
