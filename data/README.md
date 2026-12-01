# Datos del proyecto

Catálogo de los datos que usan el sistema SOC y el motor analítico Streamlit. La fuente de
verdad es [`config/datasets.yaml`](../config/datasets.yaml), que fija la ruta y el SHA-256 de
cada archivo. Si un archivo no coincide con su huella, el sistema no lo usa.

## Qué contiene el repositorio

| Dato | Ubicación | Licencia | Cómo se obtiene |
|---|---|---|---|
| EuRepoC 1.3.2 (3 414 incidentes, CSV) | [`data/eurepoc/`](eurepoc) | CC BY-NC 4.0 | Incluido en Git, copia sin modificar |
| Piloto VCDB revisado | [`integrations/dataset/vcdb-pilot.json`](../integrations/dataset/vcdb-pilot.json) | CC BY-SA 4.0 | Incluido en Git |
| VCDB con etiquetas asistidas por IA | [`integrations/dataset/vcdb-assisted-review.json`](../integrations/dataset/vcdb-assisted-review.json) | CC BY-SA 4.0 | Incluido en Git |
| Simulación del artículo (sintética) | [`output/articulo-soc/supplementary/synthetic-cases.csv`](../output/articulo-soc/supplementary/synthetic-cases.csv) | Propia | Incluido en Git |
| VCDB original (58 MB, revisión `f6f98c0`) | `tmp/datasets-real/vcdb-f6f98c0.zip` | CC BY-SA 4.0 | `python -m scripts.download_datasets` |
| Reportes operativos | PostgreSQL, `GET /api/reportes` | Datos de la instalación | `python -m backend.manage seed` carga seis casos DEMO |
| Índices y colas derivadas de VCDB | `.venv/soc-runtime/dataset/` | CC BY-SA 4.0 | Se regeneran con `scripts/soc_dataset.py` y `scripts/vcdb_review.py` |

Las decisiones de anotación humana de las colas de revisión no se pueden regenerar y no están en el repositorio.

## Obtener y verificar

```powershell
python -m scripts.download_datasets
```

Descarga el ZIP de VCDB desde GitHub (`vz-risk/VCDB`, revisión fijada), comprueba su SHA-256 y descarta el archivo si no coincide. Con `--check` solo verifica lo que ya hay en disco. Para validar todo el catálogo:

```powershell
python -m scripts.analytics --check
```

## Datos en la nube

- **Vercel (API + React):** usa PostgreSQL en Neon. Contiene las cuentas, los reportes de demostración, el histórico DEMO y la bitácora de auditoría.
- **Streamlit Community Cloud:** lee las fuentes versionadas en este repositorio (EuRepoC, piloto VCDB, revisión asistida y simulación) y los reportes de la API. El ZIP original de VCDB y los derivados de `.venv/` no están en el repositorio, por lo que esas fuentes aparecen como no disponibles allí.

## Atribución

- **EuRepoC:** Zettl-Schabath, K., Bund, J., Müller, M., Borrett, C., et al. (2025). *Global Dataset of Cyber Incidents* 1.3.2. https://doi.org/10.5281/zenodo.14965395 · CC BY-NC 4.0 (solo uso no comercial).
- **VCDB:** VERIS Community Database, https://github.com/vz-risk/VCDB · CC BY-SA 4.0. Los archivos derivados se distribuyen bajo la misma licencia.
