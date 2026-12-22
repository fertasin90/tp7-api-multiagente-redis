# TP7 — API asíncrona y monitoreo del orquestador

Pre-entrega 7 de AI Engineering. Expone el sistema multiagente del TP6 mediante
FastAPI. Reutiliza supervisor, investigador, analista y fuentes ficticias de
envíos en una carpeta independiente; no importa archivos del TP6 en ejecución.

**Requisito obligatorio: Python 3.12 o superior. Python 3.11 no es compatible.**
Se verificó con Python 3.12.14, versión indicada también en `.python-version`.

**Implementación y evidencia verificadas:** 48 pruebas aprobadas, Redis real,
API ejecutada desde Windows y Docker, cinco solicitudes OpenAI concurrentes y
capturas reales de Phoenix. Repositorio público publicado, clonado sin
credenciales y verificado con 48 pruebas aprobadas en GitHub Actions.
Ver `evidence/estado_verificacion.json` y `screenshots/README.md`.

Repositorio de entrega: [tp7-api-multiagente-redis](https://github.com/fertasin90/tp7-api-multiagente-redis).

## Qué cambia respecto del TP6

| TP6 | TP7 |
| --- | --- |
| Una ejecución desde terminal. | API REST que recibe trabajos y devuelve un ID sin esperar al modelo. |
| SQLite para checkpoints. | `AsyncRedisSaver` oficial y estado de trabajos en Redis. |
| Ejecución directa del grafo. | Cola durable Redis Streams y pool de workers asíncronos. |
| Traza JSON local. | Instrumentación OpenInference/LangChain enviada por OTLP a Phoenix. |
| Sin pausa externa. | `interrupt()` antes de una reserva ficticia; aprobación por endpoint. |

Las tarifas, empresas y reservas son **ficticias**. El ejemplo compara 120 envíos
a CABA, hasta tres días hábiles desde despacho. Rápido Sur cuesta 528.000,00 ARS
mensuales y es la alternativa más barata que cumple el plazo.

## Arquitectura

```mermaid
flowchart LR
    Cliente -->|POST /tasks| API[FastAPI]
    API -->|Transacción: job + mensaje| Redis[(Redis 8)]
    API -->|202 + job_id| Cliente
    Redis --> Workers[Workers async]
    Workers --> Grafo[Orquestador LangGraph]
    Grafo <-->|Checkpoints| Redis
    Cliente -->|GET /tasks/id| API
    Grafo -->|interrupt| Espera[WAITING_APPROVAL]
    Cliente -->|POST /tasks/id/approve| API
    API -->|Decisión + reencolar| Redis
    Grafo -->|OpenInference / OTLP| Phoenix[Phoenix: trazas, costos y latencia]
```

`app/orchestrator/` contiene la adaptación del dominio del TP6. `app/graph.py`
es su punto de entrada para la API. Cada especialista mantiene su subgrafo
ReAct, herramientas acotadas y proyecciones de contexto.

### Endpoints

Todos los endpoints `/tasks` exigen `Authorization: Bearer <API_TOKEN>`.
El token se guarda en `.env`, nunca en ejemplos públicos. `/health` no lo exige.

| Método y ruta | Comportamiento |
| --- | --- |
| `POST /tasks` | Valida, persiste y encola atómicamente. Devuelve `202`, `job_id`, `status_url` y cabecera `Location`. |
| `GET /tasks/{id}` | Devuelve el estado y el resultado, error o aprobación pendiente. |
| `POST /tasks/{id}/approve` | Acepta una decisión externa solo en `WAITING_APPROVAL`, la persiste y reencola. |
| `GET /health` | Comprueba Redis y muestra workers activos. |
| `GET /docs` | Documentación interactiva de FastAPI. |

Ejemplo de cuerpo para crear un trabajo:

```json
{
  "question": "Compará 120 envíos a CABA con un plazo máximo de 3 días hábiles",
  "mode": "offline",
  "operation": "compare",
  "batch_id": "prueba-manual"
}
```

`offline` usa modelos simulados explícitos, con el grafo y herramientas reales.
`openai` usa OpenAI y consume saldo; requiere `ENABLE_OPENAI=true` en el servidor.
`operation=reserve` solicita la operación crítica de reserva ficticia.

### Estados y manejo de errores

```text
PENDING → RUNNING → SUCCEEDED / INCOMPLETE / FAILED
                    ↓
              WAITING_APPROVAL
                    ↓ decisión externa
                 PENDING → RUNNING → SUCCEEDED / REJECTED / FAILED
```

`INCOMPLETE` significa falta de evidencia o un límite de negocio. Una excepción
del grafo, del modelo o un timeout produce `FAILED`, con error acotado y fecha
de cierre. El cliente no debe seguir esperando esos estados terminales.

Los endpoints y Redis usan I/O asíncrono. El acceso a documentos del dominio y
las validaciones que leen archivos se ejecutan mediante herramientas en threads
o `asyncio.to_thread`. Las llamadas al LLM usan `ainvoke`. El exportador de trazas
trabaja en batch y su `force_flush` se realiza fuera del event loop.

Redis Streams conserva mensajes pendientes. Las actualizaciones de estado usan
`WATCH/MULTI/EXEC` para impedir que dos workers reclamen el mismo trabajo o que
dos aprobaciones se acepten a la vez. Los mensajes se confirman tras persistir
el resultado. Si Redis no está disponible, la API devuelve `503`; el worker no
afirma que guardó un estado que no pudo persistir.

Un mensaje abandonado en `RUNNING`, con edad superior a dos veces el timeout,
termina en `FAILED` en lugar de repetir ciegamente llamadas pagas. Los `PENDING`
abandonados pueden recuperarse. Esto es una política conservadora de recuperación,
no una garantía de ejecución exactamente una vez del LLM.

## Aprobación humana

La política del servidor considera crítica la operación `reserve`, porque
crea un registro persistente. El flujo investiga y calcula; después ejecuta
`interrupt()` antes del efecto. Se guarda el checkpoint y el job pasa a
`WAITING_APPROVAL` sin mantener un worker ocupado esperando a la persona.

Al aprobar, el worker usa `Command(resume=...)` con el **mismo thread_id=job_id**.
La reserva se persiste con `SET NX`, por lo que repetir el efecto no crea otra
reserva. Si se rechaza, el trabajo termina `REJECTED` y no hay reserva. Las
fuentes se vuelven a verificar antes del efecto.

El nodo de aprobación está fuera de los wrappers de especialistas: no se
captura por accidente la interrupción de LangGraph. Antes de `interrupt()` no
se ejecutan efectos secundarios. No hay aprobación automática en el worker.

## Preparación en Windows / VS Code

Clonar y trabajar dentro de la carpeta del repositorio, llamada **TP7** en el
entorno de desarrollo original:

```powershell
git clone https://github.com/fertasin90/tp7-api-multiagente-redis.git
cd tp7-api-multiagente-redis
```

Comprobar la versión antes de instalar: el Python predeterminado de otra máquina
puede ser 3.11.

```powershell
py -3.12 --version
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe --version
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

`py -3.12` selecciona explícitamente una instalación de Python 3.12 en Windows.
Si informa que no está instalada, instalar Python 3.12 o una versión posterior
antes de crear la venv. Si se usa otra versión compatible, seleccionar su
ejecutable explícitamente. Una venv creada con Python 3.11 debe reemplazarse por
una nueva creada con el intérprete correcto; editar `requires-python` no corrige
el entorno. La instalación estándar `python -m pip install -e .` también está
soportada, ejecutándola desde TP7 con el Python de esa venv.

En Linux/macOS, el equivalente con Python 3.12 instalado es:

```bash
python3.12 --version
python3.12 -m venv .venv
.venv/bin/python -m pip install -c requirements-lock.txt -e .
```

`pyproject.toml` es la fuente de dependencias directas. Para usar las versiones
transitivas verificadas en Windows/Python 3.12:

```powershell
.\.venv\Scripts\python.exe -m pip install -c requirements-lock.txt -r requirements.txt
```

La primera vez, crear `.env` desde `.env.example` si no existe. Completar
`OPENAI_API_KEY` y un `API_TOKEN` propio de al menos 16 caracteres. No sobrescribir
un `.env` ya configurado. La plantilla pública contiene ambos campos vacíos.
`API_TOKEN` protege esta API; es diferente de la clave de OpenAI.

```powershell
.\.venv\Scripts\python.exe scripts/verificar_entorno.py
```

### Levantar Redis y Phoenix reales

Se necesita Docker Desktop funcionando con contenedores Linux y el indicador
**Engine running**. En Windows puede requerir WSL 2 y reiniciar el sistema.
Se verificó en esta computadora con Docker Desktop y WSL 2.

```powershell
docker compose -p tp7 up -d redis phoenix
.\.venv\Scripts\python.exe scripts/verificar_entorno.py --servicios
```

Redis 8 incluye JSON y Query Engine, requeridos por el checkpointer oficial.
Un Redis antiguo sin esos módulos no alcanza. Compose fija Redis `8.2.1` y
Phoenix `version-23.2.0`; ambos contenedores se iniciaron y verificaron realmente.
Compose desactiva explícitamente la autenticación de **Phoenix local**, porque
las versiones recientes la activan dentro de Docker. El puerto se publica solo
en `127.0.0.1`; esta configuración no debe exponerse en un servidor público.
La API del TP mantiene su propio `API_TOKEN`.

Se usan volúmenes para Redis AOF y datos de Phoenix. `docker compose down`
conserva los volúmenes; agregar `-v` los elimina. Los puertos del host están
limitados a `127.0.0.1`.

### Levantar la API desde VS Code

Dejar esta terminal ejecutándose:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Otra opción, con la API también en Docker:

```powershell
docker compose -p tp7 up -d --build
```

No ejecutar las dos opciones de API a la vez en el puerto 8000. Dentro de
Compose las direcciones de Redis y Phoenix se ajustan a sus nombres de servicio.

Direcciones:

- API y documentación: `http://127.0.0.1:8000/docs`.
- Salud: `http://127.0.0.1:8000/health`.
- Phoenix: `http://127.0.0.1:6006`.

## Probar sin copiar secretos a la terminal

`scripts/cliente.py` lee el token privado y solo muestra la respuesta pública.

```powershell
.\.venv\Scripts\python.exe scripts/cliente.py crear
.\.venv\Scripts\python.exe scripts/cliente.py estado JOB_ID
```

Reemplazar `JOB_ID` por el identificador devuelto al crear el trabajo.

Para observar la pausa humana:

```powershell
.\.venv\Scripts\python.exe scripts/cliente.py crear --reserva
.\.venv\Scripts\python.exe scripts/cliente.py estado JOB_ID
```

Cuando esté en `WAITING_APPROVAL`, enviar **una** de estas decisiones:

```powershell
.\.venv\Scripts\python.exe scripts/cliente.py aprobar JOB_ID
.\.venv\Scripts\python.exe scripts/cliente.py aprobar JOB_ID --rechazar
```

La primera aprueba y la segunda rechaza. Son alternativas. Luego consultar el
estado. Para el modo pago, habilitar `ENABLE_OPENAI=true`, reiniciar la API y
añadir `--real` al comando `crear`.

## Prueba de cinco solicitudes concurrentes y capturas

Primero probar API/Redis reales con modelos simulados:

```powershell
.\.venv\Scripts\python.exe scripts/load_test.py
```

Para la evidencia de costos reales, con OpenAI habilitado:

Antes de iniciar esa corrida, poner `ENABLE_OPENAI=true` y un nombre de proyecto
Phoenix nuevo en `.env`, por ejemplo `PHOENIX_PROJECT_NAME=tp7-carga-real-01`.
Reiniciar la API para aplicar los cambios. Así el tablero agrupa exactamente
las cinco ejecuciones y no mezcla corridas offline o anteriores.

```powershell
.\.venv\Scripts\python.exe scripts/load_test.py --real
```

El script lanza exactamente **cinco POST mediante `asyncio.gather`**, espera con
timeout finito y guarda IDs, estados, tiempos y tokens en `evidence/load-*.json`.
Cada corrida usa `batch_id` único, también enviado como metadata de la traza.

La instrumentación activa crea spans de ejecución y nodos. OpenInference
instrumenta las llamadas LangChain y adjunta modelo/tokens; **Phoenix calcula
el costo** con su catálogo de precios. No se fabrican costos desde el script.
Los wrappers de llamadas usan CHAIN, para no duplicar spans LLM en el cómputo.
El procesador de spans conserva ejecuciones, agentes, herramientas y llamadas
LLM, y excluye las trazas HTTP de polling. Esas peticiones siguen en los logs
de Uvicorn. Esto evita distorsionar el p95 con consultas de estado de pocos ms.

En Phoenix, seleccionar el proyecto, localizar las cinco ejecuciones raíz de
ese lote por `metadata.batch_id` y fecha, y capturar en `screenshots/`:

1. Las cinco trazas con sus IDs y nodos.
2. El costo por ejecución calculado por la plataforma a partir de tokens reales.
3. La latencia p95 del dashboard para ese mismo lote.

Revisar cuál nodo concentra latencia y cuál consume más tokens. Si Phoenix no
reconoce el modelo o no muestra costos, resolverlo antes de dar la evidencia
por completa. Las capturas deben evitar mostrar secretos o archivos `.env`.

El reporte del cliente calcula otro p95: **fin a fin**, incluyendo cola y polling,
por método nearest-rank. Con cinco muestras coincide con el máximo y es una
muestra pequeña. No reemplaza ni debe confundirse con el p95 de ejecución que
se ve en Phoenix. Las pausas humanas se prueban aparte del lote de comparación.

### Evidencia incluida de la corrida final

Lote **`load-90c0e57dcecc`**, proyecto Phoenix **`tp7-validacion-final`**:

| Medición | Resultado |
| --- | --- |
| Solicitudes simultáneas / resultado | 5 / todas `SUCCEEDED` |
| Tiempo de devolución del POST | 46,2 a 176,5 ms |
| p95 de ejecución calculado por Phoenix | 18.345,10 ms (18,35 s) |
| p95 del cliente, incluyendo cola y polling | 18.706,47 ms |
| Tokens de entrada / salida | 27.506 / 3.832 |
| Costo total estimado por Phoenix | USD 0,0060795 |

| Trabajo (inicio del ID) | Tokens totales | Costo por ejecución en USD |
| --- | ---: | ---: |
| `b0a2af33` | 6.222 | 0,0011880 |
| `5f8d29d8` | 6.296 | 0,0012900 |
| `05635062` | 6.262 | 0,0011985 |
| `11470179` | 6.227 | 0,0011775 |
| `9fc2c122` | 6.331 | 0,0012255 |

Los precios de esta tabla son los calculados por Phoenix, incluido el desglose
de tokens cacheados cuando el proveedor lo informó; no son un presupuesto fijo
ni una factura de OpenAI. El costo corresponde **solo a esta corrida final**.
Las corridas previas de depuración se conservan localmente en `.cache`, fuera
de la entrega. La evidencia publicada identifica la corrida final.

Las [capturas reales](screenshots/README.md) muestran las cinco ejecuciones,
el costo por ejecución, su desglose y el p95. Phoenix redondea costos pequeños
como `<$0.01` en la tabla; el tooltip muestra más precisión.
Los identificadores y valores completos están en
[`evidence/phoenix-load-90c0e57dcecc.json`](evidence/phoenix-load-90c0e57dcecc.json).

El supervisor concentró 14.926 de los 31.338 tokens y 30,98 s acumulados de
llamadas LLM entre los cinco trabajos. Investigador: 6.669 tokens y 22,98 s;
analista: 9.743 tokens y 25,40 s. Esto refleja sus tres decisiones por tarea,
frente a dos llamadas por especialista. Las duraciones acumuladas de llamadas
no son la latencia de una petición: los cinco trabajos corrieron simultáneamente.

Para volver a consultar esas métricas, sin generar nuevas respuestas pagas:

```powershell
.\.venv\Scripts\python.exe scripts/evidencia_phoenix.py evidence/load-90c0e57dcecc.json --project tp7-validacion-final
```

El script solo lee Phoenix, verifica que el proyecto contiene exactamente las
cinco trazas del reporte y conserva los valores calculados por la plataforma.
Requiere que las trazas sigan presentes en el volumen local de Phoenix; los JSON
y las capturas incluidos en el repositorio se pueden revisar sin ese volumen.
Después de capturar la corrida final, la API local volvió al proyecto
`tp7-orquestador` para que las pruebas posteriores no alteren ese tablero.

## Pruebas automatizadas

Las pruebas no requieren clave de OpenAI ni `.env`. La configuración de prueba
usa un token ficticio y modelos dobles; nunca realiza llamadas pagas.

```powershell
.\.venv\Scripts\python.exe --version
.\.venv\Scripts\python.exe -m unittest discover -v
.\.venv\Scripts\python.exe -m pip check
```

Sin habilitar la integración de Redis, el resultado esperado es **47 pruebas
aprobadas y 1 omitida**. La omisión se identifica explícitamente; para ejecutar
las 48, iniciar Redis y usar las instrucciones de integración de esta sección.

Las pruebas locales usan `fakeredis`, checkpoint en memoria y modelos dobles.
Verifican API asíncrona, cinco workers sin bloquear, errores a FAILED, fuentes,
cálculos, contexto, transiciones concurrentes, aprobación, rechazo, idempotencia
e instrumentación con un exportador de spans en memoria. No consumen OpenAI y
**no prueban por sí solas la persistencia real de Redis ni el dashboard**.

Verificación realizada: **48 pruebas aprobadas, sin omisiones**, habilitando
la integración con Redis real. `pip check` no encontró incompatibilidades.
La suite ampliada pasó en Windows/Python 3.12.14 y en Linux dentro de Docker
con Python 3.12.16. La ejecución de Linux se realizó con las claves vacías.
También se construyó la imagen de la API y se ejecutó dentro de ella una tarea
offline completa con Redis real. La suite y esa prueba de Docker no consumen IA;
la corrida de carga marcada `--real` sí consume OpenAI.

Se verificó además un `git clone` del repositorio local en una carpeta limpia,
sin `.env` ni la venv original. Se creó otro entorno, se instalaron las
dependencias con `requirements-lock.txt` y pasaron las **45 pruebas iniciales**,
incluida Redis real, junto con `pip check` (commit `2fab767`). La suite actual
agrega tres escenarios de conflictos del grafo. Después de agregarlos se
actualizó ese clon, se verificó `pip install -c requirements-lock.txt -e .` y
pasaron las **48 pruebas** con Redis real y `pip check` (commit `0242005`).
No se copian claves privadas al clon de comprobación.
También se verificó un clon anónimo desde el repositorio público de GitHub,
sin `.env` ni `.venv`, con los archivos y las cuatro capturas de la entrega.

Para ejecutar la suite completa, incluida la integración con Redis real:

```powershell
docker compose -p tp7 up -d redis
$env:RUN_REDIS_TESTS = "1"
.\.venv\Scripts\python.exe -m unittest discover -v
Remove-Item Env:RUN_REDIS_TESTS
```

La prueba de Redis incluida cierra y vuelve a abrir `AsyncRedisSaver`, recupera la pausa y
reanuda una reserva con el mismo hilo. Sin el servicio se omite explícitamente.

### Conflictos entre agentes y corrección antes de finalizar

`tests/test_graph_conflicts.py` ejecuta el grafo completo y las herramientas de
tarifas/cálculo reales con fallos inyectados deliberadamente en los resultados
de los especialistas. El doble del modelo propone finalizar prematuramente;
la rúbrica debe impedirlo. Son pruebas de regresión sin OpenAI, no evidencia de
que un modelo real haya cometido esos errores durante la corrida de carga.

| Conflicto forzado | Comportamiento comprobado |
| --- | --- |
| El investigador entrega una tarifa de un centavo que contradice la fuente. | El supervisor rechaza la finalización, devuelve feedback al investigador y solo termina después de recuperar las tarifas correctas y recalcular. |
| El analista entrega un costo incorrecto y recomienda otra alternativa. | Se pide corregir el análisis antes de solicitar aprobación humana. Tras una aprobación externa simulada de test, solo se registra la reserva correcta. |
| El investigador repite el resultado inconsistente. | Se agota el límite de revisiones y se cierra `INCOMPLETE`, sin reserva ni recomendación presentada como válida. |

Para ejecutar solamente esos tres casos:

```powershell
.\.venv\Scripts\python.exe -m unittest -v tests.test_graph_conflicts
```

### Ejecución automática en GitHub Actions

El workflow `.github/workflows/tests.yml` se dispara en cada push, pull request
o ejecución manual. Prepara Python según `.python-version`, instala desde cero
con las versiones de `requirements-lock.txt`, inicia Redis 8.2.1 y ejecuta la
suite completa con `RUN_REDIS_TESTS=1`. También ejecuta `pip check`.

No utiliza secretos de OpenAI ni necesita Phoenix para los tests: la prueba de
instrumentación usa un exportador en memoria. Las capturas reales de Phoenix
se incluyen por separado como evidencia de la corrida paga ya realizada.
La [primera ejecución remota verificada](https://github.com/fertasin90/tp7-api-multiagente-redis/actions/runs/51186848635)
instaló el proyecto desde cero con Python 3.12.14, pasó `pip check` y aprobó las
48 pruebas, incluida Redis real, sin API key. Las ejecuciones posteriores se
pueden consultar en la [pestaña Actions](https://github.com/fertasin90/tp7-api-multiagente-redis/actions).

## Variables y persistencia

| Variable | Propósito / valor inicial |
| --- | --- |
| `OPENAI_API_KEY` | Clave privada; vacía en la plantilla. |
| `OPENAI_MODEL` | `gpt-4o-mini`, heredado del TP6. |
| `ENABLE_OPENAI` | `false`: el servidor rechaza solicitudes pagas hasta habilitarlas. |
| `API_TOKEN` | Token privado para endpoints de trabajos y aprobación. |
| `REDIS_URL` | `redis://127.0.0.1:6379/0`; puede usar credenciales, nunca se imprime. |
| `REDIS_PREFIX` | `tp7`: espacio de nombres para jobs, cola, reservas y checkpoints. |
| `WORKER_COUNT` | `5` workers asíncronos dentro del proceso de la API. |
| `TASK_TIMEOUT_SECONDS` | `180` por fase de ejecución; no cuenta espera humana. |
| `JOB_TTL_SECONDS` | `604800` segundos: siete días de retención de jobs y reservas. |
| `QUEUE_MAX_LENGTH` | `10000`: límite de admisión de mensajes; no es un presupuesto monetario. |
| `MAX_SUPERVISOR_ROUNDS` | `6`: máximo de decisiones del supervisor. |
| `MAX_REFINEMENTS_PER_AGENT` | `1` corrección adicional por especialista. |
| `RECURSION_LIMIT` | `20` pasos del grafo principal. |
| `MAX_SPECIALIST_CONTEXT_CHARS` | `12000` caracteres; no equivale a tokens. |
| `OBSERVABILITY_ENABLED` | `true`: activa OTLP e instrumentación. |
| `PHOENIX_PROJECT_NAME` | `tp7-orquestador`: agrupa las trazas. |
| `PHOENIX_COLLECTOR_ENDPOINT` | `http://127.0.0.1:6006/v1/traces`. |

El checkpointer conserva sus claves un día más que los jobs; su TTL se configura
en **minutos** según la API de RedisSaver. No se utiliza `CHECKPOINTS_DB`: la
memoria de TP7 vive en Redis. Cambiar URL/prefijo cambia la memoria consultada,
sin migrar datos anteriores. Los tokens conocidos de las fases se acumulan en
el job; un timeout puede tener consumo todavía no confirmado por el proveedor.

## Límites de alcance

- Es un prototipo local del patrón de API de producción. No se publica en Internet
  automáticamente. El token compartido no implementa usuarios ni roles de aprobación.
- El worker usa tareas async del mismo proceso, permitido por la consigna; no Celery.
  Se recomienda una instancia de API con este pool para la demostración.
- Redis AOF con `appendfsync everysec` es durabilidad de desarrollo; un corte
  abrupto del host puede perder el último segundo. No es alta disponibilidad.
- Una caída de Phoenix puede impedir recibir trazas aunque la tarea termine;
  hay que comprobar su recepción y las capturas, no solo la configuración.
- El p95 incluido se obtuvo con cinco muestras en una computadora de desarrollo;
  no constituye una prueba de capacidad sostenida ni una garantía de rendimiento.

## Referencias

- Consigna de la pre-entrega 7 compartida en clase.
- [FastAPI y ciclo de vida](https://fastapi.tiangolo.com/advanced/events/).
- [Redis con LangGraph](https://redis.io/docs/latest/integrate/langgraph/).
- [LangGraph: interrupciones](https://docs.langchain.com/oss/python/langgraph/interrupts).
- [OpenInference LangChain](https://github.com/Arize-ai/openinference/tree/main/python/instrumentation/openinference-instrumentation-langchain).
- [Phoenix](https://github.com/Arize-ai/phoenix).
- [Docker Desktop en Windows](https://docs.docker.com/desktop/setup/install/windows-install/).
- [GitHub Actions: setup-python](https://github.com/actions/setup-python).
- [GitHub Actions: checkout](https://github.com/actions/checkout).
