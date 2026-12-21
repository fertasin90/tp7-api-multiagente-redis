# Capturas reales de Phoenix

Proyecto **tp7-validacion-final**, lote **load-90c0e57dcecc**. Las cinco tareas
se enviaron simultáneamente con `scripts/load_test.py --real` y finalizaron
`SUCCEEDED`. Se usó OpenAI real, con instrumentación activa; no son capturas de
modelos simulados ni gráficos elaborados fuera de Phoenix.

| Archivo | Qué muestra |
| --- | --- |
| [01-traza-agentes.jpg](01-traza-agentes.jpg) | Una ejecución con jerarquía de nodos, LLM, resultado y metadata del lote. |
| [02-costos-cinco-ejecuciones.jpg](02-costos-cinco-ejecuciones.jpg) | Las cinco ejecuciones, sus latencias y costo calculado por Phoenix. |
| [03-latencia-p95.jpg](03-latencia-p95.jpg) | Cinco trazas y p95 de **18,35 s**, visible en el tooltip del dashboard. |
| [04-desglose-costo.jpg](04-desglose-costo.jpg) | Detalle de costo por entrada, caché y salida para una ejecución. |

Phoenix redondea cada costo de la tabla a `<$0.01`; el tooltip muestra cuatro
decimales. El costo total del lote informado por Phoenix es **USD 0,0060795**.
Los valores completos, tokens e IDs están en
[phoenix-load-90c0e57dcecc.json](../evidence/phoenix-load-90c0e57dcecc.json).
El reporte de solicitudes es
[load-90c0e57dcecc.json](../evidence/load-90c0e57dcecc.json).

El p95 de Phoenix mide ejecución. El p95 del cliente incluye además cola y
polling y usa otro método: no son la misma medición. El tablero del proyecto
contiene solo estas cinco ejecuciones; las peticiones HTTP de estado se
conservan en logs y no se mezclan con las trazas del agente.

![p95 de la corrida real en Phoenix](03-latencia-p95.jpg)
