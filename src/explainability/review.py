"""Verify staged independent judgments against frozen, protected XAI packets."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re

from src.data.models import content_hash
from src.explainability.evidence import text_hash, validate_spans
from src.utils.errors import AnalyticsError

FIRST_FILE = "01-revision-sin-modelos.json"
SECOND_FILE = "02-revision-explicaciones.json"
COORDINATION_FILE = "coordinacion.json"
JUDGMENTS = ("sustenta", "contradice", "insuficiente")
CHOICE_FIELDS = ("tipo", "severidad", "activo_afectado")
ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
Answer = str | bool | None


def read_json(path: Path) -> tuple[dict, str]:
    try:
        raw = path.read_bytes()
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError
        return data, sha256(raw).hexdigest()
    except (OSError, UnicodeError, ValueError):
        raise AnalyticsError(f"No se pudo leer el objeto JSON de {path.name}.") from None


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AnalyticsError(message)


def _fixed(original: dict, submitted: dict, *editable: str) -> None:
    fixed = original.keys() - set(editable)
    require(original.keys() == submitted.keys()
            and content_hash({key: original[key] for key in fixed}) == content_hash({key: submitted[key] for key in fixed}),
            "Una planilla cambió datos fijados en el paquete.")


def _identifier(value: str) -> str:
    require(isinstance(value, str) and bool(value.strip()), "Falta un identificador de analista.")
    return value.strip().casefold()


def _utc(value: str) -> datetime:
    try:
        date = datetime.fromisoformat(value)
        if date.utcoffset() == timedelta(0):
            return date
    except (TypeError, ValueError):
        pass
    raise AnalyticsError("Las decisiones requieren una fecha ISO 8601 en UTC.")


def _comment(value: str | None) -> None:
    require(value is None or isinstance(value, str), "El comentario debe ser texto o null.")


def _literal(text: str, fragment: dict) -> dict:
    start, end, quote = (fragment[field] for field in ("inicio", "fin", "cita"))
    require(type(start) is int and type(end) is int and 0 <= start < end <= len(text)
            and isinstance(quote, str) and quote.strip() != "" and text[start:end] == quote,
            "Una cita no coincide con los caracteres del texto protegido.")
    return {"start": start, "end": end}


def _rows(original: list, submitted: list):
    require(isinstance(submitted, list) and len(original) == len(submitted),
            "Las planillas deben contener todos los casos, alternativas y citas de la plantilla.")
    return zip(original, submitted, strict=True)


def _verified(path: Path) -> dict:
    stage, _ = read_json(path)
    digest = content_hash({key: value for key, value in stage.items() if key != "content_sha256"})
    require(digest == stage["content_sha256"] and stage["schema_version"] == 1,
            "Una plantilla cambió o su versión no coincide.")
    return stage


@dataclass(frozen=True)
class ReviewPacket:
    first: dict
    second: dict
    coordination: dict
    models_by_option: dict[str, str]

    @classmethod
    def load(cls, directory: Path) -> ReviewPacket:
        first = _verified(directory / FIRST_FILE)
        second = _verified(directory / SECOND_FILE)
        coordination = _verified(directory / COORDINATION_FILE)
        shared = {"fuente", "particion", "fuente_sha256", "casos_n"} | (
            {"auditoria_shap_sha256", "archivo_predicciones_sha256"} & first.keys())
        require(all(first[key] == second[key] == coordination[key] for key in shared) and first["casos_n"] > 0,
                "Las dos plantillas deben pertenecer a la misma cohorte.")
        for number, stage in enumerate((first, second), 1):
            require(stage["etapa"] == number and stage["analista_id"] is None and stage["finalizado_utc"] is None
                    and stage["casos_n"] == len(stage["casos"]), "Una plantilla cambió o ya contiene una revisión.")
        by_id = {row["caso"]: row for row in coordination["casos"]}
        require(len(by_id) == len(coordination["casos"]) == first["casos_n"],
                "La coordinación debe contener un registro por caso.")
        require(tuple(second["juicios_de_apoyo"]) == JUDGMENTS and second["etapa_1_guardada_sha256"] is None,
                "La plantilla de la segunda etapa tiene juicios incompatibles.")
        seen, models = set(), {}
        for row, shown in _rows(first["casos"], second["casos"]):
            case_id, text, digest = row["caso"], row["texto_protegido"], row["texto_sha256"]
            require(ID.fullmatch(case_id) is not None and case_id not in seen and shown["caso"] == case_id
                    and digest == shown["texto_sha256"] == text_hash(text) and bool(text.strip())
                    and row["tipo_propuesto"] is None and not row["fragmentos_del_analista"],
                    "Un caso repetido, su texto o el orden de presentación cambiaron.")
            seen.add(case_id)
            options = [item["opcion"] for item in shown["alternativas"]]
            keys = by_id[case_id]
            require(bool(options) and len(set(options)) == len(options) and all(ID.fullmatch(item) for item in options),
                    "Las alternativas de un caso deben tener identificadores únicos.")
            if "opciones_modelo" in keys:
                assigned = keys["opciones_modelo"]
            else:
                require(len(options) == 1, "Falta el modelo o proveedor de las alternativas.")
                assigned = {options[0]: keys["proveedor_respuesta"]}
            require(set(assigned) == set(options) and all(ID.fullmatch(name) for name in assigned.values()),
                    "La coordinación no identifica los modelos de todas las alternativas.")
            models.update({f"{case_id}/{option}": name for option, name in assigned.items()})
            for alternative in shown["alternativas"]:
                require(alternative["ayuda_a_localizar_evidencia"] is None, "La plantilla contiene una valoración de utilidad.")
                for fragment in alternative["fragmentos"]:
                    require(fragment.get("campo", "tipo") in CHOICE_FIELDS and fragment["juicio_de_apoyo"] is None,
                            "La plantilla contiene un campo o una valoración de cita incompatible.")
                    _literal(text, fragment)
        return cls(first, second, coordination, models)


@dataclass(frozen=True)
class Review:
    analyst: str
    ended: datetime
    file_digests: tuple[str, str]
    votes: dict[str, Answer]


def read_review(packet: ReviewPacket, directory: Path) -> Review:
    first, first_sha = read_json(directory / FIRST_FILE)
    second, second_sha = read_json(directory / SECOND_FILE)
    _fixed(packet.first, first, "analista_id", "finalizado_utc", "casos")
    _fixed(packet.second, second, "analista_id", "finalizado_utc", "casos", "etapa_1_guardada_sha256")
    analyst = _identifier(first["analista_id"])
    bound = second["etapa_1_guardada_sha256"]
    ended = _utc(second["finalizado_utc"])
    require(isinstance(bound, str) and bound.casefold() == first_sha and analyst == _identifier(second["analista_id"])
            and _utc(first["finalizado_utc"]) < ended, "La segunda etapa debe corresponder a la primera ya finalizada.")
    votes = {}
    for base, row in _rows(packet.first["casos"], first["casos"]):
        _fixed(base, row, "tipo_propuesto", "fragmentos_del_analista", "comentario")
        _comment(row["comentario"])
        label, fragments = row["tipo_propuesto"], row["fragmentos_del_analista"]
        require(label is None or label in packet.first["tipos_posibles"], "El tipo propuesto queda fuera de la taxonomía del paquete.")
        require(isinstance(fragments, list) and (label is None or bool(fragments)),
                "Un tipo propuesto requiere fragmentos de evidencia del analista.")
        if fragments:
            text = base["texto_protegido"]
            validate_spans(text, [_literal(text, fragment) for fragment in fragments], len(fragments))
        votes[f"{base['caso']}/tipo"] = label
    for base, row in _rows(packet.second["casos"], second["casos"]):
        _fixed(base, row, "alternativas")
        for original, reviewed in _rows(base["alternativas"], row["alternativas"]):
            _fixed(original, reviewed, "ayuda_a_localizar_evidencia", "comentario", "fragmentos")
            _comment(reviewed["comentario"])
            prefix = f"{base['caso']}/{original['opcion']}"
            useful = reviewed["ayuda_a_localizar_evidencia"]
            require(type(useful) is bool, "Cada alternativa requiere una respuesta booleana sobre utilidad.")
            votes[f"{prefix}/utilidad"] = useful
            for number, (claim, result) in enumerate(_rows(original["fragmentos"], reviewed["fragmentos"]), 1):
                _fixed(claim, result, "juicio_de_apoyo")
                verdict = result["juicio_de_apoyo"]
                require(verdict in JUDGMENTS, "Cada cita requiere un juicio de apoyo.")
                votes[f"{prefix}/cita_{claim.get('campo', 'tipo')}/{number}"] = verdict
    return Review(analyst, ended, (first_sha, second_sha), votes)


def _agreement(pairs: list[tuple[Answer, Answer]]) -> dict:
    count = len(pairs)
    left, right = zip(*pairs, strict=True)
    counts_left, counts_right = Counter(left), Counter(right)
    observed = sum(a == b for a, b in pairs)
    expected_product = sum(n * counts_right.get(value, 0) for value, n in counts_left.items())
    scale = count * count
    kappa = (observed * count - expected_product) / (scale - expected_product) if expected_product < scale else None
    return {"n": count, "acuerdos": observed, "proporcion_acuerdo": observed / count, "kappa_cohen": kappa}


def summarize_review(packet: ReviewPacket, first: Review, second: Review, adjudication: dict) -> dict:
    require(first.analyst != second.analyst, "Las dos revisiones deben pertenecer a analistas distintos.")
    require(first.votes.keys() == second.votes.keys(), "Las decisiones no corresponden a las mismas unidades.")
    pairs = defaultdict(list)
    by_model = defaultdict(lambda: defaultdict(list))
    decisions, disputed = {}, {}
    for key, left in first.votes.items():
        right = second.votes[key]
        parts = key.split("/")
        group = parts[2] if len(parts) > 2 else parts[1]
        pairs[group].append((left, right))
        if len(parts) > 2:
            model = packet.models_by_option["/".join(parts[:2])]
            by_model[model][group].append((left, right))
        if left == right:
            decisions[key] = left
        else:
            disputed[key] = {"analista_1": left, "analista_2": right, "campo": group}
    require(adjudication.keys() <= disputed.keys(), "La adjudicación solo puede resolver discrepancias registradas.")
    permitted = {"utilidad": (True, False), "tipo": (None, *packet.first["tipos_posibles"])}
    for key, decision in adjudication.items():
        require(isinstance(decision, dict) and set(decision) == {"adjudicador", "finalizado_utc", "decision"},
                "Cada adjudicación debe tener identificador, fecha y decisión.")
        analyst = _identifier(decision["adjudicador"])
        value = decision["decision"]
        choices = permitted.get(disputed[key]["campo"], JUDGMENTS)
        require(analyst not in (first.analyst, second.analyst) and _utc(decision["finalizado_utc"]) > max(first.ended, second.ended)
                and any(type(value) is type(choice) and value == choice for choice in choices),
                "Cada discrepancia requiere una decisión válida de un tercer analista posterior a ambas revisiones.")
        decisions[key] = value
    pending = {key: value for key, value in disputed.items() if key not in decisions}
    return {"schema_version": 1, "fuente": packet.first["fuente"], "particion": packet.first["particion"],
            "casos": packet.first["casos_n"], "plantillas_sha256": [
                packet.first["content_sha256"], packet.second["content_sha256"], packet.coordination["content_sha256"]],
            "planillas_sha256": [list(first.file_digests), list(second.file_digests)],
            "analistas_sha256": [content_hash(first.analyst), content_hash(second.analyst)], "revisiones_verificadas": 2,
            "acuerdo": {group: _agreement(observed) for group, observed in sorted(pairs.items())},
            "acuerdo_por_modelo_o_proveedor": {
                model: {group: _agreement(observed) for group, observed in sorted(groups.items())}
                for model, groups in sorted(by_model.items())},
            "discrepancias": len(disputed), "pendientes": pending, "decisiones_resueltas": decisions,
            "adjudicacion_sha256": content_hash(adjudication) if adjudication else None,
            "estado": "pendiente_de_adjudicacion" if pending else "cerrado"}
