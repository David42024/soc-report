from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from scripts.vcdb import DATASET, MAPPING, FieldResolution
from scripts.vcdb_review import (Adjudication, FieldReviewForm, ReviewForm, freeze, freeze_fields, initialize,
                                 make_packet, review_template, select)


class ReviewWorkflowTests(TestCase):
    def test_field_reviews_preserve_missing_references_and_adjudication(self):
        key = str(uuid4())
        url = "https://example.test/test-case"
        queue = {"dataset": DATASET, "status": "draft_for_independent_review",
                 "sampling": "Muestra de prueba con campañas independientes.", "cases": [{"source_id": key}]}
        eligible = {key: {"suggested_partition": "holdout_candidate", "source_urls": [url]}}
        prepared = initialize(queue)
        prepared["cases"][0].update(disposition="include", source_url=url, group="campana-ejemplo",
                                    source_stage="initial_public_report", redaction_reviewed=True, titulo="Aviso sospechoso",
                                    descripcion="El correo falso pedía confirmar credenciales. El impacto todavía está en revisión.")
        packet = make_packet(queue, prepared, eligible, rubric_sha256="a" * 64)
        template = review_template(packet)

        def form(name, severity, quote="impacto todavía está en revisión"):
            return FieldReviewForm.model_validate({**template, "reviewer": name, "reviewed_at": "2026-11-24T13:00:00Z",
                "cases": [{"source_id": key, "fields": {
                    "tipo": {"status": "etiquetado", "value": "phishing", "quote": "correo falso", "note": "Engaño por correo."},
                    "severidad": {"status": "etiquetado", "value": severity, "quote": quote, "note": "Impacto bajo revisión."},
                    "activo_afectado": {"status": "ausente", "note": "Carece de activo identificado."}}}]})

        first, second = form("Analista Uno", "media"), form("Analista Dos", "alta")
        with self.assertRaisesRegex(ValueError, "campos discrepantes"):
            freeze_fields(packet, first, second, {}, eligible)
        resolution = FieldResolution.model_validate({"adjudicator": "Analista Uno", "decided_at": "2026-11-24T14:00:00Z",
            "decision": {"status": "insuficiente", "note": "No se verificó el alcance del impacto."}})
        with self.assertRaisesRegex(ValueError, "otra persona"):
            freeze_fields(packet, first, second, {key: {"severidad": resolution}}, eligible)
        decision = {key: {"severidad": resolution.model_copy(update={"adjudicator": "Tercera persona"})}}
        with self.assertRaisesRegex(ValueError, "existir literalmente"):
            freeze_fields(packet, form("Analista Uno", "media", "fragmento inventado"), second, decision, eligible)
        sample, disputed = freeze_fields(packet, first, second, decision, eligible)
        self.assertEqual(disputed, 1)
        self.assertEqual(sample.counts_by_target(), {"tipo": {"phishing": 1}, "severidad": {}, "activo_afectado": {}})
        self.assertEqual(sample.statuses_by_target(), {"tipo": {"etiquetado": 1}, "severidad": {"insuficiente": 1},
                                                       "activo_afectado": {"ausente": 1}})
        packet["rubric_sha256"] = "b" * 64
        with self.assertRaisesRegex(ValueError, "paquete congelado"):
            freeze_fields(packet, first, second, decision, eligible)

    def test_development_selection_excludes_reserved_urls_even_under_other_ids(self):
        labels = sorted(set(MAPPING.values()))
        eligible = {}
        for i, label in enumerate(labels):
            for name, url in (("candidate", f"https://example.org/unique/{i}"), ("shared", "https://example.org/reserved")):
                key = f"{name}-{i}"
                eligible[key] = {"source_id": key, "source_urls": [url], "suggested_types": [label],
                                 "vcdb_record": f"{key}.json", "incident_date_parts": {}}
        queue = {"dataset": DATASET, "status": "draft_for_independent_review",
                 "cases": [{"source_id": "shared-0", "source_urls": ["https://example.org/reserved"]}]}
        with patch("scripts.vcdb_review.exposed", return_value=(set(), set())):
            draft = select(eligible, 1, "seed", reserved_queue=queue)
        self.assertEqual(draft["status"], "draft_for_development_review")
        self.assertEqual({item["source_id"] for item in draft["cases"]}, {f"candidate-{i}" for i in range(len(labels))})
        self.assertEqual(len(draft["excluded_reserve_sha256"]), 64)
        with self.assertRaisesRegex(ValueError, "cola reservada"):
            initialize(draft)

    def test_review_binds_both_label_sets_to_the_frozen_text(self):
        included, excluded = str(uuid4()), str(uuid4())
        url = "https://example.com/incident"
        queue = {"dataset": DATASET, "status": "draft_for_independent_review",
                 "sampling": "Muestra de prueba con campañas independientes.",
                 "cases": [{"source_id": included}, {"source_id": excluded}]}
        eligible = {included: {"suggested_partition": "holdout_candidate", "source_urls": [url]}}
        preparation = initialize(queue)
        with self.assertRaisesRegex(ValueError, "2 casos"):
            make_packet(queue, preparation, eligible)
        preparation["cases"][0].update(
            disposition="include", source_url=url, group="example-campaign",
            source_stage="initial_public_report", redaction_reviewed=True, titulo="Aviso falso",
            descripcion="El mensaje engañoso solicitaba confirmar la cuenta mediante un enlace.",
        )
        preparation["cases"][1].update(disposition="exclude", exclusion_reason="Duplicado de campaña.")
        packet = make_packet(queue, preparation, eligible)
        self.assertEqual(set(packet["excluded"]), {excluded})
        template = review_template(packet)
        self.assertEqual(template["cases"], [{"source_id": included, "tipo": None}])
        first = ReviewForm.model_validate({**template, "reviewer": "Analista A",
                                          "cases": [{"source_id": included, "tipo": "phishing"}]})
        second = ReviewForm.model_validate({**template, "reviewer": "Analista B",
                                           "cases": [{"source_id": included, "tipo": "fraude"}]})
        with self.assertRaisesRegex(ValueError, "dos revisores"):
            freeze(packet, first, first, {}, eligible)
        with self.assertRaisesRegex(ValueError, "discrepancias"):
            freeze(packet, first, second, {}, eligible)
        resolution = {included: Adjudication(tipo="phishing", reason="El enlace de captura prevalece en la adjudicación.")}
        sample, disputed = freeze(packet, first, second, resolution, eligible)
        self.assertEqual((sample.stage, disputed, sample.cases[0].tipo), ("holdout", 1, "phishing"))
        self.assertEqual([item.tipo for item in sample.cases[0].reviews], ["phishing", "fraude"])
        packet["cases"][included]["descripcion"] += " Cambiada después de la revisión."
        with self.assertRaisesRegex(ValueError, "paquete congelado"):
            freeze(packet, first, second, resolution, eligible)
