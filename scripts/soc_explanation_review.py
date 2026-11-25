"""Comprobar paquetes y consolidar planillas independientes de explicabilidad."""
import argparse
import json
from pathlib import Path
import sys

from src.data.models import content_hash
from src.explainability.review import ReviewPacket, read_json, read_review, summarize_review
from src.utils.errors import AnalyticsError


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("check").add_argument("packet", type=Path)
    combine = commands.add_parser("aggregate")
    combine.add_argument("packet", type=Path)
    combine.add_argument("--review-a", required=True, type=Path)
    combine.add_argument("--review-b", required=True, type=Path)
    combine.add_argument("--adjudication", type=Path)
    combine.add_argument("--output", required=True, type=Path)
    options = parser.parse_args()
    try:
        packet = ReviewPacket.load(options.packet)
        if options.action == "check":
            print(f"Plantillas verificadas. Casos {packet.first['casos_n']}.")
            return 0
        adjudication = read_json(options.adjudication)[0] if options.adjudication else {}
        result = summarize_review(packet, read_review(packet, options.review_a), read_review(packet, options.review_b), adjudication)
        with options.output.open("x", encoding="utf-8") as handle:
            json.dump({**result, "content_sha256": content_hash(result)}, handle, ensure_ascii=False, indent=2)
        print(f"Revisiones verificadas {result['revisiones_verificadas']}. Discrepancias pendientes {len(result['pendientes'])}.")
    except AnalyticsError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (OSError, TypeError, ValueError, KeyError, AttributeError):
        print("El formato de revisión o el archivo de salida no permite completar la operación.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
