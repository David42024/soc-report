"""Pinned VCDB input and the human-reviewed evaluation manifest."""
from collections import Counter, defaultdict
from datetime import timedelta
from hashlib import file_digest, sha256
import json
from pathlib import PurePosixPath
import re
from urllib.parse import urlsplit
from zipfile import ZipFile

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator
from typing import Literal
from uuid import UUID

from backend.classifier import Severidad, Tipo
from backend.report_input import ReportInput
from src.data.models import LabelField, SEVERITIES, TARGETS, TYPES, normalize_reference


REVISION = "f6f98c00f66ab35f5b49977a5852ce94a5bb31d1"
ARCHIVE_HASH = "3882cbd28f587a6a0d39a68b68e8bbf64652e91530ce2a1e8d5be64cc7e8f385"
REPOSITORY = "https://github.com/vz-risk/VCDB"
DATASET = {"repository": REPOSITORY, "revision": REVISION, "sha256": ARCHIVE_HASH, "license": "CC-BY-SA-4.0"}
SOURCE_PREFIX = f"{REPOSITORY}/blob/{REVISION}/data/json/validated/"
MAPPING = {
    ("social", "Phishing"): "phishing",
    ("malware", "Ransomware"): "malware",
    ("hacking", "Use of stolen creds"): "acceso_no_autorizado",
    ("misuse", "Privilege abuse"): "uso_indebido",
}
SENSITIVE = re.compile(
    r"https?://|[\w.+-]+@[\w.-]+\.[a-z]{2,}|\b(?:\d{1,3}\.){3}\d{1,3}\b"
    r"|\b(?:\d[ -]?){13,19}\b|\b(?:gsk_|sk-|AIza)[A-Za-z0-9_-]{12,}"
    r"|\b(?:password|token|contraseña|api.?key|secret)\s*[:=]\s*\S+",
    re.IGNORECASE,
)


def references(case):
    urls = []
    reference = re.sub(r",\s*(?=https?://)", " ", case.get("reference") or "")
    for value in re.findall(r"https?://[^\s;<>]+", reference):
        try:
            url = urlsplit(value)
            if url.hostname and not (url.username or url.password or url.query or url.fragment):
                urls.append(value)
        except ValueError:
            continue
    return sorted(set(urls))


def canonical_text(text):
    return sha256(" ".join(text.casefold().split()).encode()).hexdigest()


def index_archive(path):
    with path.open("rb") as handle:
        if file_digest(handle, "sha256").hexdigest() != ARCHIVE_HASH:
            raise ValueError("SHA-256 inesperado. Usa el ZIP de la revisión fijada de VCDB.")
    exclusions = Counter()
    ids = Counter()
    summaries = Counter()
    candidates = []
    with ZipFile(path) as archive:
        for name in archive.namelist():
            if not (name.endswith(".json") and "/data/json/validated/" in name):
                continue
            case = json.loads(archive.read(name))
            filename = PurePosixPath(name).name
            source_id = PurePosixPath(filename).stem.lower()
            internal_id = str(case["incident_id"]).strip().lower()
            ids[internal_id] += 1
            try:
                if str(UUID(source_id)) != source_id:
                    raise ValueError
            except ValueError:
                exclusions["identificador_de_archivo_no_canonico"] += 1
                continue
            if str(case.get("security_incident", "")).lower() != "confirmed":
                exclusions["no_confirmado"] += 1
                continue
            try:
                payload = ReportInput(titulo=f"Incidente público {source_id}", descripcion=case.get("summary"))
            except ValidationError:
                exclusions["resumen_fuera_de_contrato"] += 1
                continue
            urls = references(case)
            if not urls:
                exclusions["sin_url_publica_simple"] += 1
                continue
            action = case.get("action", {})
            labels = sorted({label for (category, term), label in MAPPING.items()
                             if term in action.get(category, {}).get("variety", [])})
            if not labels:
                exclusions["sin_etiqueta_inicial_en_el_alcance"] += 1
                continue
            digest = canonical_text(payload.descripcion)
            summaries[digest] += 1
            date = case.get("timeline", {}).get("incident", {})
            candidates.append((internal_id, digest, {
                "source_id": source_id, "vcdb_record": SOURCE_PREFIX + filename,
                "source_urls": urls, "incident_date_parts": date,
                "suggested_types": labels,
            }))
    eligible = {}
    for internal_id, digest, item in candidates:
        if ids[internal_id] > 1 or summaries[digest] > 1:
            exclusions["identificador_o_resumen_duplicado"] += 1
        else:
            eligible[item["source_id"]] = item

    # Preserve the earlier pilot's deterministic ranking. Review remains manual.
    groups = defaultdict(list)
    for item in eligible.values():
        if len(item["suggested_types"]) == 1:
            groups[item["suggested_types"][0]].append(item["source_id"])
    pilot = {source_id for group in groups.values() for source_id in sorted(
        group, key=lambda key: sha256(f"soc-fit-v1:{key}".encode()).hexdigest())[:8]}
    for key, item in eligible.items():
        item["suggested_partition"] = "pilot" if key in pilot else "holdout_candidate"
    return eligible, {
        "dataset": DATASET, "validated_files": ids.total(), "eligible": len(eligible),
        "exclusions": dict(exclusions), "single_suggested_type": {key: len(value) for key, value in sorted(groups.items())},
        "multiple_suggested_types": sum(len(item["suggested_types"]) > 1 for item in eligible.values()),
        "pilot_suggestions": len(pilot),
    }


class FieldDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True)
    status: Literal["etiquetado", "insuficiente", "ambiguo", "ausente"]
    value: str | None = Field(default=None, min_length=1, max_length=160)
    quote: str | None = Field(default=None, min_length=3, max_length=500)
    note: str = Field(min_length=8, max_length=500)

    def validate_for(self, field: LabelField, title: str, description: str) -> None:
        if self.status == "ausente" and field != "activo_afectado":
            raise ValueError("El estado ausente se reserva al activo afectado.")
        if self.status == "etiquetado":
            label = self.normalized(field)
            domain = TYPES if field == "tipo" else SEVERITIES if field == "severidad" else None
            if not label or len(label) > 160 or label == "__revision__" or not self.quote or (domain is not None and label not in domain):
                raise ValueError(f"La decisión de {field} requiere una etiqueta válida y una cita.")
            if SENSITIVE.search(label):
                raise ValueError(f"Protege la etiqueta de {field} antes de sellar la revisión.")
        elif self.value is not None:
            raise ValueError(f"El estado de {field} carece de una etiqueta evaluable.")
        if self.quote and self.quote not in title and self.quote not in description:
            raise ValueError(f"La cita de {field} debe existir literalmente en la entrada protegida.")
        if SENSITIVE.search(self.note):
            raise ValueError(f"Protege la nota de {field} antes de sellar la revisión.")

    def normalized(self, field: LabelField) -> str | None:
        return normalize_reference(field, self.value)


class FieldResolution(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True)
    adjudicator: str = Field(min_length=2, max_length=80)
    decided_at: AwareDatetime
    decision: FieldDecision


def resolution_required(left: FieldDecision, right: FieldDecision, field: LabelField) -> bool:
    return (left.status == "ambiguo" or right.status == "ambiguo"
            or (left.status, left.normalized(field)) != (right.status, right.normalized(field)))


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True)
    reviewer: str = Field(min_length=2, max_length=80)
    tipo: Tipo | None
    reviewed_at: AwareDatetime | None = None
    fields: dict[LabelField, FieldDecision] | None = None


class ReviewedCase(ReportInput):
    source_id: str = Field(pattern=r"^[0-9a-f-]{36}$")
    source_url: str
    group: str = Field(min_length=1, max_length=100)
    source_stage: Literal["initial_public_report", "retrospective_summary"]
    redaction_reviewed: Literal[True]
    tipo: Tipo | None
    severidad: Severidad | None = None
    activo_afectado: str | None = Field(default=None, max_length=160)
    reviews: list[Review] = Field(min_length=1, max_length=10)
    adjudication: str | None = Field(default=None, min_length=12, max_length=300)
    field_resolutions: dict[LabelField, FieldResolution] = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid_review(self):
        identities = {" ".join(review.reviewer.casefold().split()) for review in self.reviews}
        if len(identities) != len(self.reviews):
            raise ValueError("Los revisores deben ser distintos.")
        if SENSITIVE.search(self.titulo + "\n" + self.descripcion):
            raise ValueError("La entrada contiene un indicador de datos sensibles o un enlace. Revisa la redacción.")
        if any(review.fields is not None or review.reviewed_at is not None for review in self.reviews) or self.field_resolutions:
            self._validate_fields(identities)
        elif self.tipo is None or any(review.tipo is None for review in self.reviews):
            raise ValueError("El formato histórico requiere etiquetas de tipo.")
        elif any(review.tipo != self.tipo for review in self.reviews) and not self.adjudication:
            raise ValueError("Documenta cómo se resolvió la discrepancia de tipo.")
        return self

    def _validate_fields(self, identities: set[str]) -> None:
        if len(self.reviews) != 2 or any(review.fields is None or set(review.fields) != set(TARGETS)
                or review.reviewed_at is None or review.reviewed_at.utcoffset() != timedelta(0) for review in self.reviews):
            raise ValueError("Se requieren dos revisiones por campo completas y fechadas en UTC.")
        first, second = self.reviews
        for review in self.reviews:
            for field, decision in review.fields.items():
                decision.validate_for(field, self.titulo, self.descripcion)
            if review.tipo != review.fields["tipo"].normalized("tipo"):
                raise ValueError("El tipo de cada revisor debe coincidir con su decisión por campo.")
        required = {field for field in TARGETS if resolution_required(first.fields[field], second.fields[field], field)}
        if set(self.field_resolutions) != required:
            raise ValueError("La adjudicación debe cubrir exactamente los campos discrepantes o ambiguos.")
        for field, resolution in self.field_resolutions.items():
            if (" ".join(resolution.adjudicator.casefold().split()) in identities
                    or resolution.decided_at.utcoffset() != timedelta(0)
                    or resolution.decided_at < max(first.reviewed_at, second.reviewed_at)):
                raise ValueError("La adjudicación requiere otra persona y una fecha UTC posterior o igual a las revisiones.")
            resolution.decision.validate_for(field, self.titulo, self.descripcion)
            if resolution.decision.status == "ambiguo":
                raise ValueError("La adjudicación debe resolver la ambigüedad o registrar evidencia insuficiente.")
        if self.adjudication is not None:
            raise ValueError("Usa la adjudicación por campo del contrato nuevo.")
        for field in TARGETS:
            if getattr(self, field) != self.field_decision(field).normalized(field):
                raise ValueError(f"La etiqueta final de {field} difiere de la decisión independiente.")

    def field_decision(self, field: LabelField) -> FieldDecision:
        resolution = self.field_resolutions.get(field)
        return resolution.decision if resolution else self.reviews[0].fields[field]


class ReviewedSet(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True)
    revision: Literal[REVISION]
    stage: Literal["pilot", "holdout", "development"]
    sampling: str = Field(min_length=20, max_length=2000)
    cases: list[ReviewedCase] = Field(min_length=1, max_length=1000)
    review_schema_version: Literal[1, 2] = 1
    packet_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    rubric_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    excluded_reserve_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def review_contract(self):
        has_fields = [all(review.fields is not None for review in row.reviews) for row in self.cases]
        if self.review_schema_version == 2:
            if self.stage == "pilot" or not self.packet_sha256 or not self.rubric_sha256 or not all(has_fields):
                raise ValueError("El sello versionado requiere huellas de paquete y rúbrica y revisiones de todos los campos.")
            if (self.stage == "development") != bool(self.excluded_reserve_sha256):
                raise ValueError("La revisión de Desarrollo y Validación debe identificar la reserva excluida.")
            readers = {frozenset((" ".join(review.reviewer.casefold().split()), review.reviewed_at) for review in row.reviews)
                       for row in self.cases}
            if len(readers) != 1:
                raise ValueError("Todos los casos deben pertenecer a las mismas dos planillas de revisión.")
        elif (self.stage == "development" or any(has_fields) or self.packet_sha256 is not None
              or self.rubric_sha256 is not None or self.excluded_reserve_sha256 is not None):
            raise ValueError("La evidencia por campo requiere un sello de revisión versión 2.")
        return self

    def reference(self, case: ReviewedCase, target: LabelField) -> str | None:
        if self.review_schema_version == 2 or target == "tipo":
            return normalize_reference(target, getattr(case, target))
        return None

    def counts_by_target(self) -> dict[str, dict[str, int]]:
        return {field: dict(Counter(label for case in self.cases if (label := self.reference(case, field)) is not None))
                for field in TARGETS}

    def statuses_by_target(self) -> dict[str, dict[str, int]]:
        if self.review_schema_version == 1:
            return {"tipo": {"etiquetado": len(self.cases)}}
        return {field: dict(Counter(case.field_decision(field).status for case in self.cases)) for field in TARGETS}


def validate_sample(sample, eligible):
    ids = set()
    groups = set()
    summaries = set()
    pilot_urls = {url for item in eligible.values() if item["suggested_partition"] == "pilot"
                  for url in item["source_urls"]}
    for case in sample.cases:
        entry = eligible.get(case.source_id)
        if not entry or case.source_url not in entry["source_urls"]:
            raise ValueError(f"Caso o referencia fuera del manifiesto VCDB: {case.source_id}.")
        digest = canonical_text(case.descripcion)
        if case.source_id in ids or case.group.casefold() in groups or digest in summaries:
            raise ValueError(f"Caso, grupo o descripción repetidos: {case.source_id}.")
        if sample.stage != "pilot" and (len(case.reviews) < 2 or entry["suggested_partition"] == "pilot"
                                          or pilot_urls.intersection(entry["source_urls"])):
            raise ValueError(f"El caso exige dos revisores y separación del piloto: {case.source_id}.")
        ids.add(case.source_id)
        groups.add(case.group.casefold())
        summaries.add(digest)
