"""Prepare two independent VCDB reviews and freeze their adjudicated manifest."""
import argparse
from collections import Counter
from hashlib import file_digest, sha256
import json
from pathlib import Path, PurePosixPath
from typing import Literal
from urllib.parse import urlsplit
from zipfile import ZipFile

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from backend.classifier import Tipo
from backend.config import ROOT, Settings
from backend.report_input import ReportInput
from scripts.soc_dataset import OUTPUT, check_prior_pilots, encode, write_json
from scripts.vcdb import DATASET, MAPPING, REVISION, SENSITIVE, FieldDecision, FieldResolution, ReviewedSet, index_archive, validate_sample
from src.data.models import LabelField, TARGETS
from src.utils.config import load_config
from src.utils.privacy import PrivacyError, RedactionSession


class Preparation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    source_id: str
    disposition: Literal["include", "exclude"] | None = None
    exclusion_reason: str | None = Field(default=None, min_length=8, max_length=500)
    source_url: str | None = None
    group: str | None = Field(default=None, min_length=1, max_length=100)
    source_stage: Literal["initial_public_report", "retrospective_summary"] | None = None
    titulo: str | None = None
    descripcion: str | None = None
    redaction_reviewed: bool = False


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    source_id: str
    tipo: Tipo


class ReviewForm(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    packet_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    reviewer: str = Field(min_length=2, max_length=80)
    cases: list[Decision] = Field(min_length=1)


class Adjudication(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    tipo: Tipo
    reason: str = Field(min_length=12, max_length=300)


class FieldCaseReview(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True)
    source_id: str
    fields: dict[LabelField, FieldDecision]


class FieldReviewForm(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True)
    packet_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    rubric_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    reviewer: str = Field(min_length=2, max_length=80)
    reviewed_at: AwareDatetime
    cases: list[FieldCaseReview] = Field(min_length=1)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def source_key(url):
    parts = urlsplit(url)
    return parts.hostname.removeprefix("www."), parts.path.rstrip("/").casefold()


def exposed(eligible: dict, *, pilot_file: Path | None = None, exclusions_file: Path | None = None,
            output_directory: Path | None = None) -> tuple[set[str], set[tuple[str, str]]]:
    """Return prior pilot identifiers and source paths, including stored executions."""
    inputs = ROOT / "integrations/dataset"
    ids = set(read_json(exclusions_file or inputs / "vcdb-pilot-exclusions.json")["source_ids"])
    ids.update(row["source_id"] for row in read_json(pilot_file or inputs / "vcdb-pilot.json")["cases"])
    ids.update(key for key, row in eligible.items() if row["suggested_partition"] == "pilot")
    urls = {source_key(url) for key in ids & eligible.keys() for url in eligible[key]["source_urls"]}
    for file in (output_directory or OUTPUT).glob("*/results.json"):
        run = read_json(file)["inputs"]
        if run["stage"] == "pilot":
            for key, entry in run.get("selection", {}).items():
                ids.add(key)
                urls.add(source_key(entry["source_url"]))
                urls.update(source_key(url) for url in eligible.get(key, {}).get("source_urls", []))
    return ids, urls


def select(eligible, per_type, seed, *, reserved_queue=None):
    blocked, sources = exposed(eligible)
    if reserved_queue is not None:
        reserved_ids, reserved_sources = reserve_sources(eligible, reserved_queue)
        blocked.update(reserved_ids)
        sources.update(reserved_sources)
    counts = Counter()
    cases = []
    order = sorted(eligible.values(), key=lambda row: sha256(f"{seed}:{row['source_id']}".encode()).digest())
    for row in order:
        labels = row["suggested_types"]
        urls = {source_key(url) for url in row["source_urls"]}
        if row["source_id"] in blocked or urls & sources or len(labels) != 1 or counts[labels[0]] >= per_type:
            continue
        sources.update(urls)
        counts[labels[0]] += 1
        cases.append({key: row[key] for key in ("source_id", "vcdb_record", "source_urls", "incident_date_parts")})
    if len(cases) != per_type * len(set(MAPPING.values())):
        raise ValueError(f"Fuentes elegibles insuficientes para la cuota. Selección lograda: {dict(counts)}.")
    draft = {"status": "draft_for_independent_review", "dataset": DATASET, "seed": seed,
             "sampling": f"Preselección equilibrada de {per_type} candidatos por categoría provisional, ordenados por "
                         "SHA-256 de semilla e ID. Se excluyen casos piloto y referencias duplicadas. "
                         "Revisar campañas, redacción y etiquetas antes de congelar la muestra.", "cases": cases}
    if reserved_queue is not None:
        draft["status"] = "draft_for_development_review"
        draft["sampling"] += " Candidatos para Desarrollo y Validación; se excluyen los casos y las fuentes de la reserva."
        draft["excluded_reserve_sha256"] = packet_digest(reserved_queue)
    return draft


def verify_queue(queue, *, reserved_queue=None):
    status = "draft_for_independent_review" if reserved_queue is None else "draft_for_development_review"
    if queue.get("dataset") != DATASET or queue.get("status") != status:
        raise ValueError("Se requiere la cola reservada de la revisión fijada de VCDB.")
    if reserved_queue is not None and queue.get("excluded_reserve_sha256") != packet_digest(reserved_queue):
        raise ValueError("La cola de Desarrollo y Validación corresponde a otra reserva.")
    cases = queue["cases"]
    if not cases or len({row["source_id"] for row in cases}) != len(cases):
        raise ValueError("La cola debe tener candidatos únicos.")
    return cases


def reserve_sources(eligible: dict, reserved_queue: dict) -> tuple[set[str], set[tuple[str, str]]]:
    reserved_ids, reserved_links = set(), set()
    for candidate in verify_queue(reserved_queue):
        key = candidate["source_id"]
        entry = eligible.get(key)
        if not entry or set(candidate["source_urls"]) != set(entry["source_urls"]):
            raise ValueError("Una fuente de la cola reservada no coincide con la revisión fijada de VCDB.")
        reserved_ids.add(key)
        reserved_links.update(source_key(url) for url in entry["source_urls"])
    return reserved_ids, reserved_links


def initialize(queue, *, reserved_queue=None):
    return {"cases": [Preparation(source_id=row["source_id"]).model_dump(mode="json")
                      for row in verify_queue(queue, reserved_queue=reserved_queue)]}


def draft_preparation(queue: dict, archive_path: Path, *, reserved_queue: dict | None = None) -> tuple[dict, int]:
    """Prefill protected retrospective text while leaving every human decision pending."""
    result = initialize(queue, reserved_queue=reserved_queue)
    before = archive_path.stat()
    eligible, _ = index_archive(archive_path)
    rows = {row["source_id"]: row for row in result["cases"]}
    if rows.keys() - eligible.keys():
        raise ValueError("La cola incluye identificadores ausentes de la revisión VCDB fijada.")
    if reserved_queue is not None:
        ids, links = reserve_sources(eligible, reserved_queue)
        if rows.keys() & ids or any(set(map(source_key, eligible[key]["source_urls"])) & links for key in rows):
            raise ValueError("La cola abierta comparte casos o fuentes con la reserva.")
    limit = load_config().ui.max_zip_member_bytes
    redactor = RedactionSession(known_secrets=Settings.from_env().privacy_secrets())
    filled = 0
    with ZipFile(archive_path) as archive:
        for member in archive.infolist():
            if not (member.filename.endswith(".json") and "/data/json/validated/" in member.filename):
                continue
            key = PurePosixPath(member.filename).stem.casefold()
            if key not in rows or member.file_size > limit:
                continue
            source = json.loads(archive.read(member))
            try:
                raw = ReportInput(titulo="Resumen retrospectivo VCDB", descripcion=source.get("summary"))
                description = redactor.new_session().protect(raw.descripcion)
                text = ReportInput(titulo=raw.titulo, descripcion=description)
            except (ValidationError, PrivacyError):
                continue
            if SENSITIVE.search(text.descripcion):
                continue
            rows[key].update(source_url=eligible[key]["source_urls"][0], source_stage="retrospective_summary", **text.model_dump())
            filled += 1
    after = archive_path.stat()
    if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
        raise ValueError("El original VCDB cambió durante la preparación.")
    return result, filled


def make_packet(queue, preparation, eligible, *, history=None, rubric_sha256=None, reserved_queue=None):
    queued = {row["source_id"] for row in verify_queue(queue, reserved_queue=reserved_queue)}
    rows = [Preparation.model_validate(row) for row in preparation["cases"]]
    if len(rows) != len(queued) or {row.source_id for row in rows} != queued:
        raise ValueError("Decide cada caso de la cola una sola vez.")
    undecided = sum(row.disposition is None for row in rows)
    if undecided:
        raise ValueError(f"Faltan decisiones de inclusión o exclusión en {undecided} casos.")
    exclusions = {}
    included = {}
    groups = set()
    blocked, sources = exposed(eligible) if history is None else (set(history[0]), set(history[1]))
    if reserved_queue is not None:
        if rubric_sha256 is None:
            raise ValueError("Las revisiones de Desarrollo y Validación requieren rúbrica y dos planillas por campo.")
        reserved_ids, reserved_sources = reserve_sources(eligible, reserved_queue)
        blocked.update(reserved_ids)
        sources.update(reserved_sources)
    for row in rows:
        key = row.source_id
        if row.disposition == "exclude":
            if not row.exclusion_reason:
                raise ValueError(f"{key}: documenta el motivo de exclusión.")
            exclusions[key] = row.exclusion_reason
            continue
        entry = eligible.get(key)
        if not entry or entry["suggested_partition"] != "holdout_candidate" or row.source_url not in entry["source_urls"]:
            raise ValueError(f"{key}: caso o fuente fuera de la muestra reservada.")
        urls = {source_key(url) for url in entry["source_urls"]}
        if key in blocked or sources & urls:
            raise ValueError(f"{key}: el caso o su fuente ya aparecen en el piloto o el paquete.")
        if not row.group or row.group.casefold() in groups or not row.source_stage or not row.redaction_reviewed:
            raise ValueError(f"{key}: indica un grupo único, el momento de la fuente y la revisión de redacción.")
        payload = ReportInput(titulo=row.titulo, descripcion=row.descripcion)
        if SENSITIVE.search(payload.titulo + "\n" + payload.descripcion):
            raise ValueError(f"{key}: el texto incluye un enlace o indicador de datos sensibles.")
        groups.add(row.group.casefold())
        sources.update(urls)
        included[key] = {"source_id": key, "source_url": row.source_url, "group": row.group,
                         "source_stage": row.source_stage, "redaction_reviewed": True, **payload.model_dump()}
    if not included:
        raise ValueError("El paquete requiere al menos un caso incluido.")
    packet = {"dataset": DATASET, "sampling": queue["sampling"], "excluded": exclusions, "cases": included}
    if rubric_sha256 is not None:
        packet.update(review_schema_version=2, rubric_sha256=rubric_sha256,
                      stage="holdout" if reserved_queue is None else "development")
    if reserved_queue is not None:
        packet["excluded_reserve_sha256"] = packet_digest(reserved_queue)
    return packet


def packet_digest(packet: dict) -> str:
    return sha256(encode(packet).encode()).hexdigest()


def review_template(packet):
    digest = packet_digest(packet)
    if packet.get("review_schema_version") == 2:
        return {"packet_sha256": digest, "rubric_sha256": packet["rubric_sha256"], "reviewer": "", "reviewed_at": None,
                "cases": [{"source_id": case_id, "fields": {field: {"status": None, "value": None, "quote": None, "note": ""}
                                                              for field in TARGETS}} for case_id in packet["cases"]]}
    return {"packet_sha256": digest, "reviewer": "", "cases": [
        {"source_id": case_id, "tipo": None} for case_id in packet["cases"]
    ]}


def freeze(packet, first, second, resolutions, eligible):
    if packet.get("dataset") != DATASET:
        raise ValueError("El paquete no corresponde a la revisión fijada de VCDB.")
    if packet.get("review_schema_version", 1) != 1:
        raise ValueError("El paquete requiere dos formularios de revisión por campo.")
    digest = packet_digest(packet)
    if first.packet_sha256 != digest or second.packet_sha256 != digest:
        raise ValueError("Las dos revisiones deben corresponder al mismo paquete congelado.")
    if first.reviewer.casefold() == second.reviewer.casefold():
        raise ValueError("Se requieren dos revisores distintos.")
    types = []
    for review in (first, second):
        decisions = {decision.source_id: decision.tipo for decision in review.cases}
        if len(decisions) != len(review.cases) or decisions.keys() != packet["cases"].keys():
            raise ValueError("Cada revisión debe etiquetar todos los casos incluidos una sola vez.")
        types.append(decisions)
    disagreements = {key for key in packet["cases"] if types[0][key] != types[1][key]}
    if disagreements != resolutions.keys():
        missing = ", ".join(sorted(disagreements - resolutions.keys()))
        unexpected = ", ".join(sorted(resolutions.keys() - disagreements))
        raise ValueError(f"La adjudicación debe cubrir exactamente las discrepancias. Faltan: {missing or 'ninguna'}. "
                         f"Sobran: {unexpected or 'ninguna'}.")
    cases = []
    for key, case in packet["cases"].items():
        resolution = resolutions.get(key)
        cases.append({
            **case, "tipo": resolution.tipo if resolution else types[0][key],
            "adjudication": resolution.reason if resolution else None,
            "reviews": [{"reviewer": review.reviewer, "tipo": labels[key]}
                        for review, labels in zip((first, second), types, strict=True)],
        })
    sample = ReviewedSet(revision=REVISION, stage="holdout", sampling=packet["sampling"], cases=cases)
    _validate_frozen_sample(sample, eligible)
    return sample, len(disagreements)


def freeze_fields(packet: dict, first: FieldReviewForm, second: FieldReviewForm,
                  resolutions: dict[str, dict[LabelField, FieldResolution]], eligible: dict, *,
                  reserved_queue: dict | None = None) -> tuple[ReviewedSet, int]:
    if packet.get("dataset") != DATASET or packet.get("review_schema_version") != 2:
        raise ValueError("Se requiere un paquete VCDB de revisión por campo.")
    digest = packet_digest(packet)
    rubric = packet["rubric_sha256"]
    forms = (first, second)
    if any(form.packet_sha256 != digest or form.rubric_sha256 != rubric for form in forms):
        raise ValueError("Las revisiones deben usar el mismo paquete congelado y la misma rúbrica.")
    if set(resolutions) - packet["cases"].keys() or any(not fields for fields in resolutions.values()):
        raise ValueError("La adjudicación contiene un caso o una resolución fuera del paquete.")
    by_form = []
    for form in forms:
        by_case = {row.source_id: row.fields for row in form.cases}
        if (len(by_case) != len(form.cases) or by_case.keys() != packet["cases"].keys()
                or any(set(fields) != set(TARGETS) for fields in by_case.values())):
            raise ValueError("Cada revisión debe decidir los tres campos de cada caso incluido una sola vez.")
        by_form.append(by_case)
    cases = []
    for key, case in packet["cases"].items():
        decisions = resolutions.get(key, {})
        labels = {field: (decisions[field].decision if field in decisions else by_form[0][key][field]).normalized(field)
                  for field in TARGETS}
        reviews = [{"reviewer": form.reviewer, "reviewed_at": form.reviewed_at, "fields": fields[key],
                    "tipo": fields[key]["tipo"].normalized("tipo")} for form, fields in zip(forms, by_form, strict=True)]
        cases.append({**case, **labels, "reviews": reviews, "field_resolutions": decisions})
    sample = ReviewedSet(revision=REVISION, stage=packet["stage"], sampling=packet["sampling"], cases=cases, review_schema_version=2,
                         packet_sha256=digest, rubric_sha256=rubric, excluded_reserve_sha256=packet.get("excluded_reserve_sha256"))
    _validate_frozen_sample(sample, eligible)
    if sample.stage == "development":
        verify_development_packet(sample, packet, reserved_queue, eligible)
    elif reserved_queue is not None:
        raise ValueError("--reserve aplica a la adjudicación de Desarrollo y Validación.")
    return sample, sum(map(len, resolutions.values()))


def verify_development_packet(sample: ReviewedSet, packet: dict, reserved_queue: dict | None, eligible: dict) -> None:
    if (reserved_queue is None or sample.stage != "development" or sample.review_schema_version != 2
            or sample.excluded_reserve_sha256 != packet_digest(reserved_queue)
            or sample.excluded_reserve_sha256 != packet.get("excluded_reserve_sha256")
            or packet.get("dataset") != DATASET or packet.get("stage") != "development"
            or packet.get("review_schema_version") != 2 or packet.get("rubric_sha256") != sample.rubric_sha256
            or packet_digest(packet) != sample.packet_sha256):
        raise ValueError("La revisión de Desarrollo y Validación no coincide con el paquete o la reserva excluida.")
    prepared = packet["cases"]
    fields = ("source_id", "source_url", "group", "source_stage", "redaction_reviewed", "titulo", "descripcion")
    if prepared.keys() != {case.source_id for case in sample.cases} or any(
        any(getattr(case, field) != prepared[case.source_id][field] for field in fields) for case in sample.cases
    ):
        raise ValueError("Los candidatos abiertos difieren del texto y las fuentes aprobados en el paquete.")
    blocked, urls = reserve_sources(eligible, reserved_queue)
    if any(case.source_id in blocked or set(map(source_key, eligible[case.source_id]["source_urls"])) & urls for case in sample.cases):
        raise ValueError("Los candidatos abiertos comparten IDs o fuentes con la reserva.")


def _validate_frozen_sample(sample: ReviewedSet, eligible: dict) -> None:
    validate_sample(sample, eligible)
    blocked, urls = exposed(eligible)
    for case in sample.cases:
        sources = {source_key(url) for url in eligible[case.source_id]["source_urls"]}
        if case.source_id in blocked or sources & urls:
            raise ValueError(f"{case.source_id}: el caso o su fuente se repiten en el piloto o la muestra.")
        urls.update(sources)
    check_prior_pilots(sample, OUTPUT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    selection = commands.add_parser("select", help="preseleccionar candidatos reproducibles sin mostrar tipos")
    selection.add_argument("--per-type", type=int, default=40, choices=range(1, 251), metavar="1-250")
    selection.add_argument("--seed", default="soc-vcdb-holdout-draft-v1")
    selection.add_argument("--exclude-reserve", type=Path, help="Preparar candidatos de Desarrollo y Validación fuera de esta reserva.")
    init = commands.add_parser("init", help="crear plantilla de preparación")
    packet = commands.add_parser("packet", help="generar material ciego y dos planillas")
    merge = commands.add_parser("freeze", help="validar revisiones y generar el manifiesto")
    for command in (selection, init, packet, merge):
        command.add_argument("--output", type=Path, required=True)
    for command in (init, packet):
        command.add_argument("--queue", type=Path, required=True)
    for command in (init, packet, merge):
        command.add_argument("--reserve", type=Path, help="Cola de reserva excluida al trabajar con Desarrollo y Validación.")
    for command in (selection, packet, merge):
        command.add_argument("--archive", type=Path, required=True)
    init.add_argument("--archive", type=Path, help="Precargar resúmenes retrospectivos protegidos; las decisiones siguen pendientes.")
    packet.add_argument("--preparation", type=Path, required=True)
    packet.add_argument("--rubric", type=Path, help="Crear el paquete versión 2 de tipo, severidad y activo con esta rúbrica.")
    for flag in ("packet", "review-a", "review-b"):
        merge.add_argument("--" + flag, type=Path, required=True)
    merge.add_argument("--adjudication", type=Path)
    options = parser.parse_args()
    try:
        if options.command == "select":
            eligible, _ = index_archive(options.archive)
            reserved = read_json(options.exclude_reserve) if options.exclude_reserve else None
            draft = select(eligible, options.per_type, options.seed, reserved_queue=reserved)
            if options.output.exists():
                raise ValueError("La cola de destino ya existe.")
            write_json(options.output, draft)
            purpose = "para Desarrollo y Validación" if reserved is not None else "reservada"
            print(f"Cola {purpose} con {len(draft['cases'])} candidatos.")
        elif options.command == "init":
            reserved = read_json(options.reserve) if options.reserve else None
            queue = read_json(options.queue)
            if options.archive:
                template, filled = draft_preparation(queue, options.archive, reserved_queue=reserved)
            else:
                template, filled = initialize(queue, reserved_queue=reserved), 0
            if options.output.exists():
                raise ValueError("La plantilla de destino ya existe.")
            write_json(options.output, template)
            print(f"Plantilla de preparación con {len(template['cases'])} candidatos.")
            if options.archive:
                print(f"Resúmenes protegidos precargados: {filled}. Todas las decisiones quedan pendientes de revisión.")
        elif options.command == "packet":
            eligible, _ = index_archive(options.archive)
            rubric = None
            if options.rubric is not None:
                with options.rubric.open("rb") as handle:
                    rubric = file_digest(handle, "sha256").hexdigest()
            reserved = read_json(options.reserve) if options.reserve else None
            frozen = make_packet(read_json(options.queue), read_json(options.preparation), eligible, rubric_sha256=rubric,
                                 reserved_queue=reserved)
            options.output.mkdir()
            write_json(options.output / "blinded-cases.json", {"cases": [
                {key: row[key] for key in ("source_id", "titulo", "descripcion")}
                for row in frozen["cases"].values()
            ]})
            template = review_template(frozen)
            for name in ("review-a.json", "review-b.json"):
                write_json(options.output / name, template)
            write_json(options.output / "packet.json", frozen)
            print(f"Paquete generado. Incluidos: {len(frozen['cases'])}. Excluidos: {len(frozen['excluded'])}.")
        else:
            eligible, _ = index_archive(options.archive)
            frozen = read_json(options.packet)
            raw = read_json(options.adjudication) if options.adjudication else {}
            if frozen.get("review_schema_version") == 2:
                first = FieldReviewForm.model_validate(read_json(options.review_a))
                second = FieldReviewForm.model_validate(read_json(options.review_b))
                decisions = {key: {field: FieldResolution.model_validate(value) for field, value in fields.items()}
                             for key, fields in raw.items()}
                reserved = read_json(options.reserve) if options.reserve else None
                sample, disputed = freeze_fields(frozen, first, second, decisions, eligible, reserved_queue=reserved)
            else:
                if options.reserve:
                    raise ValueError("--reserve aplica a la revisión por campo de Desarrollo y Validación.")
                first = ReviewForm.model_validate(read_json(options.review_a))
                second = ReviewForm.model_validate(read_json(options.review_b))
                decisions = {key: Adjudication.model_validate(value) for key, value in raw.items()}
                sample, disputed = freeze(frozen, first, second, decisions, eligible)
            if options.output.exists():
                raise ValueError("El manifiesto de destino ya existe.")
            write_json(options.output, sample.model_dump(mode="json"))
            print(f"Muestra congelada con {len(sample.cases)} casos y {disputed} discrepancias adjudicadas.")
        return 0
    except ValidationError as error:
        for issue in error.errors(include_input=False, include_context=False, include_url=False):
            print(f"{'.'.join(map(str, issue['loc']))}: {issue['msg']}")
    except (OSError, KeyError, TypeError, ValueError, PrivacyError) as error:
        print(f"Revisión interrumpida: {error}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
