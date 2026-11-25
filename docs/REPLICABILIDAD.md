# Replicabilidad del módulo Streamlit (entrenamiento y datasets)

Validación realizada el 17 de noviembre de 2026 con Python 3.12.9 (`.venv`), scikit-learn 1.9.1, numpy 2.5.4, optuna 5.0.0 y Streamlit 1.67.0. Todo lo marcado como verificado se ejecutó en esa fecha.

## Cómo replicar

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m scripts.analytics --check          # configuración + huellas SHA-256 de las fuentes
.\.venv\Scripts\python.exe -m pytest tests/analytics -q
.\.venv\Scripts\python.exe -m scripts.verify_replication          # dos corridas, misma semilla, 0 diferencias esperadas
.\.venv\Scripts\python.exe -m scripts.export_replication          # paquete .zip para depositar con el artículo
```

- `scripts.analytics --check` devuelve código 1 si una fuente fijada difiere de su huella.
- `scripts.verify_replication` escribe `runs/replication/verificacion.json` (semilla, corridas, huella de partición, F1 medio, diferencias) y devuelve 1 si aparece alguna diferencia sustantiva.
- `scripts.export_replication [--runs ID ...] [--keep-owner]` genera `runs/replication/paquete-replicacion-<fecha>.zip`. El paquete incluye configuración, dependencias, `pip freeze`, plataforma, huellas de fuentes, el último informe de verificación y los archivos `run`/`partition`/`result`/`state` de Fase 2, con un `MANIFEST.json` de SHA-256. Quedan fuera los textos de casos, `work.json`, `checkpoint.json` y los modelos `.joblib`. El `owner` de `run.json` se seudonimiza por defecto.

## Huellas fijadas en el registro

`config/datasets.yaml` declara `sha256` para las fuentes estáticas. Al abrir el inventario en Streamlit, una fuente cuya huella no coincide se muestra como **error de lectura** y no se usa. La cola y la preparación de la reserva no se fijan, porque cambian mientras avanza la anotación humana. Esas dos fuentes se controlan con las huellas de sus manifiestos versionados.

| Fuente | Archivo | SHA-256 |
| --- | --- | --- |
| `vcdb_original` | `tmp/datasets-real/vcdb-f6f98c0.zip` | `3882cbd28f587a6a0d39a68b68e8bbf64652e91530ce2a1e8d5be64cc7e8f385` |
| `vcdb_pilot` | `integrations/dataset/vcdb-pilot.json` | `3abbaa8a01988e819e87a7cf7fce7add86154cd7a1f6bb2f4738be62e2662665` |
| `vcdb_assisted_review` | `integrations/dataset/vcdb-assisted-review.json` | `14c2454d4a8f0400183b523b46a48333ec9b90c6efc4f1f92d8fe2175f968391` |
| `eurepoc` | `tmp/datasets-real/eurepoc_global_dataset_1_3.csv` | `a88ae18a312d2877e70c37856c41e06096f93a13f1e9a306b4fae9eb1ad5c7ce` |
| `article_simulation` | `output/articulo-soc/supplementary/synthetic-cases.csv` | `6d8c45c8c3bc801d1b2063d1909fdd3d0f073c14bb01bdadfb80bced0b3d71a0` |

Huellas observadas, sin fijar: `vcdb-pilot-exclusions.json` `699920fb…51f8`, `holdout-review-queue.json` `6dc5a055…c2c3`, `preview.json` `bbedb1d2…9ea5`.

`.gitattributes` fija los finales de línea de las tres instantáneas versionadas. Los JSON del piloto y de las etiquetas asistidas usan LF. El CSV de simulación conserva CRLF. Así se puede verificar la misma huella después de obtener el repositorio en otro equipo.

## Reproducir el EDA

Verifica las instantáneas configuradas y genera el perfil público desde la raíz del repositorio en PowerShell. Usa un nombre de salida nuevo para conservar los perfiles anteriores.

```powershell
.\.venv\Scripts\python.exe -m scripts.analytics --check
$edaProfile = "runs/phase1/eda-fuentes-$([DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')).json"
New-Item -ItemType Directory -Force runs/phase1 | Out-Null
.\.venv\Scripts\python.exe -m scripts.soc_public_eda --output $edaProfile
```

Las instantáneas de VCDB y EuRepoC se comprueban mediante las revisiones y huellas registradas. La muestra de 40 casos asistidos identifica la revisión de VCDB y conserva las decisiones por campo. [Repositorio VCDB](https://github.com/vz-risk/VCDB/tree/f6f98c00f66ab35f5b49977a5852ce94a5bb31d1) · [Publicación EuRepoC 1.3.2](https://doi.org/10.5281/zenodo.14965395)

Con FastAPI y Streamlit activos, inicia sesión en [Streamlit local](http://127.0.0.1:8502). En **Datos del SOC → Demostración sintética → Histórico sintético**, consulta 640 recepciones DEMO de 12 meses. Cambia entre tipo y severidad y entre conteos y porcentajes. Aplica filtros, recorre dos páginas y descarga la serie mensual, la composición y el detalle. La semilla configurada ordena los mismos casos en el calendario fijo de 2025. El generador de histórico no escribe reportes en PostgreSQL.

Las pruebas de regresión se ejecutan con el entorno Python del proyecto. Los casos de base de datos y autenticación de estas pruebas usan instancias aisladas.

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/analytics/test_data_demo.py tests/analytics/test_data_page.py tests/analytics/test_data_module.py tests/analytics/test_eda_exploration.py tests/test_extension.py::ExtensionTests::test_eda_historical_cursor_separates_demo_and_preserves_full_series
```

La verificación local del 24 de noviembre dejó `eda-sintetico-en-vivo.json`, `eda-streamlit-operativo.json`, `eda-historico-postgresql-volumen.json` y `eda-synthetic-complete.xml` bajo `runs/phase1/verification/`. El perfil público se guardó como `runs/phase1/eda-fuentes-validadas.json`. La guía de fase describe cómo interpretar estos resultados. [Resultados del EDA](FASE_1.md#verificación-del-24-de-noviembre-de-2026)

## Resultados verificados

| Comprobación | Resultado |
| --- | --- |
| `pip check` y `scripts.analytics --check` | Sin conflictos. 8 fuentes; las 4 fijadas coinciden |
| `pytest tests/analytics` | Todas aprobadas, incluidas las 6 de `test_replication.py` |
| Corrida técnica repetida (semilla 42, 5 trials) | Partición idéntica (`df2256a7…b459`). Solo difieren `run_id`, fechas, tiempos y `content_sha256`, que incluye esos campos |
| Independencia de `PYTHONHASHSEED` | Mismo resultado con y sin la variable |
| Simulación del artículo | `synthetic-cases.csv` regenerado byte a byte con numpy 2.5.4; el original se generó con numpy 2.3.5. `verify_numbers.py` coincide |

## Benchmark externo TF-IDF sobre EuRepoC 1.3.2

Es un benchmark sobre datos públicos reales con la **taxonomía nativa** `incident_type` de EuRepoC. No mide el triaje SOC: no se mapean las clases a la taxonomía del sistema, no se toca la reserva sellada y no se llama a LangFlow, Groq ni Gemini.

```powershell
.\.venv\Scripts\python.exe -m scripts.soc_benchmark_eurepoc               # semilla 42, 5 trials, ~2 min
.\.venv\Scripts\python.exe -m scripts.verify_replication --compare <A>\result.json <B>\result.json
```

En Streamlit está en **Experimentación → Modalidad → Benchmark externo EuRepoC**. Analista y Administrador pueden ejecutarlo, y Gestor puede consultarlo. Cada ejecución y consulta queda auditada en FastAPI. La página verifica `content_sha256` antes de mostrar un resultado y ofrece la descarga del PNG y de `result.json`. Solo puede haber un benchmark en curso a la vez. Cada corrida escribe `result.json` y la figura `benchmark-eurepoc.png` (600 DPI) en `runs/benchmark/eurepoc/<run_id>/`. El modelo `.joblib` es local. `result.json` no contiene textos.

**Decisiones de diseño**

- **Etiquetas.** Solo se usan incidentes con un único `incident_type` válido. Se descartan 1.730 incidentes multietiqueta y 3 sin tipo; nunca se reetiquetan. Cuando la otra etiqueta es `Not available`, se conserva la etiqueta válida. Ransomware nunca aparece como etiqueta única (502 apariciones, todas combinadas) y por eso queda fuera de la tarea. Se conservan solo las clases con al menos 20 grupos (`--min-groups`); ninguna se descartó.
- **Grupos.** El grupo es el `incident_id`. Los incidentes con descripción normalizada idéntica se unen en un mismo grupo (2 casos). No hay identificador de campaña.
- **Texto.** Se usa `name` + `description`, recortados a 120 y 4.000 caracteres para respetar el contrato `Case` de Fase 2 (331 títulos y 1 descripción recortados).
- **Protocolo.** Es el mismo de Fase 2: cuotas 70/15/15 por clase con grupos completos (MILP), validación anidada 5×3 con Optuna (TPE, 5 trials por fold, búsqueda de `C` y `ngram_max`) y selección en Validación. Después, **una única medición en Prueba** por modelo, entrenado solo en Desarrollo. Las líneas base son clase mayoritaria y estratificada. Los intervalos son bootstrap por grupos (1.000 réplicas) y el contraste es McNemar exacto.

**Resultados (semilla 42; dos corridas idénticas, 0 diferencias sustantivas)**

1.681 casos en 1.679 grupos y 5 clases: Disruption 758, Hijacking without Misuse 324, Data theft 253, Hijacking with Misuse 182, Data theft & Doxing 164. Desarrollo 1.177, Validación 253, Prueba 251.

| Modelo | F1 macro 5 folds (media ± DE) | IC 95 % corregido | F1 macro Prueba [IC 95 % bootstrap] | Exactitud Prueba [IC 95 %] | Kappa | MCC |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| TF-IDF + regresión logística | 0,766 ± 0,032 | [0,707, 0,825] | **0,797** [0,741, 0,851] | 0,845 [0,805, 0,884] | 0,781 | 0,782 |
| TF-IDF + SVM lineal | 0,744 ± 0,027 | [0,693, 0,794] | 0,789 [0,729, 0,842] | 0,837 [0,793, 0,876] | 0,767 | 0,769 |
| Línea base mayoritaria | — | — | 0,125 | 0,454 | 0,000 | 0,000 |
| Línea base estratificada | — | — | 0,222 [0,167, 0,275] | 0,287 [0,231, 0,343] | 0,005 | 0,005 |

F1 por clase en Prueba (regresión logística): Disruption 0,922; Data theft & Doxing 0,857; Data theft 0,821; Hijacking without Misuse 0,804; Hijacking with Misuse 0,583. La confusión principal está entre las dos clases de secuestro. Las configuraciones elegidas en Validación usan unigramas, con C = 6,69 para regresión logística y C = 1,95 para SVM. La diferencia entre modelos no es significativa (McNemar exacto, 5 frente a 3 casos discordantes, p = 0,727, Δ exactitud = 0,008). `content_sha256` de la corrida de referencia: `7302a371…f5ad7`.

**Límites.** Las clases son las de EuRepoC (incidentes geopolíticos, en inglés, descritos a posteriori). El rendimiento no se transfiere al triaje SOC en español al momento de la recepción. Excluir los casos multietiqueta selecciona los incidentes de un solo tipo, probablemente más fáciles. La unión de grupos por texto idéntico no detecta paráfrasis.

## Comparación de muestreadores sobre EuRepoC

```powershell
foreach ($samplerSeed in @(17, 42, 83)) {
    .venv/Scripts/python.exe -m scripts.soc_benchmark_eurepoc --compare-samplers --trials 10 --startup-trials 5 --seed $samplerSeed
}
```

La comparación usa 1.681 casos reales de EuRepoC en 1.679 grupos y la taxonomía original. En cada semilla, ambos muestreadores comparten los cinco pliegues externos, los tres internos, el espacio de búsqueda y las primeras cinco configuraciones aleatorias. Cada estudio completa diez ensayos por modelo y muestreador. TPE dedica los últimos cinco a la búsqueda adaptativa. La comparación calcula F1 macro en los pliegues externos y usa Validación independiente para seleccionar la configuración de cada estrategia. Las tres corridas registraron cero evaluaciones de Prueba y cero llamadas externas.

| Modelo | F1 macro aleatorio | F1 macro TPE | Diferencia media TPE menos aleatorio | DE de la diferencia | Tiempo aleatorio (s) | Tiempo TPE (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Regresión logística | 0,767446 | 0,766816 | −0,000630 | 0,000513 | 57,87 | 62,07 |
| SVM lineal | 0,753129 | 0,755332 | +0,002203 | 0,001767 | 36,98 | 48,45 |

Las columnas de F1 y tiempo promedian las tres semillas. El tiempo suma la búsqueda interna y la evaluación de los cinco pliegues de cada estrategia. Es tiempo de reloj observado y varía con la carga del entorno. La mayor diferencia absoluta de F1 macro por semilla fue 0,004117. Las semillas usan particiones del mismo dataset y los pliegues se solapan, de modo que la tabla describe el comportamiento bajo este presupuesto de búsqueda. [Resultados por semilla y huellas](../runs/benchmark/eurepoc-samplers/comparacion-semillas-17-42-83.json).

## Reproducibilidad registrada en cada corrida

Las corridas de Fase 2 (Experimentación) y de Optuna guardan en `result.json` el campo `reproducibility`: `deterministic`, `reasons` y `conditions`. Streamlit lo muestra encima de los resultados. Una corrida se marca como **no reproducible exactamente** en tres casos:

- usa más de un trial simultáneo, porque el orden de finalización altera la secuencia de TPE;
- el tiempo máximo cortó algún fold antes de completar sus trials, porque el número de trials depende de la velocidad del equipo;
- usa inferencia LLM (Groq/Gemini).

Los samplers TPE y Random reciben una semilla derivada por fold y trial. Grid recibe una semilla por fold. Con 1 trial simultáneo y sin corte por tiempo, la misma solicitud reproduce el resultado. Las corridas anteriores a este cambio no tienen el campo y la interfaz lo indica.

**Datos operativos.** El endpoint `/api/reportes` devuelve los reportes más recientes y cambia con el tiempo, pero el entrenamiento no lee la API. Al publicar un manifiesto en Datos del SOC se guarda `development.json` con su SHA-256 en `content.development_snapshot_sha256`. Fase 2 entrena solo desde esa copia y rechaza cualquier diferencia de huella. La reproducibilidad depende del manifiesto, no del estado actual de PostgreSQL.

## Límites que afectan al artículo

1. **No hay entrenamiento real sobre datos SOC que reportar.** La única métrica sobre datos reales es el benchmark externo EuRepoC descrito arriba, con su propia taxonomía. En datos SOC hay 8 referencias humanas de tipo (2 por clase en 4 clases), ninguna de severidad ni de activo, y 160 candidatos de reserva sin decisión. La corrida técnica usa 160 casos sintéticos separables y da F1 macro = 1,000 en los 5 folds. Eso demuestra el protocolo (anidado 5×3, grupos disjuntos, Prueba sellada, 0 llamadas a LangFlow), no el desempeño. Debe presentarse como prueba del procedimiento.
2. **Las metas macro-F1 ≥ 0,85 y kappa ≥ 0,70 siguen sin medirse** hasta cerrar la anotación (`docs/PROTOCOLO_ANOTACION_CASO06.md`).
3. **Las entradas están fuera de Git.** `tmp/datasets-real/` y `.venv/soc-runtime/` están ignorados. Un tercero descarga VCDB `f6f98c0` y EuRepoC 1.3.2 y las valida con `--check`. Las decisiones de anotación humana no se pueden regenerar.
4. **`runs/` está ignorado por Git.** Para el artículo, deposita el paquete de `export_replication` en un repositorio con DOI (por ejemplo Zenodo) y cita su huella.
5. **EuRepoC:** el lector obtiene 3.414 filas de 85 columnas, no las 3.663 del inventario del SPEC; cita 3.414.
6. Los tiempos (`*_seconds`) varían entre corridas y no son resultados comparables.
7. **Modificar `src/training/` cambia la huella de código.** Una corrida interrumpida antes de este cambio no puede reanudarse y requiere una corrida nueva. El benchmark vive en `src/benchmark/` para no alterar esa huella.
8. `requirements.lock.txt` no incluye `reportlab`. Solo lo usa un script local de JMeter, ajeno al módulo analítico. Se dejó fuera a propósito, porque la huella del lock se registra en cada corrida.
