"""Exporta el perfil descriptivo de las fuentes públicas reales registradas."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from src.benchmark.eurepoc import read_cases
from src.data.catalog import DatasetCatalog
from src.data.exploration import assisted_coverage
from src.data.models import content_hash
from src.data.quality import group_records
from src.data.sources import SourceReader
from src.data.statistics import cohort_sizes, coverage, frequencies, label_fields
from src.inference.services import SocApi
from src.utils.config import load_config
from src.utils.errors import AnalyticsError


def public_profile(catalog: DatasetCatalog) -> dict:
    inventory = SourceReader(catalog).read_public()
    records = inventory.records()
    groups = group_records(records).by_record
    profiles = []
    for source in inventory.sources:
        profiles.append({"id": source.id, "fuente": source.name, "estado": source.status,
                         "procedencia": source.provenance, "sha256": source.sha256, "fuente_validada": source.verified_snapshot,
                         "cohortes": cohort_sizes(source.records, groups), "cobertura": coverage(source.records),
                         "frecuencias": {field: frequencies(source.records, field, groups)
                                         for field in label_fields(source.records)}})
    benchmark = None
    if any(item.id == "eurepoc" and item.status == "disponible" for item in inventory.sources):
        source = catalog.source("eurepoc")
        try:
            _, benchmark = read_cases(catalog.settings.path(source.path), source.sha256, min_groups_per_class=20,
                                      require_feasible=False)
        except (AnalyticsError, OSError, KeyError, ValueError):
            benchmark = {"estado": "criterios del benchmark no satisfechos"}
    result = {"schema_version": 1, "naturaleza": "fuentes públicas reales", "fuentes": profiles,
              "cobertura_global": cohort_sizes(records, groups), "politica_privacidad_sha256": inventory.privacy_sha256,
              "candidatos_reservados": inventory.holdout.reserved_count,
              "candidatos_pendientes_de_preparacion": inventory.holdout.preparation_pending,
              "cobertura_asistida": assisted_coverage(records),
              "filtros_benchmark_eurepoc": benchmark}
    return {**result, "content_sha256": content_hash(result)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    options = parser.parse_args()
    try:
        settings = load_config()
        report = public_profile(DatasetCatalog(settings, SocApi(settings.api)))
        payload = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
        if options.output:
            with options.output.open("x", encoding="utf-8") as handle:
                handle.write(payload)
            print(options.output)
        else:
            print(payload, end="")
    except (AnalyticsError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
