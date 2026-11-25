# Cambios de SOC Report Router

## EDA y validación analítica · 2026-11-24

- Inventario con validación SHA-256 por fuente, cobertura por clase y partición, auditoría de filtros de EuRepoC, cruces de variables, texto por clase y series temporales. Los 40 casos de VCDB con etiquetas asistidas por IA conservan el estado de cada decisión.
- Histórico del SOC con filtros de recepción, tipo y severidad, paginación por fecha e ID, y agregación mensual en SQL. Las tablas JSON conservan filtros, procedencia, denominadores y huella.
- Histórico DEMO reproducible con los 640 casos sintéticos a lo largo de 12 meses. Está disponible en Datos del SOC y sus fechas alimentan la vista de tendencias.
- Comparación reproducible de muestreadores sobre EuRepoC, evaluación aislada de Groq y Gemini, y controles de evidencia textual y plazos operativos. Los resultados observados y su alcance se describen en los documentos de fase.
- Guías de operación y reproducción en [Fase 1](docs/FASE_1.md), [Replicabilidad](docs/REPLICABILIDAD.md) y [Validación empírica](docs/VALIDACION_EMPIRICA_CASO06.md).

## Replicabilidad del entorno analítico · 2026-11-17

- Huellas SHA-256 fijadas en `config/datasets.yaml` para VCDB, el piloto, EuRepoC y la simulación del artículo. Una instantánea distinta deja la fuente no disponible en Streamlit, y `scripts.analytics --check` la informa.
- `scripts.verify_replication` repite la corrida técnica con la misma semilla, compara partición y resultado sin campos volátiles y guarda `runs/replication/verificacion.json`.
- `scripts.export_replication` genera un paquete con manifiesto SHA-256 para depositar con el artículo. Seudonimiza las cuentas y excluye textos, copias de trabajo y modelos.
- Benchmark externo `scripts.soc_benchmark_eurepoc` sobre EuRepoC 1.3.2 con su taxonomía nativa: protocolo 5×3 de Fase 2, una medición final en Prueba, líneas base, bootstrap por grupos y McNemar. F1 macro en Prueba 0,797 con regresión logística y 0,789 con SVM.
- Cada corrida de Experimentación y Optuna registra `reproducibility` y Streamlit la muestra. Se marcan como no exactas las corridas con trials simultáneos, con corte por tiempo o con LLM.
- Benchmark EuRepoC integrado en Streamlit (Experimentación → Benchmark externo EuRepoC), con ejecución auditada, verificación de huella, tablas, figura y descargas.
- Guía, huellas y límites en `docs/REPLICABILIDAD.md`; pruebas en `tests/analytics/test_replication.py` y `test_benchmark_eurepoc.py`.

## Cierre de brechas operativas · 2026-11-03

- Exportación de informes de casos restringida a Gestor y Administrador. Los permisos de descarga de auditoría se mantienen separados.
- Respaldo previo a cambios de esquema, verificación del volcado y prueba de restauración en PostgreSQL temporal. Las migraciones se aplican dentro de una transacción.
- Auditoría de navegación pública y autenticada. Resultado separado del código HTTP y salida inferida cuando expira la visita.
- Respaldo Gemini ampliado para fallos propios del proveedor Groq. Diagnóstico cloud bajo demanda y mejoras en el arranque en frío.
- TOTP opcional, semillas cifradas, verificación contra reutilización, códigos de recuperación de un solo uso y revocación de sesiones.
- Estudios de impacto operacional con criterios, observaciones comparables y evidencia separada del histórico DEMO.

## 2026-11-03

- Dashboard filtrado por fecha, tipo, severidad y equipo sobre todo el conjunto. Siete informes operativos y de gestión con exportación en PDF, Word y Excel.
- Auditoría de navegación autenticada, filtros y exportaciones. Se conservan las fases de acceso a la API y la protección por triggers.
- Perfil y cambio de contraseña, bloqueo temporal por intentos fallidos y permisos por acción con los cuatro roles existentes.
- Catálogos de activos y equipos, carga operativa, versionado de reglas y umbral, triaje humano, colaboración, notificaciones y salud detallada.
- Pruebas de los módulos en SQLite y de permisos, auditoría y exportaciones con PostgreSQL. Datos de capacitación identificados como DEMO.

| Área | Archivos fuente |
| --- | --- |
| API y persistencia | `backend/main.py`, `backend/platform.py`, `backend/security.py`, `backend/db.py`, `backend/classifier.py`, `backend/exports.py`, `backend/manage.py`, `backend/insights.py`, `backend/routing.py`, `backend/operations.py`, `db/schema.sql` |
| Interfaz | `frontend/src/main.tsx`, `frontend/src/api.ts`, `frontend/src/styles.css`, `frontend/src/ChatWidget.tsx`, `frontend/src/DashboardPanel.tsx`, `frontend/src/OperationsPanels.tsx` |
| Pruebas | `tests/test_extension.py`, `tests/live_platform.py`, `frontend/src/App.test.tsx` |
| Documentación | `README.md`, `docs/ANALISIS_TECNICO.md`, `docs/BRECHAS.md`, `CHANGELOG.md` |

El arranque y la suite compilaron los recursos servidos desde `frontend/dist`.
