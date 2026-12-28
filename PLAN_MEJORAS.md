# Mi Video Studio · Plan de corrección y mejora

Revisión del código fuente local del 14 de diciembre de 2026. El código revisado es posterior a los paquetes 0.13.0. Trabaja por fases y decide cuántas fichas abordar según su alcance, sus dependencias y el tiempo de verificación. Las casillas marcadas registran las tareas completadas.

## Cómo empezar

**Pruebas del 28 de diciembre de 2026.** Las fases A–E y F01–F06 están implementadas y probadas. La regresión completa con `scripts/test.ps1 -Offscreen` ejecutó 368 pruebas: 363 aprobadas y 5 de IA opcional omitidas; después pasaron las 8 pruebas de `tests/test_ai.py` con `MVS_TEST_AI=1`, incluidas esas 5. Siguen pendientes la evaluación visual en movimiento de D04, la validación con voz chilena de D05 y la evaluación independiente de narración, aceleradores y segmentación de F06. F07 requiere una solicitud de distribución y pruebas en Windows limpio.

**Ajustes solicitados antes de continuar D03.** La biblioteca del proyecto permite quitar un medio en uso con confirmación y Deshacer. Los menús de medios y bloques ofrecen el acceso al recorte de personas y al chroma verde. El menú de la fila de una capa permite quitar esa capa. Una superposición añadida al final se coloca antes para que quede visible. El monitor refresca el montaje al salir del lienzo y al mover el cabezal. La línea de tiempo tiene reproducción y pausa de la edición. El atajo Esc actúa también con la ventana de video en pantalla completa. Estos ajustes amplían C02, C03 y C04 y aprovechan el chroma de D03. D04 conserva las mejoras de calidad del recorte.

Solicitudes separadas según `AGENTS.md`. Sustituir el identificador por la ficha elegida.

> Implementa la ficha [ID] siguiendo AGENTS.md. Revisa el diff y deja los casos pendientes y los archivos de prueba en PROJECT_STATE.md.

> Ejecuta las pruebas pendientes indicadas en PROJECT_STATE.md. Añade o ajusta los casos necesarios, corrige los fallos menores relacionados, repite las pruebas afectadas y actualiza el estado y las fichas.

| Orden | Prioridad y resultado | Fichas |
|---|---|---|
| A | P0. Proteger datos, subtítulos, recuperación y biblioteca | [A01–A08](#fase-a) |
| B | P1. Conseguir cortes, sonido, proyectos y exportaciones fiables | [B01–B08](#fase-b) |
| C | P1. Mejorar el espacio de edición, la respuesta y la vista previa | [C01–C07](#fase-c) |
| D | P2. Acelerar el trabajo con memes, fondos, subtítulos y voz | [D01–D07](#fase-d) |
| E | P2. Completar edición, audio, publicidad y salida para redes | [E01–E10](#fase-e) |
| F | P1 en mantenimiento y P2 en opciones nuevas. Componentes, diagnóstico y distribución | [F01–F07](#fase-f) |
| G | Verificación por flujo de uso, compatibilidad y cierre | [Pruebas y entrega](#fase-g) |

F01 ya aísla las pruebas y F02 permite editar sin modelos de IA. F07 solo se ejecuta si se pide preparar una distribución.

### Lectura breve para un modelo con poco contexto

Hay 47 fichas. Leer las reglas, el contrato, la ficha elegida y sus dependencias. Consultar la sección G al preparar las pruebas. Para extraer solo una ficha desde la raíz, cambiar el valor de `$id` en este bloque de PowerShell.

```powershell
$id = 'A01'
$plan = Get-Content -LiteralPath '.\PLAN_MEJORAS.md' -Raw -Encoding UTF8
$ficha = [regex]::Match($plan, '(?ms)^### \[[ xX]\] ' + [regex]::Escape($id) + ' .*?(?=^### |^<a id=|\z)')
if (-not $ficha.Success) { throw 'Ficha desconocida' }
$ficha.Value
```

| Trabajo elegido | Orden de dependencias |
|---|---|
| Subtítulos | A01 → A02 → A03. Para D05 añadir B03 y B05. Para D06 añadir B08 |
| Cierre y recuperación | F01 → A04 → A05. Coordinar con B07 si se modifica la espera por trabajos |
| Cortes y mezcla | B01 → B02 → B08 → B03 → B05. Adelantar B08 antes de añadir cualquier campo persistente |
| Memes y fondos | A06 → A07 → D01 → D02. Para derivados añadir A08 antes de D04, E03 o F04 |
| Fluidez y vista previa | Medir C05 antes de optimizar. B07 → C04. C01 y C03 se pueden probar por separado |
| Exportación | B06 → E09 → E10. Mantener la preparación completa de F02 y no ejecutar F07 por defecto |

Si la sesión termina con trabajo parcial, dejar escrito qué prueba sigue fallando, dónde continuar y qué archivos contienen cambios. No marcar la ficha por haber completado solo su primer paso.

### Reglas de implementación

1. Agrupar cambios pequeños y relacionados en una misma entrega. Si una ficha contiene varios pasos grandes, avanzar por entregas comprobables y anotar lo pendiente. No modificar dos áreas grandes a la vez. No coordinar dos agentes sobre los mismos archivos.
2. Las rutas Python son relativas a `mi_video_studio/`, excepto `tests/`, `scripts/` y `packaging/`, que parten de la raíz. Los nombres de funciones son los puntos de búsqueda. Las líneas pueden cambiar. Los módulos marcados «nuevo» son propuestas, comprobar antes si ya existen.
3. Usar el historial de Git, revisar el estado y preservar cambios ajenos. Evitar copias de respaldo del código por cada cambio. Conservar las recuperaciones de proyectos y deshacer solo cambios propios.
4. Usar el Python de `.venv`, FFmpeg y FFprobe de `.components/ffmpeg/bin`, el proceso de IA existente y modelos locales verificados. Mantener Python, PySide6, Qt Multimedia, FFmpeg y ASS. Ninguna ficha básica necesita instalar dependencias. Pedir autorización antes de nuevas dependencias o cambios de sistema. Nada de procesamiento remoto, descargas silenciosas ni cambios de configuración global.
5. El dominio recibe datos y devuelve resultados o `MediaError`. La UI muestra el resultado y pide confirmación. Mantener los modelos inmutables y usar `dataclasses.replace`. No acceder a widgets desde un hilo de trabajo. Usar `media.capture` o `media.popen` con listas de argumentos, comprobar retorno y resultado, propagar `Cancelled` antes de capturar `MediaError`.
6. Mantener separados medios, proyectos, modelos, biblioteca, caché y exportaciones. Resolver y proteger destinos con `protect_sources`, también ante alias del mismo archivo. Publicar desde un temporal en el mismo volumen con `publish_output` tras validar y comprobar cancelación. Limpiar solo temporales propios sin seguir enlaces. Un fallo o cancelación conserva el destino previo.
7. Generar instalador, portable, ZIP de fuente o manuales solo por solicitud expresa. Reservar `scripts/verify_distribution.ps1` para distribución. La limpieza es independiente y requiere una acción expresa. Nunca probar con el perfil, recuperaciones, biblioteca o proyectos reales del usuario.
8. Por defecto, implementar y revisar el diff en una solicitud. Dejar la creación, modificación y ejecución de pruebas y la comprobación manual para cuando el usuario pida probar. Si pide ambas fases juntas, hacerlas en la misma solicitud. En la fase de pruebas, agrupar los casos dirigidos por bloque y ejecutar la regresión completa al cerrar una fase, antes de entregar una compilación o cuando cambien el guardado, el reloj del montaje o la exportación.

### Mapa de lo que ya funciona

| Flujo | Punto de entrada y datos que deben sobrevivir |
|---|---|
| Proyecto e historial | `ui/main_window.py` → `project_snapshot`, `restore_project`. `ui/project_menu.py` → historial de hasta 32 estados, temporizador de 300 ms y copia a los 1800 ms. `projects.py` → JSON, localización y publicación atómica. `project_copy.py` → copia con verificación SHA-256. |
| Montaje | `ui/inspector.py::snapshot` construye `render.Edit`. El primer video está en los campos de `Edit`, los siguientes en `following_clips`. Hay patrones equivalentes para `overlay/extra_overlays` y `sound/extra_audio`. Usar `edit.clips`, `edit.overlays`, `edit.audio_tracks`, `with_audio_tracks` y `AudioClip.with_clips`. |
| Tiempo | `sequence.montage` genera `ClipSpan` en fotogramas con solapes. `clip_at` elige el entrante durante una transición. `trim.py`, `groups.py` y `block_copy.py` ya resuelven recorte, cierre de hueco, grupos y pegado. Los marcadores se mantienen en el tiempo del proyecto. |
| Audio | Volumen, nombre, silencio y bloqueo pertenecen a la pista. Cada parte tiene origen, inicio, duración y fundidos. La selección de la línea de tiempo es un índice plano. Resolverlo con `audio_items` y volver con `audio_index`. El mezclador y Escuchar fila usan `extract_edit_voice`. |
| Imagen y salida | `composition.primary_tracks`, `render.command`, `render_frame`, `export_mp4` y `overlay_geometry.py`. Preservar Original, Edición actual, aviso de vista desactualizada, Ver tramo, MP4 H.264/AAC, respaldo CPU de Quick Sync y exportación por lotes. |
| Subtítulos e IA | `subtitles.py`, `ui/dialogs.py`, `ui/caption_style.py`, `speech.py`, `ai_runtime.py`, `matte.py`. Ya hay tiempos por palabra, estilos propios, búsqueda, división, unión, legibilidad, escucha y vista sobre fotograma. Cambiar diseño no vuelve a transcribir. |
| Recursos | `library.py` ya guarda por hash y separa ficha y archivo. `ui/library_dialog.py` ya busca por nombre, categoría y etiqueta. `title_templates.py` tiene seis plantillas. `ui/export_profiles.py` tiene perfiles guardables. `assistant_plan.py` valida las operaciones propuestas por el asistente local. |

### Contrato para cambios que afecten a varias pistas o al formato

- Capturar el estado previo, construir un candidato completo, comprobar grupos y bloqueos y validar antes de aplicar. Si no hay diferencia, salir sin marcar cambios. Para una acción explícita, conservar el estado anterior con `record_history()`, aplicar una sola vez, registrar el final y comprobar Deshacer/Rehacer. Bloquear señales durante restauraciones. Un arrastre continuo es una sola acción.
- Usar segundos de origen para el medio y segundos del montaje para la colocación. Considerar intervalos con inicio incluido y fin excluido. Redondear a fotogramas en el límite de edición y a muestras en audio. No propagar el redondeo de las etiquetas de pantalla al modelo.
- Si se añade un campo persistente, asignarle valor por defecto equivalente al comportamiento actual. Añadirlo al final de las clases con parámetros posicionales y preferir argumentos con nombre. Revisar cada reconstrucción del primer clip, las demás pistas, el inspector, la copia, el asistente, el recorte y los cambios de orden. Buscar con `rg -n 'Edit\(|VideoClip\(|AudioClip\(|AudioPart\(|Overlay\(' mi_video_studio tests`.
- Leer `projects.VERSION` justo antes de cambiar el esquema. Elegir la siguiente versión libre solo si los datos nuevos la requieren. Guardar siempre la versión mínima suficiente, omitir valores por defecto, documentar el campo en `docs/project-format.md` y rechazar versiones futuras con mensaje claro. Un perfil local o cambio visual no justifica subir la versión. No reservar el mismo número para dos tareas distintas.
- Las fichas marcadas **Reproducido** se observaron en esta revisión. **Código** indica un comportamiento o riesgo localizado por lectura. **Propuesta** indica una capacidad nueva o decisión de diseño. Mantener esta distinción en los informes.

<a id="fase-a"></a>
## A. Evitar pérdidas y cambios inesperados

### [x] A01 · Cancelar la importación de subtítulos sin alterar el proyecto

**Implementada y verificada el 14 de diciembre de 2026.** La prueba de regresión falló antes del cambio y pasó después junto con las 28 pruebas dirigidas del conjunto de subtítulos, proyectos y exportación. Se verificaron Cancelar, cierre con X, aplicación con y sin cambios en las filas, Deshacer, Rehacer, reapertura y protección de los originales.

**Reproducido.** Importar un SRT en un diálogo y pulsar Cancelar dejó una ruta en el conjunto original, que estaba vacío. `MainWindow.edit_captions` entrega `self.sources` por referencia y `CaptionDialog._import` lo modifica. Esa ruta puede aparecer en el .mvs sin que el proyecto figure modificado.

1. En `ui/dialogs.py::CaptionDialog.__init__` crear `self.sources = set(sources or ())`. Conservar en esa copia todas las rutas previas para que `_save` proteja también los originales importados durante el diálogo. Añadir una ruta solo tras una lectura correcta.
2. En `ui/main_window.py::edit_captions`, después de aceptar, comparar también `dialog.sources` con `self.sources`. Registrar el estado previo antes de asignar una copia del conjunto. Si solo cambiaron rutas, actualizar el proyecto con `project_menu.changed()` sin invalidar la vista. Si cambió el montaje, usar `edit_changed()` una vez. No quitar rutas antiguas porque se borre una fila.
3. En `tests/test_ui.py` o un archivo nuevo de Qt, usar un SRT temporal, simular el selector y probar Cancelar, cerrar con X, aceptar, guardar, reabrir, deshacer y rehacer. Comparar `project_snapshot()`, `dirty` e historial antes y después. Cancelar deja los tres idénticos. Aceptar incorpora la ruta una sola vez. Guardar el borrador encima del SRT importado debe seguir bloqueado.

**Prueba mínima para empezar.** Tomar como guía `test_caption_search_and_replace_keeps_timed_words_for_spelling_changes`. Crear la ventana con un proyecto válido y estabilizar el historial antes de capturar el estado. En una sustitución temporal de `CaptionDialog.exec`, llamar a `_import()` con `QFileDialog.getOpenFileName` apuntando al SRT temporal y devolver rechazo. Invocar `window.edit_captions()` y verificar que la ruta resuelta del SRT no pertenece a `window.sources`. Antes de corregir, esta última aserción debe fallar. En otro caso aceptar tras retirar del borrador la fila recién importada para comprobar la rama donde solo cambian las rutas. No modificar `projects.py`, el render ni el formato para resolver A01.

### [x] A02 · Conservar los tiempos al corregir directamente una frase

**Implementada y verificada el 14 de diciembre de 2026.** La edición directa y Buscar y reemplazar comparten la validación de correspondencia. Se comprobó que los tiempos se conservan al corregir y se desplazan juntos cuando se mueve la frase. Aplicar y guardar piden confirmación si alguna fila pierde sus tiempos por palabra. Pasaron 31 pruebas dirigidas con Qt y FFmpeg, y otras 13 comprobaciones dirigidas tras ajustar el caso de inicio en cero.

**Reproducido.** Con la frase «Hola sol» y palabras [0, 0,3] y [0,4, 0,9], cambiar a «Hola Sol» en la celda devolvió cero palabras. `CaptionDialog._row_cue` reconstruye un `Cue` sin `words` ante cualquier cambio. Buscar y reemplazar tiene otra lógica.

1. Crear en `subtitles.py` una función pura que reciba el original, texto e intervalo propuestos y devuelva el candidato y el motivo de una posible pérdida. Sin cambios, devolver el original con su precisión. Si la correspondencia original entre palabras y tokens es inequívoca y se conserva el orden, corregir el texto de cada `Word` por índice sin cambiar sus tiempos. Mantener saltos de línea del texto y `group_id`. La misma cantidad de palabras no basta para una reordenación.
2. Si toda la frase se traslada la misma distancia, desplazar las palabras igual. Si solo cambian los extremos y las palabras siguen dentro, conservarlas. Si no caben, cambia la segmentación o hay ambigüedad, ofrecer volver a editar o retirar tiempos en esas filas. Nunca inventar sincronía ni pedir confirmación en cada pulsación.
3. Reutilizar el resultado en `_row_cue`, `_replace_matches`, `_edit_words`, `_values`, `accept` y `_save`. Conservar las confirmaciones existentes al dividir o unir. Revisar el borrador sin efectos secundarios. Mostrar un único aviso con filas antes de confirmar una pérdida.
4. Probar mayúsculas, tilde, signos, palabras repetidas, espacios, sustitución de una por dos, reordenación, intervalo desplazado, cancelación y Deshacer. En `tests/test_subtitles.py` y Qt verificar palabras exactas y exportación Resaltado. Simular que cualquier llamada a Whisper falla si se invoca.

### [x] A03 · Publicar SRT, VTT y ASS de forma atómica

**Implementada y verificada el 14 de diciembre de 2026.** Las exportaciones se escriben y verifican en el mismo volumen antes de publicar. El editor confirma reemplazos sobre el nombre con extensión y protege los originales y sus alias. Pasaron 35 pruebas dirigidas con Qt y FFmpeg, incluidas simulaciones de escritura interrumpida, archivo temporal truncado y fallo de publicación.

**Código.** `subtitles.save_cues` y `write_ass` escriben sobre la ruta final. Un error de escritura podría truncar una exportación anterior.

1. Separar la escritura interna de ASS que usa FFmpeg de la publicación del archivo elegido por la persona. Añadir una función de exportación que reciba `sources` y `overwrite=False`, compruebe extensión y origen y use un temporal hermano con el mismo sufijo. Escribir, cerrar, verificar contenido y publicar. Reutilizar `media.publish_output`. No cambiar el nombre interno `edit.ass`.
2. En `CaptionDialog._save`, resolver el sufijo desde el filtro si falta. Confirmar reemplazo sobre el nombre final una sola vez. Impedir reemplazar cualquier fuente, incluso con mayúsculas distintas o un enlace al mismo archivo. Advertir si la lista está vacía o si todos los eventos ASS quedan de duración cero al redondear.
3. Simular error de escritura y de publicación. Los bytes previos se conservan, no quedan temporales y el archivo importado queda intacto. Verificar UTF-8, ñ, comas, saltos de línea, caracteres reservados y marcas temporales. SRT/VTT guardan frases, ASS conserva el diseño generado.

### [x] A04 · Cerrar con una decisión explícita y recuperar si falla el guardado

**Implementada y verificada el 15 de diciembre de 2026.** El cierre permite guardar, descartar, cancelar o conservar una copia de recuperación. Se probaron fallos de guardado, cancelación de un trabajo, reanudación de miniaturas y protección de las copias de otras sesiones.

**Reproducido.** Con `dirty=True`, `MainWindow.closeEvent` cerró sin preguntas y dejó una copia automática. Nuevo y Abrir sí consultan mediante `ProjectMenu._can_switch`. **Riesgo de código.** Si `write_checkpoint` falla, el mensaje queda en la barra de una ventana que se cierra.

1. Extraer en `ui/project_menu.py` la decisión Guardar / Descartar / Cancelar. Distinguir claramente guardar un .mvs de dejar una copia de recuperación. Propuesta para conservar el flujo actual de cierre rápido, ofrecer además «Cerrar conservando copia». Esta última opción debe exigir que la copia se haya escrito correctamente.
2. En `ui/main_window.py::closeEvent`, preguntar antes de detener servicios de forma permanente. Cancelar, cancelar el selector o fallar el guardado mantiene monitor, miniaturas, ondas y trabajos utilizables. Si hay un trabajo activo, confirmar su cancelación, esperar `finished/idle` sin bloquear Qt y reanudar el cierre una sola vez. Impedir preguntas repetidas por reentrada. No intentar `save()` mientras `jobs.cancel` siga activo.
3. Hacer que `write_checkpoint` informe éxito o error. Ante fallo, mantener la ventana abierta y ofrecer Guardar como. Tras guardar o descartar, retirar solo la recuperación que corresponda a esa sesión y a la decisión explícita. No borrar otras sesiones. Revisar `_show`, `_clear_checkpoint` y la carga de una copia propia antes de cambiar el proyecto actual.
4. Probar con Qt y diálogos controlados. Casos mínimos, proyecto limpio, modificación, guardado correcto, X, Esc, descarte, disco lleno simulado, recuperación previa, cierre durante miniaturas y exportación. Tras cancelar, volver a generar una miniatura. Adaptar los cierres de pruebas antiguas para responder explícitamente sin dejar cuadros modales pendientes.

### [x] A05 · Recuperación e historial que no bloqueen la edición

**Implementada el 15 de diciembre de 2026.** La copia se prepara en segundo plano tras 1,8 s de inactividad o al alcanzar el plazo de 30 s. Se mantiene una escritura activa y la última solicitud pendiente. El guardado manual y los cambios de documento invalidan copias atrasadas. El editor detecta cuándo vuelve al contenido guardado, sin depender de las 32 entradas del historial. El inicio ofrece revisar copias y el menú muestra nombre y fecha.

**Código.** `ProjectMenu.changed` reinicia el temporizador en cada cambio. `write_checkpoint` serializa y ejecuta `fsync` en el hilo Qt. Deshacer establece `dirty=True` incluso al volver al estado guardado. El menú muestra ocho copias por fecha sin identificar el proyecto.

- Primero probar una ráfaga de 10 s de cambios con reloj controlado. Mantener la espera corta al quedar inactivo y añadir un intervalo máximo desde la primera modificación, por ejemplo 30 s. Guardar una instantánea inmutable fuera del hilo Qt. Una escritura activa y solo el último estado pendiente por documento. Asignar identidad de sesión y revisión a cada resultado. Un guardado manual, Nuevo o cambio de documento invalida resultados viejos y evita que reaparezca una copia descartada.
- Después asociar el estado limpio a la instantánea guardada, independiente del límite de 32 entradas. No usar solo el índice de historial. Mostrar nombre y fecha en Recuperar y ofrecer revisar copias pendientes al inicio sin abrirlas automáticamente. Mantener las copias antiguas legibles.
- Probar escritura ralentizada, dos documentos consecutivos, deshacer hasta lo guardado, rehacer, cerrar en plena copia y más de 32 acciones. La copia final debe corresponder al último cambio confirmado. Depende de A04.

### [x] A06 · Evitar que una ficha dañada bloquee todos los memes

**Implementada y verificada el 15 de diciembre de 2026.** La biblioteca revisa las fichas en segundo plano y muestra las incidencias en una lista desplegable. Los memes válidos siguen disponibles y las miniaturas son opcionales. Si el medio de una ficha no está disponible, su acción Añadir queda desactivada. Pasaron seis pruebas dirigidas con Qt y FFmpeg.

**Reproducido.** Añadir un JSON incompleto junto a dos registros válidos hizo fallar `library.list_entries`. `MainWindow.open_library` sale antes de abrir la ventana.

1. En `library.py` introducir un resultado con entradas válidas e incidencias por archivo. Aislar lectura, validación de `LibraryEntry`, coincidencia entre nombre e identificador, existencia del recurso y miniatura. Conservar una interfaz compatible para los consumidores de `list_entries()` o migrarlos con sus pruebas.
2. Leer en segundo plano y entregar a `ui/library_dialog.py` los registros válidos con un aviso desplegable. Una miniatura ausente permite usar el medio. Un recurso ausente desactiva Añadir solo para esa ficha. No eliminar, reescribir ni mover fichas dañadas automáticamente. No seguir rutas fuera de la biblioteca.
3. Crear `tests/test_library.py` con raíz temporal. Dos fichas válidas, un JSON roto, un identificador distinto, un archivo ausente y una miniatura ausente. Buscar, editar y utilizar las válidas. Verificar que los bytes de los archivos problemáticos permanecen iguales.

### [x] A07 · Comprobar la integridad de recursos repetidos

**Implementada y verificada el 15 de diciembre de 2026.** Se comprueba el SHA-256 por bloques antes de reutilizar una copia o añadirla al proyecto. Si hay daños, se conservan las fichas y los archivos existentes. La regresión falló antes del cambio y pasaron nueve pruebas dirigidas después. El intercambio de bibliotecas queda en D02.

**Reproducido.** Al cambiar los bytes de una copia de biblioteca manteniendo el tamaño, volver a guardar el original creó otra ficha que apuntaba al archivo dañado. `library.save_asset` solo compara tamaños en `FileExistsError`.

- En ese bloque, verificar SHA-256 por bloques con cancelación y comparar con el digest ya obtenido del original. Si difiere, lanzar `MediaError` antes de publicar ficha, conservar archivo y fichas anteriores e indicar cómo recuperar desde el original. Si coincide, reutilizar el recurso y permitir otra ficha. Comprobar también al importar bibliotecas. No recalcular toda la biblioteca en cada búsqueda.
- Usar raíz temporal y dos archivos del mismo tamaño con contenido distinto. Probar duplicado correcto, alteración de un byte, cancelación y dos guardados del mismo recurso. Verificar número de fichas, hash y apertura del proyecto anterior. Quitar ficha sigue conservando el recurso.

### [x] A08 · Separar recortes persistentes de caché eliminable

**Implementada y verificada el 15 de diciembre de 2026.** Los recortes aceptados se guardan en `.derived` y se reutilizan por contenido. La vista previa del asistente usa la caché y la copia persistente se crea al confirmar. Los proyectos antiguos ofrecen Guardar copia con medios. Las pruebas reabrieron y exportaron proyectos con la caché apartada.

**Código.** `ai_runtime.remove_background` devuelve un WebM de `.cache/backgrounds`. Tanto `MainWindow._apply_matte` como `assistant_plan.evaluate` pueden incorporarlo al proyecto con esa ruta. Un .mvs puede depender de esa caché. No habilitar limpieza de fondos hasta resolverlo.

1. Extraer la copia verificada por contenido de A07 a un servicio reutilizable. Al aceptar un recorte, promoverlo a un almacén persistente de derivados gestionados, separado de la caché y de las fichas visibles, antes de añadirlo al proyecto. Reutilizar por hash. No mover el archivo en uso. Hacer la copia en el trabajo y devolver un `Media` inspeccionado de la ruta definitiva. Aplicar en las dos rutas, manual y asistente.
2. Corregir también el acierto de caché. Comparar dimensiones, duración, alfa y audio como se hace al generar el resultado. Comprobar que el origen no cambió durante el cálculo. Si el resultado es inválido, regenerar en temporal y validar antes de publicar. Variar la clave al cambiar el algoritmo.
3. Para .mvs antiguos que apunten a caché, ofrecer consolidar en una copia y relocalizar si falta. No migrar ni borrar en silencio. Conservar la posibilidad de Guardar copia con medios. No inferir que un recurso está libre porque el proyecto actual no lo usa.
4. Prueba integral con la muestra local de persona, proyecto guardado, caché de prueba renombrada, reapertura y MP4 con alfa compuesto y sonido. Repetir por el asistente con datos de plan controlados y comprobar que mover o redimensionar nunca vuelve a segmentar.

<a id="fase-b"></a>
## B. Fiabilidad de la edición y la exportación

### [x] B01 · Validar tiempos antes de aplicar y al abrir proyectos

**Implementada el 15 de diciembre de 2026.** El editor verifica la estructura del proyecto antes de buscar sus archivos y comparte las reglas del montaje con la apertura, el inspector, el guardado normal y la exportación. Una edición rechazada conserva el estado anterior. Si el medio existente no cubre el tramo, se ofrece relocalizarlo. El guardado de recuperación puede conservar un borrador de emergencia.

**Reproducido.** Un .mvs con un video de 1 s, inicio 0,9 y fin 0,5 se abrió con duración de montaje cero. Después `Edit.validate()` rechazó la exportación. `projects._validate_settings` comprueba rangos individuales. `Inspector._update_clip` limita cada campo por separado.

1. En `projects.py` comprobar estructura y tipos antes de resolver rutas o inspeccionar medios. Exigir listas de cadenas para `media` y `sources`, diccionario o nulo para `edit`, números finitos sin booleanos y colecciones del tipo correcto. Preservar la validación de índices. Identificar el campo y bloque al informar un error. No confundir archivos faltantes con datos inválidos.
2. Reutilizar en `render.Edit.validate` y al cargar las mismas reglas de intervalo, disponibilidad de fuente, escala 5–100, FPS, solapes de audio y dimensiones. Conservar restricciones propias de almacenamiento, por ejemplo 360 es resolución interna de vista previa. Los bloques que empiezan después del final del montaje pueden ser válidos y se avisan al exportar. No eliminarlos. No limitar una foto por su duración física cero.
3. En `ui/inspector.py` validar al confirmar el campo, permitir escribir valores intermedios, usar `QSignalBlocker` al restaurar un dato y emitir cambio solo tras aceptar una edición real. Cubrir origen de audio igual al fin, duración cero, inicio ≥ fin, solape, cambio de FPS que deja un clip demasiado breve y medios sustituidos más cortos. No invalidar la vista ni el historial por un cambio rechazado.
4. Guardado normal, apertura, restauración y lote deben estar de acuerdo. Si un archivo antiguo es recuperable, mostrar el bloque y ofrecer relocalizar o corregir en una copia. No sobrescribirlo ni bloquear el guardado de emergencia del estado recuperable. Probar con `test_projects.py`, `test_export_review.py`, `test_batch.py` y Qt. Una apertura fallida deja intacto el proyecto abierto.

### [x] B02 · Dividir exactamente en fotogramas

**Implementada el 15 de diciembre de 2026.** La división elige un límite de fotograma, mantiene el reparto de cuadros y valida los solapes de transición antes de aplicar. Se comprobó un MP4 de 30 fotogramas con color y audio, guardado y reapertura.

**Reproducido.** En un clip de 1 s a 30 FPS, `split_clips((clip,), 0, 1/30, 30)` falla porque redondea primero a 0,033 s, menos que 1/30. El mismo caso pasó a 24, 25, 50 y 60 FPS. El error también puede presentarse en el último corte permitido o con origen fraccionario.

1. En `tests/test_sequence.py` añadir una matriz de FPS, corte a un cuadro del inicio y del final, origen no entero, foto y segundo clip. Mantener el rechazo de un corte de 0,005 s a 30 FPS. Cubrir `split_clips` y el botón Ctrl+B.
2. En `sequence.py` convertir el desplazamiento local en índice entero de fotograma y usar `montage` para los límites. Calcular el nuevo instante de origen sin redondear a milisegundos. Atender la diferencia entre el redondeo acumulado de `montage` y la duración exacta de origen. Si el límite ideal deja menos de un cuadro físico, ajustar dentro de [inicio + 1/fps, fin − 1/fps] solo si se mantiene el fotograma previsto. Si no es posible, rechazar con motivo.
3. Conservar `look`, volumen y grupo. La transición de salida pertenece a la mitad derecha. Comparar los solapes anterior y posterior antes de aceptar. Si dividir reduce un cruce y cambia la duración, impedir el cambio silencioso y explicar dónde dividir o cómo acortar la transición. Revisar `trim._video_part`, `MainWindow._split_clip_at` y el inspector. Una etiqueta de tres decimales es solo presentación.
4. Sin cambio de transiciones, comprobar número exacto de fotogramas, ausencia de hueco en audio, misma duración total, fotogramas a ambos lados del corte, guardar/reabrir y Deshacer. Comparar con el clip sin dividir usando colores que cambien en el tiempo.

### [x] B03 · Mantener el nivel al dividir dentro de un fundido

**Completada el 15 de diciembre de 2026.** Cada parte hereda la duración efectiva y la fase de sus fundidos. La vista previa y la exportación usan esa posición en FFmpeg. El proyecto guarda versión 13 cuando necesita fases. Se verificaron WAV con tolerancia RMS del 2 % y MP4 AAC con tolerancia del 8 %, recortes sucesivos, audio aislado, copia de bloques, reapertura y Deshacer y Rehacer con Qt sin pantalla.

**Reproducido.** WAV de 440 Hz a 48 kHz, 3 s, fundido de entrada de 2 s, corte en 1 s. Con `extract_edit_voice(..., "mix", ..., stereo=True)`, la amplitud RMS del canal izquierdo en ventanas de 50 ms justo antes y después del corte pasó de **998 y 1049** a **1997 y 59**. El corte por sí solo cambia el sonido. `trim._slice_audio` acorta el fundido y `render._additional_audio` vuelve a iniciarlo en cero.

1. Reproducir en `tests/test_audio_tracks.py` con pista principal sin audio. Comparar muestras o RMS de las mismas ventanas, con y sin división. Probar entrada, salida, ambas, cortes sucesivos y una parte que ya tenía `source_start`. Añadir una prueba del tramo que comienza en mitad del fundido.
2. Diseñar una envolvente lineal que conserve su fase. Una opción concreta es guardar en cada parte el tiempo recortado de cada extremo dentro de la envolvente original y la duración efectiva de cada rampa. Antes de dividir, resolver las duraciones efectivas con los mismos límites del render actual. Para una parte hija, sumar al desplazamiento izquierdo lo retirado al comienzo y al derecho lo retirado al final. Al volver a dividir, acumular, sin reiniciar.
3. Para un instante local t de una parte de duración D, la ganancia de entrada es limitar (izquierda + t) / entrada al rango 0–1. La de salida es limitar (derecha + D − t) / salida a 0–1. Duración de fundido cero aporta 1. Multiplicar ambas y el volumen. Implementar con los filtros y relojes compartidos, usando tiempo de la parte y sumando el desplazamiento de la escucha parcial una sola vez. El audio aislado para transcripción mantiene su contrato sin efectos.
4. Si se añaden campos, cubrir `AudioClip`, `AudioPart`, `clips`, `with_clips`, `projects.py`, `block_copy.py`, `trim.py`, inspector y asistente. Editar explícitamente un nuevo fundido reinicia solo esa rampa. Probar también quitar tramo y recortar después de dividir. Los proyectos anteriores usan desplazamientos cero.
5. Objetivo en el WAV de prueba, diferencia RMS inferior al 2 % en ventanas con señal respecto al original y sin salto en el corte. Comparar además el MP4 decodificado con tolerancia por AAC. Bloqueo, guardado, reapertura, Deshacer y Rehacer deben conservar el resultado.

### [x] B04 · Mantener grupos y transiciones al reemplazar clips

**Completada el 15 de diciembre de 2026.** `sequence.replace_video_clip` conserva grupo, volumen, ajustes de imagen y transición. La foto mantiene la duración del bloque. El video comienza en el segundo cero. La interfaz permite conservar la duración si cabe o usar el video completo, con aviso sobre el efecto en el montaje y las transiciones. Se puede reemplazar con el botón, el menú de la biblioteca o Alt al arrastrar sobre el clip. Se verificaron los tres cambios de tipo de medio, cancelación, Deshacer, Rehacer, duplicación independiente, reapertura y exportación.

### [x] B05 · Escuchar tramos sin abrir el montaje entero

**Completada el 15 de diciembre de 2026.** La escucha y la vista previa MP4 comparten la selección por intervalo. La escucha abre las fuentes de audio que intersectan el tramo, conserva los cruces y recorta el WAV a los límites solicitados en muestras. Si hay varias fuentes en la mezcla, lee hasta 100 ms de contexto a cada lado para que actúe el limitador, con el redondeo de la pista principal a fotogramas. Una ventana sin señal devuelve un WAV silencioso y una pista inexistente sigue dando error.

La prueba de 501 clips lógicos redujo de 503 a 2 las entradas de FFmpeg para los últimos dos segundos. En una medición de tres ejecuciones con 100 clips sintéticos, la mediana bajó de 1,362 s a 0,129 s. Las comparaciones PCM verificaron transiciones, orígenes desplazados, fundidos heredados, huecos, final, formato de salida y mezcla con limitador.

### [x] B06 · Revisión previa coherente en MP4 y lotes

**Completada el 15 de diciembre de 2026.** `export_requirements` reúne los intervalos, las pistas requeridas y los avisos que comparten el resumen MP4 y el lote. El resumen comprueba los metadatos actuales contra la edición abierta y permite ir al bloque afectado. El lote abre todos los proyectos antes de publicar, reutiliza la inspección de las rutas compartidas cuando el archivo sigue igual y conserva los avisos por fila. Una opción decodifica hasta 0,3 segundos de los inicios utilizados en cada medio.

Las pruebas cubrieron medios de un byte, fuentes acortadas, capas invisibles con audio, pistas silenciadas, nombres reservados, cancelación y restauración. El resumen mantuvo el destino al volver a revisar. El lote publicó las filas válidas y conservó los MP4 ya terminados al cancelar o reintentar.

### [x] B07 · Evitar trabajos obsoletos y bloqueos al cancelar

**Completada el 15 de diciembre de 2026.** `Jobs` rechaza la reentrada y entrega el progreso y el resultado en Qt. El editor comprueba la revisión del documento antes de aplicar un resultado. Las vistas previas cancelan pedidos sustituidos y procesan el último pendiente. Miniaturas, ondas y monitor conservan sus trabajadores independientes.

FFprobe y las comprobaciones cortas tienen límites configurables. El recorte cancela el decodificador y el codificador aunque una lectura esté bloqueada. Si el trabajador de IA se demora al cancelar, Windows termina su grupo de procesos antes de retirar los temporales. El cierre del motor local se ejecuta en segundo plano y la ventana espera su señal de finalización. Se probaron una tarea retenida, el cambio de documento, la última petición de foto y la cancelación del recorte con medios reales.

### [x] B08 · Mantener legibles las versiones de proyecto

**Completada el 15 de diciembre de 2026.** `docs/project-format.md` y `projects.py` cubren las versiones 1 a 13. La matriz abre manifiestos escritos a mano, verifica los campos, guarda en la versión mínima y reabre cada archivo generado. Con foto, marcadores, grupo, estilo y audio múltiple, quitar la foto en versión 12 baja a 11. Una copia con dos MP4 homónimos y un SRT volvió a abrir tras moverla de carpeta. Los medios conservaron sus bytes.

| Versión mínima actual | Datos que la requieren |
|---|---|
| 1–3 | Base, después secuencia y títulos, después capas adicionales u opacidad |
| 4–6 | Ajustes de imagen y transición, altura de subtítulos, recorte de origen de capa |
| 7–8 | Varias pistas de audio o sus propiedades y diseños de título, después varias partes por pista |
| 9 | `markers` en la raíz, con `time_ms` y `label` únicos por instante, ordenados |
| 10 | `group_id` en bloques, omitido al valer cero. La pista principal solo admite grupos contiguos propios |
| 11 | `edit.style` como objeto `CaptionStyle` autocontenido, además de los nombres antiguos |
| 12 | Imagen fija en cualquier posición de video principal. El intervalo define duración y se vuelve a inspeccionar el medio |
| 13 | `fade_in_phase` o `fade_out_phase` en una parte de audio para mantener la posición de una rampa al cortar |

La lógica de selección de versión se mantuvo en `save_project`. Las pruebas comprueban su comportamiento desde el archivo guardado.

<a id="fase-c"></a>
## C. Hacer más cómoda y rápida la edición diaria

### [x] C01 · Ver el monitor y las pistas sin desplazar toda la ventana

**Completada el 16 de diciembre de 2026.** El divisor vertical reparte el espacio entre la zona de edición y las pistas. Biblioteca, inspector y pistas se desplazan por separado. El desplazamiento exterior sigue disponible en ventanas muy bajas. El monitor mantiene el tiempo junto a los botones Original y Edición. Si falta ancho, los controles secundarios pasan a Más. Dividir, Recortar, Quitar y Exportar MP4 siguen visibles. Los tamaños de los divisores se guardan en preferencias y se pueden recuperar con **Más → Restablecer paneles**.

Las pruebas con ocho capas y un nombre de archivo largo comprobaron el monitor, el transporte y la selección de la primera pista a 960 × 540, 1093 × 614 y 1200 × 735 píxeles lógicos, al 100 %, 125 % y 150 %. A 875 × 360 se verificaron el desplazamiento del inspector y el acceso a las acciones. Queda pendiente la comprobación en una pantalla física.

### [x] C02 · Biblioteca de medios que permita encontrar y retirar material

**Completada el 16 de diciembre de 2026.** La lista permite buscar por nombre o ruta y filtrar videos, imágenes y audio. Muestra tipo, duración del medio, resolución y número de usos. Al pasar sobre el medio indica la ruta completa y los bloques donde se emplea. Las miniaturas de videos e imágenes visibles se generan en segundo plano con el servicio de miniaturas existente. Las filas ocultas por los filtros siguen formando parte del proyecto.

**Quitar del proyecto** solo se habilita para medios sin referencias y se puede deshacer. El archivo original permanece en disco. El progreso se calcula sobre las rutas nuevas que se inspeccionan. Se verificaron videos del mismo nombre, rutas duplicadas, una foto, audio, un medio ilegible, el arrastre con filtro activo, guardado, reapertura y Deshacer.

### [x] C03 · Navegación precisa y atajos seguros

**Completada el 16 de diciembre de 2026.** Con foco en la línea de tiempo, las flechas avanzan por fotogramas, Inicio y Fin van al primer y último cuadro reproducible y Ctrl+flecha salta al corte anterior o siguiente. El menú **Ir a…** ofrece los mismos comandos. Los cortes corresponden al inicio de cada clip en la rejilla del montaje, incluido el inicio del clip entrante cuando hay una transición. El cabezal se mantiene visible al navegar con zoom temporal y la navegación conserva la selección agrupada y el historial.

Los campos de texto reciben sus propias teclas. En el lienzo las flechas mueven el elemento seleccionado. **Más → Atajos de teclado…** muestra las combinaciones. Se añadieron nombres accesibles, indicación de foco y orden de tabulación. Se verificaron 30 pasos a 30 FPS, un video con transición a foto, otro video, el desplazamiento con zoom, el audio bloqueado, la escritura en el buscador y Esc al salir de pantalla completa. La prueba también comprueba por sus marcas de tiempo los dos últimos fotogramas mostrados en la vista previa MP4, incluido un salto solicitado mientras se abría.

### [x] C04 · Vista rápida alrededor del cabezal

**Completada el 16 de diciembre de 2026.** **Vista rápida** prepara hasta cinco segundos desde el cabezal y usa los tiempos del montaje en el monitor. **Edición** puede reproducir el montaje completo y **Exportar MP4** usa sus propios parámetros y archivo de destino. El tramo se detiene en su límite. Un salto fuera del tramo solicita otro y cancela la preparación anterior.

La caché de sesión conserva hasta tres tramos recientes y revisa la edición, el rango, la resolución, la versión y la firma de los medios empleados. Cambiar el montaje invalida los tramos. Cerrar cancela el trabajo, libera la fuente del reproductor y elimina los temporales de vista rápida. En un montaje de 59,7 segundos, la mediana hasta el primer fotograma pasó de 9,91 s con la vista completa a 2,94 s con la vista rápida. La comparación con un MP4 verificó una transición, un título y audio de entrada tardía.

### [x] C05 · Rendimiento medible en proyectos grandes

**Completada el 16 de diciembre de 2026.** La edición reutiliza la rejilla, las filas y la información de voz que ya calculó para la instantánea actual. La forma de onda se comprueba una vez por ruta. Las miniaturas visibles revisan la firma del archivo en segundo plano al volver a solicitarlas y admiten un reintento tras un error de lectura. Se mantienen los límites de 128 miniaturas y 64 ondas.

Con 600 clips de video, 600 subtítulos y 600 segmentos de audio en un montaje sintético, cambiar el volumen pasó de 97,92 a 15,71 ms de mediana y mover una capa de 81,39 a 6,25 ms. `PROJECT_STATE.md` registra también apertura, cabezal, zoom, guardado, escucha y exportación de control, con percentiles y memoria.

La exportación comprueba el número de entradas y la longitud de la orden antes de iniciar FFmpeg. El montaje grande supera las 32.767 unidades UTF-16 que admite Windows y muestra el motivo. Para evaluar una exportación por secciones, queda pendiente comparar cruces, sincronía y texto global, y medir el espacio temporal. Falta repetir las mediciones con grabaciones largas de uso real.

### [x] C06 · Separar responsabilidades sin reescribir la ventana

**Completada el 16 de diciembre de 2026.** `sequence.py` prepara las opciones de reemplazo y calcula sus efectos en la duración y las transiciones. La ventana presenta las opciones y aplica la elección. `Edit.with_clips` y `Edit.with_overlays` reúnen el armado de las pistas usado por recortes, agrupación, pegado y asistente.

`ui/export_coordinator.py` prepara el destino, valida y programa la vista completa y la exportación MP4 a través de `MainWindow.render`. `edit_settings.py` reúne proporciones, FPS, tamaños y codificadores. Los 360 píxeles siguen siendo el tamaño que el editor elige para la vista previa. Se comprobó la promoción del segundo clip y de una capa, el reemplazo desde sus tres entradas y la compatibilidad de los manifiestos 1 a 13.

### [x] C07 · Gestión de proyectos y medios movidos

**Completada el 16 de diciembre de 2026.** **Recientes** muestra el nombre, la carpeta abreviada y el resultado de la comprobación en segundo plano. **Quitar de recientes** retira el vínculo. **Duplicar proyecto…** guarda el montaje actual en otro `.mvs` que apunta a los mismos medios. **Guardar copia con medios…** crea la copia transportable.

Se puede renombrar el manifiesto guardado en su carpeta o enviarlo a la papelera con confirmación. Las colisiones o una papelera no disponible impiden la operación. Cuando faltan medios, **Buscar en una carpeta…** examina las subcarpetas y comprueba con FFprobe qué archivos con el mismo nombre cubren los intervalos usados. El editor pide elegir entre coincidencias compatibles y confirmar el conjunto. Las fuentes auxiliares son opcionales y cancelar conserva el montaje abierto.

<a id="fase-d"></a>
## D. Memes, fondos y subtítulos

### [x] D01 · Ampliar la biblioteca de memes

**Propuesta prioritaria del estado previo. Depende de A06 y A07.** Implementar en entregas independientes.

1. **Completada el 16 de diciembre de 2026.** `ui/library_dialog.py` filtra por categoría y favoritos, ordena por nombre o uso reciente y busca por nombre, categoría o etiquetas con o sin tildes. Favoritos y orden de uso se guardan localmente por identificador de ficha. El uso se registra cuando se añade al montaje como video principal o capa. Al abrir o filtrar la biblioteca, las fichas se leen sin reescribirlas.
2. **Completada el 17 de diciembre de 2026.** La biblioteca permite ajustar inicio y fin de origen, duración, opacidad, volumen y fondo verde antes de insertar. **Reproducir muestra** compone hasta tres segundos en un fondo de muestra con el render habitual de capas. FFprobe inspecciona la ficha seleccionada en segundo plano. Cambiar de ficha cancela la inspección o muestra anterior y descarta su resultado. Cuando el archivo tiene canal alfa, el panel lo indica y conserva esa transparencia. La capa usa el cabezal como posición de montaje y guarda por separado su punto de entrada en el medio.
3. **Completada el 17 de diciembre de 2026.** **Guardar capa como meme…** está en el menú contextual de la línea de tiempo, incluso para una capa agrupada. La ficha guarda el inicio de origen, la duración, la escala, la posición en el lienzo, la opacidad, el volumen y el fondo verde. La inserción usa el cabezal y crea una capa independiente mediante `_place_media`. Los ajustes son opcionales y las fichas anteriores conservan su comportamiento.
4. **Verificada el 17 de diciembre de 2026.** Se probaron MP4 verde con audio, PNG transparente y WebM VP9 con alfa. Se guardó una capa agrupada, se buscó y editó su ficha, se reabrió la biblioteca, se insertó el meme dos veces en puntos distintos, se deshizo la última inserción y se retiró la ficha. El primer montaje reabrió y produjo los mismos píxeles y audio en las comprobaciones.

### [x] D02 · Exportar e importar una biblioteca local

**Completada el 17 de diciembre de 2026.** **Exportar biblioteca…** crea una carpeta nueva con `biblioteca.json` versión 1 y `assets/`. La selección determina qué fichas se incluyen. Cada SHA-256 se copia una vez y las fichas incluyen los ajustes de D01. El paquete solo contiene fichas y medios de la biblioteca. Las miniaturas se generan localmente al importar.

**Importar biblioteca…** valida el formato, las rutas contenidas y sus redirecciones, el tamaño, el SHA-256 y el tipo de medio antes de mostrar el resumen. Omite las fichas idénticas, asigna un identificador nuevo si hay una colisión y reutiliza los recursos locales verificados por hash. La publicación de fichas se hace tras la preparación y revierte las fichas nuevas si falla. Se verificaron el traslado sin originales, una colisión, la biblioteca vacía, la cancelación, un fallo de publicación, los archivos corruptos y la falta de espacio.

### [x] D03 · Chroma configurable y repetición de capas

- **Chroma configurable completado el 17 de diciembre de 2026.** El inspector permite elegir color, tolerancia y suavidad y restablecer el verde de origen. El lienzo permite comparar el fotograma sin aplicar chroma a la capa seleccionada. Los ajustes opcionales usan la versión 14 del proyecto y también viajan con las fichas de memes. El ajuste predeterminado sigue siendo `0x00FF00:0.22:0.12`. La máscara del chroma se multiplica por el alfa del medio y la opacidad de la capa. Se verificaron verde, magenta, alfa parcial, coincidencia entre fotograma y MP4, y reapertura de los formatos 1 a 14.
- **Repetición completada el 17 de diciembre de 2026.** En **Superposición → Repetir capa** se eligen el inicio de origen y la duración del ciclo. **Duración** sigue indicando el tiempo visible. La repetición de imagen y sonido se limita al tramo visible dentro del montaje. La fase se conserva para el fotograma del monitor, **Ver tramo**, la mezcla, los recortes y las copias. Los proyectos con ciclos usan la versión 15 y las fichas de memes pueden conservarlos. El asistente admite el ciclo en una superposición y la revisión comprueba el intervalo de origen.
- Se verificaron dos colores y dos tonos, inicio de origen no nulo, una vuelta final incompleta, alfa parcial, imagen fija, mezcla silenciada, posicionamiento de la capa, reapertura y Deshacer. La mezcla de un tramo coincide por muestras con el mismo intervalo de la mezcla completa.

### [ ] D04 · Mejorar el recorte de personas y comprobarlo en movimiento

**Código.** `matte.process` usa una máscara de 192 × 192. Los tres modos de `ai_runtime.MODES` cambian resolución de salida, FPS y compresión.

**Comparación completada el 18 de diciembre de 2026.** **Quitar fondo de una persona…** abre una revisión del original y del recorte con un control de posición compartido. El recorte se muestra sobre damero, fondo claro, oscuro o el video de destino cuando hay montaje. El destino usa la misma posición y composición que la capa al añadirla. La confirmación publica el WebM como derivado y registra un único cambio que se puede deshacer.

**Ajustes y prueba corta completados el 18 de diciembre de 2026.** El diálogo permite ajustar el suavizado de bordes entre 0 y 100 % y la estabilización temporal entre 0 y 80 %. **Restablecer ajustes** recupera 0 y 13 %. **Probar hasta 3 s** prepara un archivo temporal desde el punto elegido y abre la comparación. **Procesar video completo** conserva los valores elegidos. Los ajustes de máscara distinguen las entradas de caché del recorte completo. Cambiar el fondo, la posición o el tamaño en la composición permite reutilizar el recorte.

**Exportación de secuencias PNG completada el 21 de diciembre de 2026.** Seleccionar un video transparente y abrir **Exportar secuencia PNG con alfa…** desde su menú contextual o **Herramientas de IA**. Se puede mantener la frecuencia del video o elegir otra. El diálogo compara la estimación de espacio con el espacio libre. La carpeta nueva contiene los fotogramas RGBA numerados desde 1, `secuencia.json` con los datos de la secuencia y, si se elige, `audio.wav` sincronizado. La carpeta se publica cuando termina toda la exportación.

Las pruebas confirmaron el alfa decodificado, la duración, el audio, la cancelación y la conservación del original. **Evaluación visual pendiente.** Usar muestras autorizadas de pelo, manos rápidas, contraluz y movimiento de cámara. Evaluar contorno, parpadeo, estela y tiempo por cuadro. La muestra local pequeña verifica el funcionamiento técnico. Depende de A08.

### [x] D05 · Alinear texto largo sin perder la transcripción

**Código.** `MAX_ALIGNMENT = 29.5` limita cada llamada de alineación forzada. `speech_long.py` lee el WAV por ventanas dentro del mismo trabajador local.

1. **Primera entrega completada el 21 de diciembre de 2026.** **Alinear transcripción…** permite elegir un tramo de 0,1 a 29,5 s mediante tiempos o marcadores, con la fuente de voz seleccionada. `extract_edit_voice` recibe el intervalo de montaje y el proceso devuelve los tiempos de los subtítulos y palabras trasladados una sola vez. La revisión muestra las filas nuevas y las afectadas. Conserva las filas exteriores y pide una decisión explícita para las que cruzan un límite. Si conservarlas superpone el texto nuevo, se puede cancelar para ajustar el tramo o elegir quitarlas completas. **Aplicar alineación** conserva el estilo actual y registra un solo cambio en el historial.
2. **Segunda entrega completada el 21 de diciembre de 2026.** **Alinear texto largo por ventanas** habilita tramos mayores de 29,5 s. Whisper se carga una vez. El reconocimiento se hace por ventanas solapadas, busca pausas cercanas a los límites y descarta observaciones duplicadas por texto y tiempo. Las coincidencias ordenadas vinculan la voz con las posiciones del texto original. La alineación forzada usa tramos de hasta 29,5 s y las frases conservan ortografía, puntuación y espacios. Si la correspondencia es ambigua se bloquea la aplicación. **Ajustar tramo…** recupera el texto y la selección anterior para corregir los límites.
3. El progreso usa la duración procesada, la carga de audio en memoria se limita a cada ventana y se puede cancelar entre ventanas o durante la revisión. Se comprobaron 29,5 s, 29,6 s, varias ventanas, silencio, repetición, desajuste y pista desplazada. **Validación pendiente.** Evaluar precisión con muestras de voz chilena autorizadas y revisar los controles en una ventana física.

### [x] D06 · Diccionario de marcas y estilos de subtítulos avanzados

- **Diccionario implementado el 21 de diciembre de 2026.** **Herramientas de IA → Diccionario de marcas…** crea perfiles locales y permite activar uno o desactivar las sugerencias. Cada regla asocia una palabra oída con su grafía deseada. La búsqueda distingue palabras completas e ignora mayúsculas y acentos agudos. Antes de guardar los subtítulos automáticos se revisan las ocurrencias individualmente. **Sugerencias de marcas…** en el editor permite revisar también texto existente, incluida una transcripción alineada cuando el usuario lo pide. A02 conserva los tiempos por palabra y la confirmación del montaje se puede deshacer.
- **Controles de disposición implementados el 21 de diciembre de 2026.** **Editar subtítulos → Estilo → Personalizar** permite configurar color de fondo, opacidad independiente del texto y fondo, alineación izquierda, centro o derecha, anclaje horizontal y espaciado entre letras. La altura se sigue controlando desde el editor y el lienzo. La caja de fondo ocupa el lugar de la sombra mientras está activa. Las opciones se ven en la vista previa y la exportación. Los proyectos con valores avanzados usan la versión 16 y los valores predeterminados se omiten. Estos ajustes conservan el texto, los tiempos y el SRT.
- **Segmentación y color por palabra implementados el 22 de diciembre de 2026.** **Editar subtítulos → Estilo → Personalizar** permite elegir palabras por línea, máximo de líneas, palabras por grupo y mayúsculas o minúsculas. El límite de líneas fija los saltos visuales. Los grupos usan los tiempos por palabra cuando corresponden al texto y se reparten proporcionalmente dentro de la fila cuando faltan. **Tiempos y color…** permite aplicar o quitar un color en cada palabra temporizada. Vista previa, ASS, MP4 y revisión de legibilidad usan la misma segmentación. Los tiempos originales y el SRT se conservan. Los proyectos que usan estas opciones se guardan en la versión 17.
- **Aparición y desvanecimiento implementados el 22 de diciembre de 2026.** **Editar subtítulos → Estilo → Personalizar** permite ajustar cada efecto y recorrer los cuadros de la animación. Los fundidos se aplican a cada grupo visible y conservan la fase cuando cambia la palabra resaltada o se reproduce un tramo del montaje. Los grupos breves ajustan la duración para conservar un fotograma a la opacidad configurada. El formato usa la versión 18 solo si se habilita algún fundido.
- **Resaltado progresivo implementado el 22 de diciembre de 2026.** En **Editar subtítulos → Estilo → Personalizar → Mostrar** se puede elegir **Resaltado progresivo**. El color avanza dentro de cada palabra según sus tiempos, queda visible durante las pausas del grupo y se reinicia al pasar al grupo siguiente. Los colores individuales conservan prioridad. Las filas sin tiempos conservan la vista de frase. Se puede recorrer la animación dentro del diálogo, y se conserva su fase en tramos y con fundidos. El formato usa la versión 19 al activarlo.
- **Zoom de entrada implementado el 22 de diciembre de 2026.** **Editar subtítulos → Estilo → Personalizar** permite elegir una duración y una escala inicial. Cada grupo crece hasta el tamaño del estilo, desde su alineación configurada. El mismo zoom se mantiene al actualizar el resaltado y al reproducir un tramo. Se puede combinar con fundidos, recorrer en el editor y exportar en ASS y MP4. Los ajustes de zoom se guardan en la versión 20 cuando difieren de los valores predeterminados.
- **Rebote de entrada implementado el 22 de diciembre de 2026.** **Editar subtítulos → Estilo → Personalizar** permite ajustar su duración y escala máxima. El grupo supera el tamaño normal, baja ligeramente y se estabiliza. Si hay zoom, el rebote empieza al terminarlo. La curva mantiene su fase entre palabras resaltadas y al reproducir un tramo. Los ajustes de rebote se guardan en la versión 21 cuando difieren de los valores predeterminados.
- **Desplazamiento vertical implementado el 22 de diciembre de 2026.** **Editar subtítulos → Estilo → Personalizar** permite definir la duración y el desplazamiento inicial como porcentaje de altura. El subtítulo entra desde arriba o desde abajo y se detiene en la posición configurada. La fase se conserva entre eventos de resaltado y en la reproducción de tramos. El lienzo renderiza el subtítulo a la altura del proyecto para conservar las partes visibles al arrastrar. Los valores avanzados se guardan en la versión 22.
- **Animación de escritura y aviso de fuentes implementados el 22 de diciembre de 2026.** **Editar subtítulos → Estilo → Personalizar** permite ajustar cuánto demora en aparecer el texto de cada grupo. El texto mantiene su posición mientras aparecen las letras. El monitor, ASS y MP4 usan el reloj del montaje y muestran la misma fase al reproducir un tramo. Si el sistema carece de la fuente seleccionada, el editor avisa y muestra la sustitución que usa FFmpeg. El proyecto conserva la fuente elegida. La duración de escritura se guarda en la versión 23 cuando se activa.

### [x] D07 · Asistente local predecible

**Implementado el 26 de diciembre de 2026.** El asistente local muestra los valores anteriores y propuestos, los clips de video que se recortan, desplazan o quitan, las filas de subtítulos que se reemplazan y las pistas de audio bloqueadas. La vista previa con IA añade el número de filas generadas. Se mantiene el esquema cerrado de operaciones y el destino de exportación se elige en el editor.

El inicio en el montaje, el origen en el archivo y los fundidos se aplican a un segmento identificado por la selección o su número dentro de la pista. Si hay ambigüedad, el asistente pide precisión. El volumen sigue siendo de pista. La confirmación comprueba que el proyecto sigue siendo el revisado y reutiliza el borrador con IA. La cancelación y los errores impiden aplicar el plan al montaje. Ollama sigue siendo local y opcional.

<a id="fase-e"></a>
## E. Herramientas de edición y publicidad

Desarrollar cada función con modelo, validación, control, vista previa, guardado si procede, exportación y prueba. B02 y B08 preceden a cambios de tiempo o esquema.

### [x] E01 · Encuadre, orientación y fondo

**Rotación y volteos implementados el 26 de diciembre de 2026.** En **Ajustes de clip** se puede girar un clip en pasos de 90° y voltearlo en los ejes de la imagen ya girada. **Restablecer imagen** recupera sus valores iniciales. El decodificador aplica primero la orientación del archivo. El monitor, los tramos y la exportación usan la misma composición. Con proporción **Original**, la orientación del primer clip define el lienzo. El formato `.mvs` usa la versión `24` al guardar cualquiera de estos ajustes.

**Recorte y encuadre implementados el 26 de diciembre de 2026.** En **Ajustes de clip**, **Recortar bordes** retira un porcentaje de cada lado antes de la rotación manual. **Ajustar** conserva toda la imagen recortada y **Rellenar** ocupa el lienzo con un recorte centrado. El diálogo incluye una vista previa del borrador y conserva el tamaño del lienzo. **Restablecer imagen** recupera el recorte de cero y el modo **Ajustar**. Los valores avanzados se guardan en `.mvs` versión `25`.

**Colocación y fondo implementados el 26 de diciembre de 2026.** En **Ajustes de clip → Colocación** se puede cambiar la escala, desplazar la imagen desde el centro y regular su opacidad. Los ajustes se aplican al encuadre del clip y se ven en el borrador antes de confirmar. **Lienzo → Fondo del lienzo** define el color visible en los márgenes o a través de la opacidad. Monitor, tramos, transiciones y MP4 comparten la composición. Los proyectos usan `.mvs` versión `26` si guardan una colocación avanzada o un fondo distinto del negro.

### [x] E02 · Velocidad constante con sonido sincronizado

**Implementado el 26 de diciembre de 2026.** En **Imagen y transición… → Velocidad**, cada video admite **0,5×**, **1×** o **2×**. El diálogo muestra el nuevo fin y avisa que las otras pistas conservan sus tiempos. Las fotos usan la duración explícita. El inicio y fin del recorte siguen en segundos del archivo y el montaje usa la duración dividida por la velocidad. El guardado usa `.mvs` versión `27` cuando algún clip se aparta de 1×.

La composición ajusta los tiempos de video antes de fijar los FPS y remuestrea el audio al mismo factor. Esto cambia el tono. Se eligió este método porque `atempo` adelantó el pitido sintético unos 56 ms a 0,5×, más de un fotograma a 30 FPS. El mismo reloj se usa en el monitor, los tramos, el MP4 y la extracción de voz. Los cortes, las transiciones y el acceso al archivo original convierten entre tiempo de montaje y tiempo de origen.

### [x] E03 · Congelar e invertir de forma acotada

**Implementada y verificada el 26 de diciembre de 2026.** **Congelar fotograma…** en el menú de un clip de video extrae el fotograma del archivo original en el instante elegido, sin capas ni subtítulos del proyecto, lo verifica y lo guarda como PNG en `.derived` mediante la copia verificada de A08. Lo inserta después del clip como imagen fija con duración editable usando la pista de fotos, conserva el ajuste de imagen y la transición del clip sin aplicar dos veces la transformación, y avisa de que no tendrá sonido y de que las demás pistas mantienen sus tiempos. La imagen reabre desde un proyecto guardado sin depender de la caché.

**Invertir clip…** procesa solo el tramo de origen del clip seleccionado en fragmentos acotados por un presupuesto de memoria configurable, invierte cada fragmento y recompone el resultado en orden inverso. Permite invertir el audio o silenciar el clip. El resultado se guarda como video derivado persistente en `.derived` y sustituye el clip conservando duración, velocidad, transición, grupo y ajustes. El archivo original no se modifica y el proyecto sigue usando la versión 27 del formato.

Se verificaron cinco pruebas nuevas de derivados, ocho de secuencia, 25 de proyectos, tres de secuencia PNG y una de interfaz con Qt sin pantalla y FFmpeg local: tres colores con tonos distintos en fragmentos de medio segundo, extremos coincidentes, continuidad de 30 fotogramas por color, inversión de audio, silencio, tramo parcial, cancelación sin publicar derivados, reapertura sin caché, Deshacer y Rehacer. Queda pendiente la regresión completa, probar videos largos reales, tasa variable, transparencia al invertir y revisar los controles en una ventana física.

### [x] E04 · Más transiciones, efectos y movimiento

**Implementada y verificada el 26 de diciembre de 2026.** Se añadió la transición **Deslizar a la izquierda** (`slideleft`) a `sequence.TRANSITIONS`; el diálogo de clip la ofrece automáticamente y comparte los límites de solape, `xfade` y el cruce de audio. Los proyectos que la usan guardan en versión `28` y las versiones anteriores la rechazan con un mensaje claro.

**Efectos por clip.** `ClipLook` admite `blur` (Desenfoque) y `vignette` (Viñeta) con intensidad de 0 a 100 y **Restablecer imagen** recupera el efecto predeterminado. La composición compartida por el monitor, los tramos y el MP4 aplica el filtro, y los proyectos con efectos usan la versión `29` omitiendo los campos cuando no hay efecto.

**Animación de capas.** `OverlayAnimation` define un segundo punto de posición horizontal y vertical, tamaño y opacidad; `motion_state` interpola linealmente durante la duración de la capa en una función pura. El inspector permite activar o quitar la animación y editar el segundo punto. Al recortar la capa se insertan los valores interpolados en ambos bordes. El render genera expresiones equivalentes para `scale`, `overlay` y `geq` que conservan la fase en tramos desplazados y se rechaza combinarla con **Repetir capa**. Los proyectos con animación usan la versión `30`; las versiones anteriores la rechazan.

Pasaron 94 pruebas dirigidas: cinco nuevas de efectos y movimiento más 25 de proyectos, 11 de recorte, ocho de secuencia, cinco de derivados, 38 de exportación y dos casos de interfaz con Qt sin pantalla y FFmpeg local. Se compararon inicio, centro, final, cruce de transición y tramo desplazado con el MP4; las imágenes sin animación conservaron la geometría idéntica. Queda pendiente la regresión completa, probar animación con capas de video, transparencia o chroma combinados, y revisar los controles en una ventana física.

### [x] E05 · Extraer y organizar audio

**Pruebas del 28 de diciembre de 2026.** Se ampliaron `tests/test_audio_export.py`, `test_projects.py`, `test_trim.py`, `test_ai.py` y `test_ui.py`; se reutilizó una muestra sintética de dos tonos (440 y 880 Hz) en las pruebas con medios reales y Qt. Pasaron los casos de tonos por flujo, rechazo de `media_audio` nulo en versiones 34 y 35, revinculación con homónimos de uno y dos flujos, pegado tras cambiar de flujo, capa repetida con su ciclo, caché de recortes separada por flujo sin borrar los WebM anteriores, monitor Qt con la pista elegida, cancelación y error del selector conservando el valor confirmado, Deshacer/Rehacer y reapertura. Se corrigió que la pista inicial de Qt no se reasignara durante la carga de un solo flujo. Forma parte de la regresión completa con 368 pruebas ejecutadas (363 aprobadas y 5 de IA opcional omitidas) y de las 8 pruebas de `test_ai.py` con `MVS_TEST_AI=1`, todas aprobadas.

**Implementada y verificada el 26 de diciembre de 2026.** `audio_export.py` reutiliza `render.extract_edit_voice` con `stereo=True` y `processed=True` para publicar un WAV estéreo de 48 kHz en un temporal vecino verificado y proteger los originales. **Proyecto → Exportar audio WAV…** permite elegir mezcla completa, video principal o una pista, y un intervalo con tiempos o marcadores; el diálogo explica qué ajustes incluye cada fuente.

**Separar audio del clip** en el menú de un clip principal crea una pista de audio nueva con el tramo en su posición exacta y el volumen del clip, y silencia la fuente para impedir la duplicación. Es una operación atómica con Deshacer; rechaza fotos, clips sin audio, transiciones y velocidades distintas de 1×, y conserva intactas las pistas existentes, incluidas las bloqueadas.

`Tools.probe` acepta `audio_index`, enumera los flujos de audio en `audio_streams` y conserva el primero por defecto. El índice elegido se usa en la composición, la vista previa y el MP4, `extract_edit_voice`, las ondas, la voz, el recorte de fondo, la secuencia PNG, la revisión de exportación y la inversión de clips.

Pasaron 90 pruebas dirigidas: tres nuevas de exportación y separación de audio, una de interfaz con Qt sin pantalla al 125 % y FFmpeg local, y las regresiones de audio, revisión de exportación, secuencia PNG, derivados, proyectos, exportación y transferencia de biblioteca. Se verificaron dos tonos por flujo con volumen distinto, render y voz con el flujo seleccionado, WAV por intervalo con volumen, fundido, silencio y cancelación, protección de originales, separación con pista bloqueada y retirada posterior de la parte.

**Selector de flujos añadido el 27 de diciembre de 2026.** `Inspector` muestra **Flujo de audio** en **Lienzo**, **Superposición** y **Audio** cuando el medio tiene más de un flujo. La elección se comprueba con FFmpeg en segundo plano y se aplica a todas las referencias del medio en el proyecto mediante `projects.replace_media`, conservando el resto del montaje y el historial. El proyecto guarda `media_audio` en la versión `35` solo cuando hay una elección distinta de cero; al reabrir se inspecciona de nuevo cada medio con su índice, se rechazan índices inexistentes y los proyectos anteriores siguen usando el primer flujo sin cambiar de versión. Se documentó el campo en `docs/project-format.md`.

Pasaron las pruebas dirigidas de audio y persistencia: cuatro de exportación de audio (incluido `media_audio`, reemplazo de referencias y rechazo de versión o índice inválidos), 25 de proyectos, dos de pistas de audio, tres de atenuación y silencios y cuatro de copia de proyectos; además, una prueba de interfaz del selector en Lienzo y Audio con Qt al 125 %, guardado y reapertura, y la regresión de controles en ventana baja. La regresión integral posterior ejecutó 354 pruebas: 349 aprobadas y 5 de IA omitidas; las 7 de `test_ai.py` con `MVS_TEST_AI=1` pasaron todas, incluidas las omitidas. Se retiraron los temporales de cada ejecución.

### [x] E06 · Niveles, normalización y reducción de ruido

**Implementada y verificada el 26 de diciembre de 2026.** `audio_analysis.py` mide pico, RMS, muestras saturadas y sonoridad de fragmentos reales extraídos con `extract_edit_voice`; usa `loudnorm` y `afftdn` solo si el FFmpeg elegido los ofrece. El mezclador muestra el pico y la sonoridad del tramo escuchado, avisa de saturación, permite activar la normalización de mezcla a −16 LUFS con una primera pasada de medición y una segunda de ganancia lineal limitada a −1,5 dBTP, y ofrece reducción de ruido de 0 a 100 % con la casilla **Oír antes de la reducción de ruido**. El silencio se muestra como «Sin señal» sin valores infinitos ni NaN.

La reducción de ruido se aplica a las fuentes antes del volumen y los fundidos, y el orden se comparte entre escucha, WAV y MP4. Si un filtro no está disponible, el audio se conserva sin cambios. El proyecto guarda `normalize_audio` en versión 31 y `noise_reduction` en versión 32, con retorno a la versión mínima al desactivarlos.

Pasaron 85 pruebas dirigidas: cuatro nuevas de análisis, normalización y reducción de ruido; una nueva de interfaz del mezclador; y regresiones de audio, exportación, proyectos, derivados, efectos y mezclador. Se midieron nivel, pico y duración en WAV y MP4 normalizados y con ruido reducido, el silencio sin valores infinitos y la conservación del audio cuando falta un filtro. Queda pendiente la regresión completa, escuchar las muestras con altavoces o audífonos reales y revisar los controles en una ventana física.

### [x] E07 · Atenuar música con voz y recortar silencios

**Implementada y verificada el 26 de diciembre de 2026.** `AudioDucking` define una fuente de voz y un destino (video principal o pista de audio) con intensidad, ataque y recuperación. El mezclador permite activarlos, ofrece comparación sin atenuación y no modifica pistas bloqueadas (la pista de destino bloqueada se rechaza). La señal de control se prepara aparte y se aplica con `sidechaincompress` al destino antes de la mezcla, sin sumar la voz dos veces; el resultado se comparte entre escucha, WAV y MP4. Los proyectos con atenuación usan la versión 33.

**Quitar silencios…** analiza la mezcla activa con umbral y duración mínima configurables, muestra las propuestas con márgenes de seguridad y duración resultante, permite excluirlas y aplica las seleccionadas desde el final del montaje mediante `trim.remove_interval` sobre un candidato completo. Los conflictos de transición y las pistas bloqueadas se rechazan antes de tocar el proyecto, todo se deshace en un solo paso y los marcadores conservan su tiempo absoluto. Los subtítulos se desplazan con el contenido y las sílabas cortas no se eliminan.

Pasaron 91 pruebas dirigidas: tres nuevas de atenuación y silencios, dos nuevas de interfaz y regresiones de audio, normalización, exportación, proyectos y recorte. Se midieron las frecuencias antes, durante y después de la voz, la ausencia de duplicación y el desplazamiento de subtítulos y marcadores. Queda pendiente la regresión completa, escuchar con altavoces o audífonos reales, revisar los controles en una ventana física y probar medios largos o con varias pistas.

### [x] E08 · Perfiles de marca y plantillas completas

**Implementada y verificada el 26 de diciembre de 2026.** `brand_profiles.py` guarda perfiles locales versionados en `.brand` con identificador, nombre, paleta de cinco colores, tipografía, estilo de título y logo gestionado por SHA-256 en `.brand/assets`. La publicación usa un temporal hermano y `publish_output`; editar o quitar un perfil no borra sus recursos ni altera los proyectos que ya los referencian.

`brand_templates.py` ofrece seis plantillas con campos editables y coordenadas proporcionales: producto con precio y llamada a la acción, descuento con distintivo, venta, meme, informativo y Reel. Reutiliza los prototipos y estilos de `title_templates.PRESETS` y los diseños de `TITLE_DESIGNS` y los títulos existentes, incluidas formas y distintivos como **Etiqueta turquesa** y **Contorno grueso**, sin recursos externos. El diálogo de marca permite crear, editar y quitar perfiles, editar campos y ver una muestra con el mismo `render_frame` antes de insertar. **Títulos y precios… → Plantilla de marca…** inserta los textos y, si existe logo, lo añade como capa de imagen persistente al proyecto; MainWindow registra textos, medio y capa en un solo paso de historial.

Pasaron 38 pruebas dirigidas: tres nuevas de perfiles, plantillas, render en 9:16 y 16:9, copia transportable y conservación al quitar perfiles; dos nuevas de interfaz; y regresiones de plantillas, copia de proyectos, proyectos y títulos. Queda pendiente la regresión completa, probar logos reales con transparencia y tamaños grandes, fuentes instaladas en otro Windows y revisar los controles en una ventana física.

### [x] E09 · Calidad, tamaño y perfiles de exportación para redes

**Implementada y verificada el 26 de diciembre de 2026.** `ui/export_profiles.py` conserva los dos perfiles iniciales y agrega sugerencias orientativas para Reels, TikTok, Facebook y YouTube, sin declarar límites oficiales. Los perfiles guardados antiguos siguen cargando con tamaño automático y conservan el codificador elegido; el nuevo formato admite dimensiones personalizadas pares.

`edit_settings.ExportOptions` define los modos de salida independientes del `.mvs`: predeterminado, calidad constante y bitrate objetivo mutuamente exclusivos, con CRF para CPU y `global_quality` para Quick Sync sin equiparar escalas. `render._video_options` traduce cada modo por codificador y `export_mp4` conserva la opción en el respaldo CPU; no se añadieron códecs sin prueba y compatibilidad. El resumen de exportación muestra dimensiones, FPS, reescalado, aviso al ampliar medios pequeños, espacio libre, archivo anterior conservado al reemplazar y estimación para bitrate fijo con margen de contenedor; en calidad variable indica que el tamaño depende del contenido.

El tamaño personalizado par se aplica en `Edit.dimensions`, validación, vista previa escalada, inspector, perfiles guardados, serialización `.mvs` versión 34 y lotes. Pasaron 91 pruebas dirigidas: seis nuevas de opciones, perfiles, estimación, exportación 1080 × 1920 con FFprobe y decodificación, cancelación, respaldo CPU y lotes; tres nuevas de interfaz para opciones exclusivas, espacio, reescalado de foto pequeña e inspector; y regresiones de exportación, revisión, lotes, proyectos, copia de proyectos y perfiles guardados. No se ejecutó la regresión completa ni una exportación real con Quick Sync usando los nuevos modos.

### [x] E10 · Cola de exportación y versiones del mismo proyecto

**Pruebas del 28 de diciembre de 2026.** `tests/test_batch.py` exporta en lote dos proyectos con el mismo archivo de dos tonos y flujos distintos, repite un índice en otro proyecto y añade un proyecto con índice inexistente. Se comprobaron las frecuencias 440 y 880 Hz de cada MP4, que la inspección se cachee por ruta y flujo, que el índice inexistente falle de forma aislada sin detener el lote y que el archivo original permanezca intacto. Forma parte de la regresión completa: 368 pruebas ejecutadas, 363 aprobadas y 5 de IA opcional omitidas; las 8 de `test_ai.py` con `MVS_TEST_AI=1` pasaron después.

**Implementada y verificada el 26 de diciembre de 2026.** `batch.py` define `BatchRequest` y entradas con perfil capturado al encolar. `plan_batch` admite solicitudes por combinación de proyecto y perfil, conserva el nombre clásico para el formato del proyecto y reserva nombres por destino con sufijos ante coincidencias o archivos existentes. `export_batch` aplica el perfil solo en memoria sobre la edición cargada, elige el codificador del perfil cuando existe, conserva el `.mvs` intacto y ofrece progreso y tiempo por trabajo. `retry_failed` replanifica únicamente los trabajos fallidos con nombres libres.

`ui/batch_dialog.py` permite elegir entre el formato del proyecto, los perfiles predefinidos y los guardados; añade un perfil nuevo a los proyectos seleccionados y captura una instantánea congelada en cada trabajo. La tabla muestra proyecto, perfil, MP4, progreso, tiempo y estado o error por fila, con el detalle completo al seleccionarla. **Reintentar fallidos** vuelve a ejecutar solo los trabajos con error, replanificando su nombre si otro archivo apareció en el destino. Si un archivo aparece después de planificar, el trabajo falla sin sobrescribirlo y las salidas ya completadas se conservan.

Pasaron 60 pruebas dirigidas: tres nuevas de lote para dos perfiles del mismo proyecto, reserva de nombres coincidentes, archivo aparecido tras planificar, cancelación a mitad, reintento exclusivo, progreso y tiempo por fila y hashes intactos de proyectos; una nueva de interfaz para cola por perfil y reintento; y regresiones de opciones de exportación, revisión, lotes, exportación, perfiles guardados y resumen. Se retiraron los temporales de cada ejecución. Quedan pendientes la regresión completa, revisar los controles en una ventana física y probar lotes con medios largos y varios perfiles.

<a id="fase-f"></a>
## F. Pruebas, componentes y mantenimiento

### [x] F01 · Aislar pruebas y cerrar todos los recursos

**Implementada y verificada el 26 de diciembre de 2026.** `tests/qt_test_support.py` crea antes de cada prueba un perfil temporal para configuración, biblioteca, recuperación, fondos, derivados y marca, y sustituye los nombres importados en cada módulo sin cambiar globalmente `media.components_root`, de modo que FFmpeg, modelos y muestras siguen en lectura real. `InterfaceTests` hereda esa base y `discard_and_close` espera el cierre real y procesa eventos diferidos.

`session_cleanup.TemporarySession` reemplaza los directorios temporales que ignoraban errores. `ExportCoordinator`, `QuickPreview`, `MemePreview` y `PreviewIntervalDialog` detienen la reproducción, desvinculan las fuentes de Qt, esperan sus trabajos y reintentan el retiro de forma acotada durante dos segundos; si el archivo sigue retenido registran el fallo con `logging`. `Preview.detach` limpia el reproductor y `MainWindow.closeEvent` detiene los temporizadores de historial y recuperación mediante `ProjectMenu.stop_timers`, pausa la reproducción, espera los trabajos propios —incluidos los recientes— y solo entonces limpia las sesiones.

`scripts/test.ps1` incorpora `-Offscreen` con `QT_QPA_PLATFORM=offscreen`, escala 125 %, fuentes de Windows cargadas con `QFontDatabase` y `scripts/run_tests.py`, que resume pruebas ejecutadas, fallos, errores y omisiones separando hardware, entorno, opcionales y otras. El modo interactivo anterior se conserva sin `-Offscreen`.

Pasaron 18 pruebas dirigidas: dos nuevas de limpieza temporal, dos nuevas de interfaz para aislamiento de configuración y reintento de sesiones, dos del asistente con la nueva base y regresiones de cierre, recuperación, autoguardado, vista rápida, tramo, perfiles de marca, biblioteca y memes. Se ejecutaron dos ventanas seguidas en la misma sesión, se esperó el intervalo de autoguardado sin que reapareciera la recuperación y se comprobaron intactos `settings.ini`, recientes, biblioteca y recuperaciones ajenas. Se retiraron los temporales de cada ejecución. Quedan pendientes la regresión completa, una ventana física y probar un bloqueo real de archivo en otro Windows.

### [x] F02 · Decidir si se permite editar sin modelos de IA

**Aprobada e implementada el 26 de diciembre de 2026.** Se añade **Abrir solo para editar** en `ui/setup_dialog.py` cuando FFmpeg y FFprobe están disponibles, conservando **Abrir editor** y **Instalar pendientes** para la preparación completa. El botón se deshabilita sin FFmpeg, durante una instalación y mientras el diálogo está ocupado; cancelar una descarga deja disponible el modo básico. `__main__.startup` decide entre inicio completo, básico o salida y muestra un estado claro sin exigir Ollama.

`MainWindow._ready_for_ai` muestra qué falta y ofrece **Abrir Componentes**, abre `ComponentsDialog` enfocado en el modelo necesario, permite descargar o reparar solo lo elegido y espera el trabajo para reanudar la acción de IA solicitada si queda disponible. Las funciones de edición y exportación siguen operando sin modelos de IA. Se actualizaron `README.md` y las guías de distribución y diagnóstico.

Pasaron 14 pruebas dirigidas: seis de arranque (preparación completa, omisión del diálogo completo, modo básico sin descargas, asistente ausente, FFmpeg ausente y cancelación de instalación), una de reparación con retorno al flujo de IA, cinco de reparación de componentes y dos de modelos. Se retiraron los temporales de cada ejecución. Quedan pendientes la regresión completa, probar un inicio básico sin red en un Windows limpio y una descarga real de modelos desde este flujo.

### [x] F03 · Inventario de componentes y reparación verificable

**Implementada el 26 de diciembre de 2026.** `component_catalog.py` define el catálogo común de FFmpeg, motor de IA y los cinco modelos (Whisper Small, Base, Tiny, Medium y PP-HumanSeg) con clave, nombre, categoría, versión o revisión, licencia registrada, capacidades, acciones, espacio requerido, ubicación local o vinculada y modelo asociado. El inventario persiste en el perfil local la última prueba, fecha, mensaje y huella de ubicación, y distingue Pendiente, Incompleto, Detectado por tamaño, Verificado, Dañado y En uso mediante bloqueos de componente. La preparación, el administrador y `scripts/maintenance.py` (con acción `inventario` y todos los modelos) consumen el mismo catálogo.

`models.install_model` prepara el conjunto completo en una carpeta temporal aparte, reutiliza archivos locales ya verificados, descarga lo necesario, comprueba todas las huellas y ejecuta una prueba mínima antes de activar. Conserva el conjunto anterior como respaldo hasta confirmar la activación, restaura si falla y nunca escribe en la carpeta compartida de modelos. FFmpeg, modelos y motor de IA comprueban espacio libre antes de reparar, bloquean operaciones concurrentes sobre el mismo componente y registran la fecha y el resultado de cada verificación. `install_ai` mantiene la negativa a ejecutar pip en el paquete distribuido y aplica espacio y bloqueo. `ui/components_dialog.py` muestra estado, ubicación, categoría, versión, licencia, espacio, capacidades, acciones y última prueba con fecha.

Pasaron 23 pruebas dirigidas: nueve de modelos, catálogo y seguridad de IA (incluida la prueba de pip en distribución congelada); siete de componentes y FFmpeg; y siete de interfaz de inicio y reparación. Se cubrieron archivos de tamaño correcto con contenido alterado, descarga interrumpida, dos instancias, falta de espacio, rollback por prueba mínima y activación, y reutilización offline. También se verificó `python -m scripts.maintenance inventario`. Se retiraron los temporales de cada ejecución. Quedan pendientes la regresión completa y validar descargas, reparaciones y bloqueos reales en un Windows limpio; las pruebas simuladas no certifican una instalación real.

### [x] F04 · Espacio y mantenimiento sin pérdida de proyectos

**Implementada el 26 de diciembre de 2026.** `storage_maintenance.py` inventaría en segundo plano temporales de sesión, recuperaciones, fondos referenciables, biblioteca, modelos locales y compartidos, respaldos, medios derivados, marca y exportaciones registradas. Cada elemento incluye categoría, ruta, tamaño, última modificación, huella, motivo de protección y aviso; los modelos opcionales locales se marcan como selección independiente con coste de reinstalación. **Más → Espacio y mantenimiento…** ofrece el inventario en `ui/storage_dialog.py`, con selección de regenerables, confirmación con la lista exacta y cancelación.

La liberación solo admite temporales de sesión inactivos con marca, modelos locales conocidos seleccionados uno a uno y respaldos antiguos de FFmpeg. Rechaza enlaces, uniones y rutas fuera de las raíces administradas, comprueba que el elemento no cambió desde el inventario, protege sesiones activas mediante marca de proceso y evita operaciones concurrentes con un bloqueo de mantenimiento. No limpia en bloque `.cache`, `.components`, `build` ni `dist`, y mantiene protegidos proyectos, derivados, fondos referenciables, recuperaciones, biblioteca y modelos compartidos. `TemporarySession` añade una marca de sesión y las exportaciones se registran en preferencias para mostrarlas protegidas.

Pasaron 10 pruebas dirigidas: cuatro nuevas de inventario, protección, enlaces y uniones, sesión activa y cancelación parcial; una nueva de interfaz con confirmación, selección independiente y resultado parcial; y regresiones de limpieza de sesiones, aislamiento Qt, lotes y resumen de exportación. Se comprobó una unión real hacia una carpeta centinela externa sin tocarla. Se retiraron los temporales de cada ejecución. Quedan pendientes la regresión completa, probar dos procesos reales y volúmenes grandes en Windows limpio, y revisar los controles en una ventana física.

### [x] F05 · Diagnóstico y soporte desde el editor

**Implementada el 26 de diciembre de 2026.** `diagnostics.py` reúne el informe local con sistema, versiones, espacio, memoria sin dependencias, FFmpeg/FFprobe con `Tools.verify`, prueba real de codificación CPU, `quick_sync_available`, `verify_ai`, `check_model` para los cinco modelos, errores recientes saneados y acciones de reparación. La prueba ampliada de voz, alineación, fondo y exportación solo se ejecuta con muestras existentes autorizadas; con audio solo de voz prepara un video temporal. Sin muestra o sin FFmpeg, cada comprobación indica «Sin probar». El informe se sanea para ocultar rutas personales y no incluye transcripciones ni instrucciones.

`ui/diagnostics_dialog.py` abre desde **Más → Diagnóstico y soporte…**, ejecuta en segundo plano con progreso y cancelación, permite elegir o quitar muestras autorizadas, previsualiza el informe, lo copia al portapapeles o lo guarda como texto sin envío automático y ofrece restablecer preferencias con confirmación y respaldo verificado previo. `__main__` configura un registro local rotativo para arranque y cierre; `Jobs` registra cada trabajo con fase, duración, resultado y detalle acotado sin guardar resultados ni contenidos privados.

Pasaron 15 pruebas dirigidas: siete nuevas de dominio (incluido chequeo real de codificación CPU con FFmpeg local), tres nuevas de interfaz (informe, muestras, copia, guardado, cancelación, respaldo y confirmación) y cinco regresiones de trabajos, espacio y tres de arranque. Se cubrieron configuración dañada, carpeta sin escritura, FFmpeg sin ASS, modelo ausente, rotación, saneo de rutas y diagnóstico cancelado. Se retiraron los temporales de cada ejecución. Quedan pendientes la regresión completa, revisar el diálogo en una ventana física y probar el registro en un Windows limpio.

### [x] F06 · Traslado sin internet y actualizaciones controladas

**Pruebas del 28 de diciembre de 2026.** `tests/test_local_updates.py` cubre con carpetas ficticias aisladas el espacio insuficiente para la suma de preparación y respaldo en el mismo volumen, el cálculo independiente entre volúmenes distintos, la carpeta portable `Datos` con distinta capitalización, el rechazo del destino cambiado antes de activar (versión, modo, archivo aparecido o eliminado), la cancelación antes de crear el marcador y después de activar o verificar, la interrupción con recuperación posterior, el bloqueo por un marcador pendiente, los enlaces y uniones rechazados, el respaldo corrupto de un archivo y de las preferencias, el archivo nuevo modificado que no se elimina, la recuperación de preferencias y los nombres con distinta capitalización entre el paquete y el respaldo. Se corrigió que el marcador guarde y verifique el tamaño y la huella SHA-256 del respaldo de configuración antes de publicarlo. Forma parte de la regresión completa: 368 pruebas ejecutadas, 363 aprobadas y 5 de IA opcional omitidas; las 8 de `test_ai.py` con `MVS_TEST_AI=1` pasaron después. Quedan pendientes las pruebas reales en Windows limpio y la evaluación independiente de narración, aceleradores y segmentación.

**Implementada el 26 de diciembre de 2026.** `models.py` exporta e importa paquetes de modelos separados con manifiesto de formato y versión, tamaños, huellas y rutas relativas sin datos personales. La importación verifica cada archivo contra el catálogo local confiable, rechaza modelos desconocidos, archivos sobrantes o faltantes, enlaces, uniones y rutas inválidas, comprueba espacio y bloqueo, prepara una copia temporal, valida la configuración sin ejecutar binarios del paquete y activa con rollback del conjunto anterior. `preferences_transfer.py` exporta un JSON portable con claves permitidas, tamaños y SHA-256, excluyendo rutas, recientes, favoritos, codificador de hardware y ejecutable local; la importación valida las huellas y formatos, respalda `settings.ini` antes de aplicar y conserva las claves locales no portables. **Traslado sin internet…** está disponible en Componentes, en la preparación inicial y en **Más**, y también desde `scripts/maintenance.py` con acciones separadas y confirmación para importar.

`local_updates.py` y **Más → Actualización local…** revisan un paquete `actualizacion-mvs.json` de aplicación o componente: validan formato, modo, versión mínima, versión nueva posterior, cambios, archivos, tamaños, huellas, espacio y compatibilidad. La copia portable usa `datos` y `datos/.cache/updates`; la instalación usa datos y respaldos bajo `%LOCALAPPDATA%\MiVideoStudio`, fuera de la carpeta del programa, y un paquete de un modo no se aplica al otro. Antes de activar se guarda la versión anterior completa y la configuración compatible; si falla la copia, la activación o la verificación posterior, se restaura automáticamente la versión anterior. Un marcador pendiente permite recuperar en el siguiente arranque si el proceso se interrumpe. [Guía de traslado y actualización](docs/traslado-actualizacion.md).

Pasaron 40 pruebas dirigidas: trece nuevas de dominio (modelos, preferencias, exportación/importación, manipulación, espacio, cancelación, rollback, modos separados, plan, activación, fallo antes y después de activar, recuperación pendiente y CLI), tres nuevas de interfaz (traslado, carpetas de modelos y actualización), ocho regresiones de interfaz (inicio, componentes, asistencia y diagnóstico) y dieciséis regresiones de modelos y componentes. Se retiraron los temporales de cada ejecución. Quedan pendientes la regresión completa, probar un paquete real y el arranque posterior sin red en Windows limpio, y la evaluación independiente de narración local, otros aceleradores y modelos de segmentación; no se instalaron motores ni pesos nuevos sin autorización.

### [ ] F07 · Proteger la distribución y probar Windows limpio

**Solo al solicitar distribución.** Usar `scripts/verify_distribution.ps1` para verificar. La limpieza se gestiona por separado con `scripts/clean_release_artifacts.ps1` y requiere una solicitud expresa. Conservar el instalador necesario para probar la actualización.

1. Revisar `packaging/archive.py`, `installer.nsi`, `collect_notices.py`, requisitos y licencias antes de construir. Confirmar que los paquetes no incluyen medios de prueba, proyectos, registros, preferencias ni pesos personales. Comprobar versiones y avisos de terceros. No actualizar textos de versión por cambios solo de planificación.
2. En Windows x64 limpio compatible y usuario estándar, sin Python, FFmpeg ni herramientas de desarrollo, probar instalador y portable en rutas distintas con espacios y ñ. Verificar preparación con descarga autorizada, interrupción, reanudación, modelos vinculados y modo sin red. Repetir en las versiones de Windows que se pretenda declarar compatibles.
3. Crear un proyecto, exportar, actualizar desde la versión previa conservando configuración, desinstalar y confirmar que siguen los datos y modelos. Probar el portable en otro equipo. Comparar hashes del ejecutable, comprobar el ZIP fuente por separado y registrar resultados por entorno. Una prueba con perfil aislado en el equipo de desarrollo no sustituye un Windows limpio.

**Avance del 26 de diciembre de 2026, sin generar ni actualizar paquetes ni manuales.** `verify_distribution.ps1` ya no retira paquetes: solo verifica y recuerda el comando expreso de limpieza. `release_names.ps1` incorpora `Get-OlderReleaseArtifacts`, que planifica la retirada de versiones anteriores, conserva la versión actual, las posteriores, los archivos ajenos y el instalador anterior más cercano para probar actualización. `scripts/clean_release_artifacts.ps1` muestra primero la lista y solo elimina con `-Apply`; admite `-KeepInstallerVersion`. Se revisó el empaquetado: `archive.py` usa listas explícitas, excluye datos de usuario, registros, preferencias, proyectos, medios, pesos, entornos ocultos, enlaces y uniones, y evita duplicar `portable.flag`; `installer.nsi` mantiene la instalación por usuario y no toca los datos fuera de su carpeta; `build.ps1` incorpora la guía nueva y el desinstalador la retira; se comprobaron requisitos fijados y avisos de terceros, añadiendo NumPy y setuptools a `LICENSES.md`. No se cambiaron textos de versión.

Pasaron 7 pruebas dirigidas de empaquetado: política en carpeta ficticia con versiones anterior, actual, posterior, archivos ajenos e instalador conservado; vista previa sin cambios; retirada exacta con `-Apply`; falta de paquetes actuales; verificación sin retirada; consistencia de build, instalador, requisitos fijados, avisos y licencias; y contenido excluido en ZIP portable y de código fuente. No se generaron paquetes ni manuales. Siguen pendientes las pruebas reales de instalador y portable en Windows x64 limpio, con actualización desde la versión previa, desinstalación, segundo equipo, red desconectada y comparación de hashes; solo deben hacerse al solicitar distribución.

<a id="fase-g"></a>
## G. Protocolo de comprobación y entrega

### Resultados de las pruebas

- **Regresión completa del 28 de diciembre de 2026 (E05, E10 y F06).** Con Qt sin pantalla al 125 %, fuentes de Windows, FFmpeg y `MVS_TEST_UI=1`, `scripts/test.ps1 -Offscreen` ejecutó 368 pruebas en 394,901 s: 363 aprobadas y 5 de IA opcional omitidas. Después, las 8 pruebas de `tests/test_ai.py` con `MVS_TEST_AI=1` pasaron todas en 118,508 s, incluidas las 5 omitidas. Se probaron la selección de flujo en audio, lotes, revinculación, pegado, monitor Qt, casos de actualización local, respaldos corruptos, cancelación y recuperación de preferencias. Se corrigieron la pista inicial de Qt y la verificación del respaldo de configuración. Se retiraron los temporales. No sustituye pantalla física, altavoces, voz chilena natural ni Windows limpio.
- **Regresión completa del 26 de diciembre de 2026.** Con Qt sin pantalla al 125 %, fuentes de Windows, FFmpeg y `MVS_TEST_UI=1`, pasaron 347 de 352 pruebas y quedaron 5 de IA opcional omitidas; después pasaron las 7 de `test_ai.py` con `MVS_TEST_AI=1`, incluidas esas 5. Se corrigió en `Inspector` la altura mínima de un campo de Superposición en ventana baja (35 frente a 36 px) y la repetición completa quedó sin fallos. Se retiraron los temporales. No sustituye pantalla física, altavoces, voz chilena natural ni Windows limpio.
- Se revisaron requisitos, estado, interfaz, dominio, persistencia, filtros, IA, biblioteca, scripts y pruebas. Se ejecutó el descubrimiento de **115 pruebas** con interfaz e IA habilitadas, Python 3.12.10, FFmpeg local y Qt sin pantalla al 125 %. En 323,663 s se registraron tres fallos de subprueba en un solo método de ventana baja, para Lienzo, Superposición y Audio. La primera captura no mostraba glifos legibles.
- Al cargar fuentes de Windows explícitamente, se repitieron las **33 pruebas de interfaz** en 100,299 s y pasaron todas. Las 33 están incluidas en las 115. No hubo una segunda ejecución integral con esa configuración. No relajar las aserciones del inspector para ocultar el problema de fuentes.
- Se hicieron comprobaciones adicionales independientes con un MP4 azul de un segundo a 160 × 90, subtítulos, fichas y un montaje con tono sintético. Las fichas A01, A02, A04, A06, A07, B01, B02, B03, C01 y F01 registran las observaciones. El hash del video usado en la prueba de biblioteca se conservó. Los casos nuevos aún deben incorporarse como pruebas permanentes.
- No se probaron una instalación limpia, descargas, actualización real, segundo equipo, pantalla física a distintas escalas, altavoces, material largo 1080p/4K, voz chilena natural, cabello y movimiento real, ni todas las combinaciones de formatos. No se modificó el código de ejecución.

### Comandos desde la raíz del proyecto

Abrir una sesión de PowerShell para las pruebas. Los valores de entorno siguientes son de esa sesión. Usar una carpeta temporal única en `build` y comprobar su contenido al terminar. Si el entorno restringido no deja crear o leer archivos dentro, usar los permisos de ejecución previstos por el entorno. No cambiar permisos del sistema.

```powershell
$python = (Resolve-Path -LiteralPath '.\.venv\Scripts\python.exe').Path
$run = Join-Path (Resolve-Path -LiteralPath '.\build').Path ('qa-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $run | Out-Null
$env:TEMP = $run
$env:TMP = $run
$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:QT_QPA_PLATFORM = 'offscreen'
$env:QT_SCALE_FACTOR = '1.25'
$env:QT_QPA_FONTDIR = Join-Path $env:WINDIR 'Fonts'
& $python -B -c "from mi_video_studio.media import Tools; t=Tools.detect(); print(t); assert t is not None"
if ($LASTEXITCODE -ne 0) { throw 'FFmpeg o FFprobe no disponibles' }
```

Ejemplo de prueba de dominio individual. Cambiar el patrón por el archivo necesario según la tabla inferior.

```powershell
& $python -B -m unittest discover -s tests -p 'test_sequence.py' -v
if ($LASTEXITCODE -ne 0) { throw 'Falló la prueba dirigida' }
```

Para Qt antes de F01, utilizar este bloque tras la preparación anterior. El perfil temporal se aplica antes de crear ventanas. Para una prueba concreta usar, por ejemplo, `$env:MVS_CASE='caption_search'`. Dejar la cadena vacía para todos los casos del patrón. Para la suite completa cambiar el patrón a `test_*.py`, habilitar IA y comprobar que existan `.cache/ai-fixtures/habla.mp4` y `persona.mp4`. No descargar ni preparar muestras automáticamente.

```powershell
$env:MVS_TEST_UI = '1'
$env:MVS_TEST_AI = '0'
$env:MVS_PATTERN = 'test_ui.py'
$env:MVS_CASE = ''
@'
import os, sys, unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication
from mi_video_studio.ui import main_window, project_menu
from mi_video_studio import ai_runtime
app = QApplication.instance() or QApplication([])
for font in ('segoeui', 'segoeuib', 'consola'):
    path = Path(os.environ['WINDIR']) / 'Fonts' / (font + '.ttf')
    if QFontDatabase.addApplicationFont(str(path)) < 0:
        raise RuntimeError(str(path))
with TemporaryDirectory(prefix='mvs-perfil-') as tmp:
    profile = Path(tmp) / '.components'
    profile.mkdir()
    loader = unittest.TestLoader()
    if os.getenv('MVS_CASE'):
        loader.testNamePatterns = ['*' + os.environ['MVS_CASE'] + '*']
    with (patch.object(main_window, 'components_root', return_value=profile),
          patch.object(project_menu, 'components_root', return_value=profile),
          patch.object(ai_runtime, 'background_cache', return_value=Path(tmp)/'backgrounds')):
        suite = loader.discover('tests', pattern=os.environ['MVS_PATTERN'])
        if not suite.countTestCases():
            raise RuntimeError('No se encontraron pruebas')
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        sys.exit(not result.wasSuccessful())
'@ | & $python -B -
if ($LASTEXITCODE -ne 0) { throw 'Revisar fallos de prueba' }
Get-ChildItem -LiteralPath $run -Force
```

El bloque no aísla automáticamente servicios nuevos. En pruebas de biblioteca, sustituir también `mi_video_studio.library.library_root` por una carpeta propia. Usar las rutas del código fuente, conservar el diagnóstico cuando una prueba falle y distinguir una omisión de una aprobación. Al acabar, retirar exclusivamente los temporales identificados de esa ejecución, sin seguir enlaces. Cerrar la consola de prueba para descartar las variables de sesión.

| Cambio | Pruebas existentes en `tests/` que deben acompañar a las nuevas |
|---|---|
| A01–A03, D05–D06 | `test_subtitles.py`, casos Qt con `caption`, `test_export.py`. Añadir `test_ai.py` cuando cambie la voz |
| A04–A05, B01, B08, C07 | `test_projects.py`, `test_project_copy.py`, `test_batch.py` y casos Qt de apertura, historial y recuperación |
| A06–A08, D01–D04 | `test_export.py`, `test_ai.py`, `test_png_sequence.py`, Qt de biblioteca y lienzo, `test_library.py` |
| B02–B05, E01–E07 | `test_sequence.py`, `test_trim.py`, `test_audio_tracks.py`, `test_audio_export.py`, `test_export.py`, Qt de fotos, mezclador y grupos |
| B06, E09–E10 | `test_export_review.py`, `test_batch.py`, `test_export.py` y Qt de resumen, perfiles y lotes |
| B07, C01–C06, F01 | `test_ui.py` con las fuentes previstas, casos de cancelación y cierre, mediciones antes/después |
| D07, E08, F02–F06 | `test_assistant.py`, `test_templates.py`, `test_models.py`, `test_components.py`, `test_offline_transfer.py`, `test_local_updates.py` y los casos Qt pertinentes |

### Pruebas de aceptación por flujo

| Flujo | Escenario y resultado exigido |
|---|---|
| Anuncio corto | Foto vertical + dos clips de color con transición + precio y logo + música. Ajustar formato, copiar grupo, mover y deshacer. Guardar, reabrir y exportar. Comparar dimensiones, fotogramas, textos, audio y hashes de originales. |
| Subtítulos | Voz española diferida sobre música, transcribir la voz aislada, corregir una marca, dividir/unir y aplicar diseño. Comprobar palabras, altura y color en fotograma, tramo, MP4 y ASS. SRT y VTT mantienen las frases. |
| Meme reutilizable | Quitar verde o fondo de persona, colocar al cabezal, cambiar tamaño y nivel, guardar en biblioteca, reutilizar sin IA y quitar ficha. Los dos proyectos reabren. La copia con medios funciona sin acceso a originales. |
| Fallo y recuperación | Cancelar un diálogo, simular escritura fallida, recuperar copia, relocalizar un medio y reintentar. Ningún fallo altera el montaje anterior ni publica archivos parciales. |
| Lote y rendimiento | Dos válidos y uno inválido con nombres repetidos. Cancelar después de una salida y reintentar. Medir respuesta al final de un proyecto largo, espacio temporal máximo y latencia del mezclador. |
| Independencia | Tras la preparación, abrir sin conexión, editar, ejecutar voz y segmentación, guardar y exportar sin servicios externos. Documentar versiones, equipo, omisiones y si se probó desde fuente o distribución. |

**Cobertura del objetivo de `prompt.md` §26.** Los puntos 1, 2, 15–18 se verifican con F02–F07 y el flujo de independencia. Los puntos 3, 10–14 se cubren con A–C y E. Los puntos 4–9 y 19 requieren además D y las muestras reales indicadas. La revisión local no certifica por sí sola los 19 puntos.

### Antes de marcar una ficha

- [ ] La prueba reproduce el comportamiento anterior o define la función nueva de forma medible. Pasa después del cambio y también pasan las regresiones pertinentes.
- [ ] Se verificaron cancelación, error, estado anterior, Deshacer/Rehacer y guardado/reapertura cuando corresponden. Se comprobó el resultado real, además del retorno del proceso.
- [ ] Si cambia la composición, usar medios propios pequeños, comparar un cuadro fuera y otro dentro del efecto, medir el sonido y comprobar el SHA-256 original. Si cambia persistencia, verificar proyecto antiguo y versión mínima.
- [ ] Queda registrado en `PROJECT_STATE.md` el identificador, archivos tocados, pruebas y resultado, limitaciones, temporales retirados y siguiente ficha. Si falta una prueba importante, anotar «parcial» y dejar la casilla abierta. No tocar `dist` sin solicitud expresa.
