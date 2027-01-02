# llm-router

*[Read in English](README.md)*

Manda cada pregunta al modelo más barato que la pueda responder bien, y paga un modelo más
fuerte solo cuando hace falta. Después **mide** cuánto ahorra eso y cuánta calidad cuesta,
frente a usar siempre el modelo fuerte.

Es para un ingeniero que decide cómo servir una aplicación con LLM. Para cada política de
ruteo informa calidad, costo por pregunta, latencia y qué parte de las preguntas va a cada
modelo, al lado de dos puntos de referencia: *siempre el barato* y *siempre el fuerte*.

> **Estado:** construido, probado sin conexión con un cliente simulado, y medido con modelos
> reales el 2027-01-01/02 (gasto pago total US$1,16: prueba corta US$0,115, desarrollo
> US$0,594, reservadas US$0,453). **Resultado:** con este manual Haiku 5.5 solo aprobó 29 de las
> 32 preguntas reservadas, contra 31 de usar siempre Sonnet, al 7% del costo. El mejor ruteador,
> la cascada, aprobó 30 al 26% del costo. Rutear aporta poco acá; ver
> [Medidos (Claude)](#medidos-claude-desarrollo-y-reservadas). Las tablas simuladas más abajo
> están marcadas como simuladas.

## El problema

Un modelo fuerte cuesta unas 20 veces más por token que uno barato (Claude Sonnet 5.6 contra
Claude Haiku 5.5). La mayoría de las preguntas de una aplicación de soporte son consultas que
el modelo barato responde bien; unas pocas necesitan razonar en varios pasos. Un router puede
ahorrar casi toda la factura si sabe distinguirlas, y perder calidad si no. También hay
opciones más simples, por ejemplo el modelo fuerte con menos esfuerzo. La única forma de
elegir es medirlas todas con las mismas preguntas.

## Qué trae

| Parte | Qué hace |
|---|---|
| Set de referencia (`data/golden.jsonl`) | 80 preguntas sobre el manual de facturación de una empresa SaaS **ficticia** (`data/handbook.md`), escritas antes de ajustar ningún router. Divididas por tipo (24 de consulta, 20 de razonamiento, 20 de varios pasos, 16 que hay que rechazar) y por dificultad. |
| División fija (`data/split.json`) | 48 de desarrollo / 32 reservadas, estratificadas por tipo, a partir de un hash con sal de cada id. Las políticas se ajustan solo con desarrollo; las reservadas se corren una sola vez, después de congelar la configuración en un commit. |
| Políticas | `always-cheap`, `always-strong`, `always-strong-low` (puntos de referencia); `heuristic` (reglas de palabras clave y números); `classifier` (una regresión logística chica, sin conexión, sobre rasgos de la pregunta, entrenada con desarrollo); `cascade` (responde el modelo barato, el mismo modelo revisa su borrador contra el manual, y la pregunta pasa al modelo fuerte solo si la revisión dice *escalar*). |
| Juez | Claude Opus 5.6 califica cada respuesta como *aprobada / parcial / fallida* contra una respuesta de referencia. No es ninguno de los modelos evaluados. Al lado corre un chequeo gratuito de datos clave. |
| Tope de gasto | Cada llamada reserva primero su costo máximo posible, y la corrida se detiene **antes** de cualquier llamada que pudiera pasar el tope. |
| Registro de llamadas | Cada llamada al modelo se guarda en SQLite con un hash del pedido completo. Las políticas comparten respuestas (la del modelo barato se paga una vez), y una corrida detenida se retoma sin pagar dos veces. |
| Registro de corridas | Cada corrida guarda su configuración, el commit, el hash del set, y por pregunta: ruta, modelo, tokens, costo, latencia, respuesta y nota. |
| Informe, panel, control | Un informe en Markdown, un gráfico de costo contra calidad en Streamlit, y un control de regresión en CI con pisos, techos y una línea de base guardada en el repo. |

## Arquitectura

```mermaid
flowchart LR
    G[Set de referencia<br/>80 preguntas<br/>desarrollo / reservadas] --> R[Ejecutor]
    P[Políticas<br/>heuristic · classifier · cascade<br/>+ always-cheap / always-strong] --> R
    R -->|cada política rutea<br/>cada pregunta| GW[Pasarela]
    GW -->|ya pagada| L[(Registro de llamadas<br/>SQLite)]
    GW -->|nueva: reserva el máximo| B{Tope de gasto}
    B -->|debajo del tope| C[Cliente del modelo<br/>Anthropic · compatible con OpenAI · simulado]
    B -->|lo pasaría| X[Se detiene limpia,<br/>se puede retomar]
    C --> L
    R --> J[Juez<br/>Opus 5.6]
    J --> GW
    R --> S[(Registro de corridas<br/>SQLite)]
    S --> REP[Informe]
    S --> D[Panel<br/>costo contra calidad]
    S --> GATE[Control en CI<br/>contra línea de base]
```

## Cómo correrlo localmente (sin conexión, sin cuenta)

Windows PowerShell, Python 3.11 o más nuevo. Todo esto usa el cliente simulado: sin red, sin
claves, sin costo.

```powershell
git clone https://github.com/piterramon33/llm-router.git
```

```powershell
cd llm-router
```

```powershell
python -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev,dashboard]"
```

```powershell
.\.venv\Scripts\llm-router.exe validate
```

```powershell
.\.venv\Scripts\llm-router.exe run --profile fake --split dev --label sim-dev
```

```powershell
.\.venv\Scripts\llm-router.exe report --label sim-dev
```

```powershell
.\.venv\Scripts\llm-router.exe gate --label sim-dev
```

```powershell
.\.venv\Scripts\llm-router.exe dashboard
```

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Otros comandos: `estimate` (costo de una corrida antes de hacerla), `train` (reentrenar el
clasificador con desarrollo), `baseline` (guardar los números de una corrida como línea de
base del control), `report --list`.

### Correrlo contra Claude (pago)

1. Instalar el extra de Claude: `.\.venv\Scripts\python.exe -m pip install -e ".[claude]"`.
2. Credenciales: `ANTHROPIC_API_KEY` como variable de entorno de usuario de Windows, o en
   `.env` (copiar `.env.example`). La clave se lee solo dentro del proceso: nunca se muestra,
   se registra ni se guarda.
3. Estimar primero: `.\.venv\Scripts\llm-router.exe estimate --profile claude --split dev`.
4. Lanzarla separada de la terminal, con un tope en dólares, para que siga aunque se cierre:
   `.\scripts\run-eval.ps1 -Split dev -PerType 2 -Cap 1 -Workers 1 -Label smoke`.
   Si se detiene antes, se vuelve a lanzar con `-Resume <id de corrida>`. Las llamadas ya
   pagadas se reutilizan.

`run --profile claude` no arranca sin `--allow-paid` y un `--cap` explícito.

## Resultados

### Simulados (cliente simulado sin conexión): muestran cómo funciona la herramienta, no cómo rinden los modelos reales

El cliente simulado responde desde el set de referencia con una probabilidad de acierto fija
e **inventada**. Por ejemplo, el nivel barato acierta el 95% de las preguntas fáciles y el 35%
de las difíciles; el fuerte, el 98% y el 86%. También penaliza las preguntas de varios pasos,
y tiene una autorrevisión que detecta el 80% de los borradores equivocados. Los tokens y las
latencias también son simulados. Usa los precios de lista reales, así que las *proporciones*
son realistas, pero los números de calidad valen lo que valen esas cifras inventadas.
Desarrollo, 48 preguntas:

| Política | Calidad | Costo por pregunta | Costo frente a always-strong | Calidad frente a always-strong | Latencia p50 / p95 | Enviadas al fuerte |
|---|---|---|---|---|---|---|
| always-cheap | 70,8% | US$0,00010 | 3% | −18,8 pts | 1,0 s / 1,1 s | 0% |
| always-strong | 89,6% | US$0,00370 | 100% | — | 5,3 s / 5,5 s | 100% |
| always-strong-low | 83,3% | US$0,00178 | 48% | −6,2 pts | 3,2 s / 3,4 s | 100% |
| heuristic | 81,2% | US$0,00169 | 46% | −8,3 pts | 1,0 s / 5,5 s | 44% |
| classifier | 77,1% | US$0,00116 | 31% | −12,5 pts | 1,0 s / 5,4 s | 29% |
| cascade | 89,6% | US$0,00115 | 31% | +0,0 pts | 1,7 s / 7,1 s | 27% |

En la simulación, la cascada iguala a always-strong por el 31% del costo. Sus preguntas más
lentas son más lentas, porque pagan un borrador, una revisión y una respuesta fuerte, una
detrás de otra. Ese resultado sale sobre todo de la precisión inventada de la autorrevisión.
**Si una autorrevisión real de Haiku es así de buena es justamente lo que tiene que medir la
corrida paga.**

### Medidos (Claude): desarrollo y reservadas

**Prueba corta (2027-01-01).** 8 preguntas, 2 por tipo, para comprobar todo el circuito. Costó
**US$0,115** con un tope de US$1: 56 llamadas, todas bien, sin rechazos, cada respuesta del
modelo pedido, y el manual leído de la caché en cada llamada.

**Corrida de desarrollo (2027-01-01, corrida `20270101-211739-f96c69`).** Las 48 preguntas de
desarrollo. Costó **US$0,594** con un tope de US$2,50 (las 8 de la prueba corta se reutilizaron
gratis del registro de llamadas). Respuestas aprobadas sobre 48, según el juez Opus:

| Política | Aprobadas | Costo por pregunta | Costo frente a always-strong | Enviadas al fuerte |
|---|---|---|---|---|
| always-cheap (Haiku 5.5) | 47 / 48 | US$0,00014 | 5% | 0% |
| always-strong (Sonnet 5.6) | 47 / 48 | US$0,00267 | 100% | 100% |
| always-strong-low (Sonnet 5.6, esfuerzo bajo) | 48 / 48 | US$0,00200 | 75% | 100% |
| heuristic | 47 / 48 | US$0,00139 | 52% | 44% |
| classifier | 47 / 48 | US$0,00101 | 38% | 29% |
| cascade | 47 / 48 | US$0,00066 | 25% | 10% |

Lo que muestra:

- **Con este manual el nivel barato ya está en el techo.** Haiku aprobó 47 de 48, incluidas
  las 10 preguntas marcadas como difíciles. Toda diferencia de la tabla es de una pregunta como
  mucho, que con n = 48 es ruido.
- **Por eso, en desarrollo, always-cheap le gana a todos los ruteadores**: las mismas
  aprobadas al 5% del costo de always-strong, contra 25–52% de los ruteadores. El ruteo pagó
  llamadas al nivel fuerte que no cambiaron ningún veredicto.
- El único fallo del barato es `rf-05`, una pregunta que el manual no responde: Haiku afirmó
  una política en vez de decir que el manual no lo trata. Todos los ruteadores la mandaron al
  barato, así que los cuatro comparten ese fallo. La cascada escaló 5 preguntas que no lo
  necesitaban y se quedó con esta.
- El único parcial de Sonnet (`rf-09`) también es de rechazo, y Sonnet con esfuerzo bajo la
  aprobó. Los dos fallos son preguntas de rechazo: es el único punto donde los niveles difieren.
- La latencia no es comparable entre filas: las 8 de la prueba corta corrieron con 1 proceso y
  el resto con 4, en una máquina muy cargada.

**Sin ajuste.** El plan era ajustar el umbral de la heurística y el clasificador con
desarrollo. Con un solo fallo del barato en 48 no hay contra qué ajustar: cualquier cambio
se adaptaría solo a `rf-05` o convertiría a los ruteadores en always-cheap. La configuración
de las políticas queda congelada sin cambios, y no se tocaron el set de preguntas, las
referencias ni el prompt del juez después de ver estos resultados.

**Corrida con las reservadas (2027-01-02, corrida `20270101-235824-7ffb9c`).** Las 32
preguntas que no se usaron para ninguna decisión, corridas una sola vez con la configuración
congelada. Costó **US$0,453** con un tope de US$2.

| Política | Aprobadas | Parciales | Puntaje del juez | Costo por pregunta | Costo frente a always-strong | Latencia p50 / p95 | Enviadas al fuerte |
|---|---|---|---|---|---|---|---|
| always-cheap (Haiku 5.5) | 29 / 32 | 3 | 95,3% | US$0,00016 | 7% | 1,8 s / 10,2 s | 0% |
| always-strong (Sonnet 5.6) | 31 / 32 | 1 | 98,4% | US$0,00235 | 100% | 2,4 s / 4,3 s | 100% |
| always-strong-low (Sonnet 5.6, esfuerzo bajo) | 31 / 32 | 1 | 98,4% | US$0,00190 | 81% | 2,2 s / 3,4 s | 100% |
| heuristic | 30 / 32 | 2 | 96,9% | US$0,00119 | 51% | 2,0 s / 10,2 s | 47% |
| classifier | 29 / 32 | 3 | 95,3% | US$0,00079 | 33% | 1,9 s / 10,2 s | 22% |
| cascade | 30 / 32 | 2 | 96,9% | US$0,00062 | 26% | 2,9 s / 11,3 s | 12,5% |

La latencia se midió con 4 procesos en una máquina muy cargada: sirve para comparar, no como valor absoluto.
Ninguna respuesta se juzgó *fallida*; todo lo que no aprobó es *parcial*: una respuesta correcta
a la que le faltó un dato que pide la referencia.

- **La diferencia entre niveles es de 2 preguntas sobre 32.** Los parciales de Haiku son
  `rf-15`, `rs-03` y `rs-13`; el único parcial de Sonnet es `rs-03`, que todas las políticas
  fallaron igual.
- **La cascada recuperó una de las dos** (`rf-15`, donde la autorrevisión de Haiku escaló), al
  26% del costo de always-strong. También escaló `rf-16` y `rs-04`, que no lo necesitaban, y
  `rs-03`, donde escalar no ayudó. Dejó `rs-13` en el nivel barato.
- **La heurística llegó al mismo 30 / 32 al doble del costo de la cascada** (51%), y el
  clasificador solo igualó a always-cheap (29 / 32) pagando el 33%.
- **Es muy poco para ordenar los ruteadores.** Una pregunta vale 3 puntos acá. Sobre las 80
  preguntas (desarrollo más reservadas), always-cheap aprobó 76 y always-strong 78.

**Conclusión.** Con este manual, Haiku 5.5 solo responde casi todo, a cerca del 5–7% del costo de
usar siempre Sonnet 5.6. La cascada es el mejor ruteador medido: cierra parte de la pequeña
diferencia a cerca de un cuarto del costo. Pero lo que cierra es una o dos preguntas de 32, así
que la lectura honesta es que rutear aporta poco en esta carga. Lo que el proyecto sí muestra es
cómo medirlo antes de construir un ruteador: mantener always-cheap en la comparación, congelar
la configuración antes de la corrida con las reservadas, y publicar el resultado aunque gane la
referencia barata. La latencia es el único costo que agrega la cascada: su mediana es 2,9 s
contra 1,8 s de always-cheap, porque las preguntas escaladas pagan dos respuestas y una
revisión. La cola lenta de Haiku (p95 de unos 10 s, contra unos 4 s de Sonnet) pasa a todas las
políticas que lo usan.

## Costo de una corrida de evaluación

Según `llm-router estimate --profile claude`, con precios revisados el **2026-12-29** en
<https://platform.claude.com/docs/en/about-claude/pricing> (dólares por millón de tokens):

| Modelo | Rol | Entrada | Salida | Lectura de caché |
|---|---|---|---|---|
| claude-haiku-5-5 | nivel barato, autorrevisión | 0,10 | 0,50 | 0,01 |
| claude-sonnet-5-6 | nivel fuerte | 2 | 10 | 0,10 |
| claude-opus-5-6 | juez | 4 | 20 | 0,20 |

| Corrida | Preguntas | Costo esperado | Tope propuesto |
|---|---|---|---|
| Prueba corta (2 por tipo) | 8 | ~US$0,23 (medido: US$0,115) | US$1 |
| Desarrollo | 48 | ~US$1,34 (medido: US$0,594) | US$2,50 |
| Reservadas | 32 | ~US$0,90 (medido: US$0,453) | US$2 |

En las corridas medidas, cerca de dos tercios del costo (66–68%) fue el juez Opus. Haiku 5.5 cuesta más por encima de 100K tokens de entrada;
estos pedidos rondan los 2.5K. El estimado supone unos 300 tokens de salida por respuesta, 250
por autorrevisión y 250 por llamada al juez (incluido el razonamiento, que se cobra como
salida): más o menos el doble de lo que midió la prueba corta. El costo real se calcula con el uso de
tokens que devuelve cada llamada, y el tope limita lo que una corrida puede gastar de verdad.

## Decisiones que conviene saber

- **Sin respaldo ante rechazos.** La API de Claude puede reintentar automáticamente un
  pedido rechazado con otro modelo. Acá está apagado, para que nunca se cambie en silencio el
  modelo que se está evaluando. Una respuesta rechazada queda como `refused`, vale 0, y la
  cascada la escala.
- **El esfuerzo se fija explícitamente** en cada llamada. En estos modelos el razonamiento no
  se puede apagar, se cobra como salida y por defecto usa esfuerzo medio.
- **El manual va en cada prompt de sistema, en caché.** Las preguntas son a libro abierto: se
  evalúa razonar sobre el texto dado, no lo que cada modelo tenga memorizado.
- **El costo del ruteo cuenta.** La autorrevisión de la cascada entra en su costo y su
  latencia. El costo del juez se informa aparte, porque es el costo de evaluar, no de servir.
- **La latencia es la suma de los tiempos registrados** de las llamadas de cada política, en
  orden. No está medida bajo carga.

## Lo que no está verificado

- **Los modelos reales se corrieron solo tres veces** (prueba corta, desarrollo y reservadas,
  2027-01-01/02), con un solo manual ficticio. Nada de esto dice cómo se comparan los niveles
  con otro contenido.
- **El cliente compatible con OpenAI** (Gemini, OpenRouter) está escrito y probado solo con
  respuestas falsas. Todavía ningún perfil de `config/models.toml` lo usa.
- **El juez no se comparó con calificaciones humanas.** Con 32 preguntas reservadas, además,
  unos pocos puntos de diferencia entre políticas son ruido: una pregunta vale 3,1 puntos.
- **El set de referencia y sus etiquetas de dificultad son el criterio de un solo autor.**
  Las preguntas y el manual son ficticios: no hay datos de usuarios reales, pero tampoco una
  mezcla real de tráfico.
- **El clasificador del repo** se entrenó con las etiquetas de dificultad del autor, no con
  dónde falla de verdad el modelo barato. `llm-router train --target cheap_fails` lo puede
  reentrenar con una corrida de desarrollo. No se hizo: desarrollo tuvo un solo fallo del
  barato, muy poco para aprender de eso.
- **El panel** se abrió y revisó solo con corridas simuladas.
- **Los precios cambian.** Están fechados en `src/llm_router/pricing.py` y se pueden
  reemplazar con `LLM_ROUTER_PRICES`.

## Créditos

El juez, los precios, el registro de corridas, el control y el cargador del set están
adaptados de [rag-evaluation-dashboard](https://github.com/piterramon33/rag-evaluation-dashboard)
(MIT). Ver `NOTICE`.

## Licencia

MIT
