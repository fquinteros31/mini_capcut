# Mi Video Studio

Versión de desarrollo del editor local para Windows x64. Une clips en una pista de video con varias superposiciones, pistas de audio independientes, títulos y subtítulos. Guarda proyectos `.mvs`, genera subtítulos en CPU y produce videos transparentes mediante segmentación local. La previsualización y el MP4 comparten la geometría de las capas.

## Abrir el editor

Para usarlo en Windows x64, abre el instalador `MiVideoStudio_0.13.0_Setup.exe` de `dist` o extrae `MiVideoStudio_0.13.0_Portable.zip` y ejecuta `MiVideoStudio.exe`. Ambos paquetes incluyen el motor de IA. Prepara FFmpeg y los modelos pendientes en **Preparar Mi Video Studio** al abrir por primera vez. [Guía de distribución](docs/distribucion-windows.md).

Para resolver problemas de importación, exportación o IA, consulta la [guía de diagnóstico e inventario](docs/diagnostico.md).

En el equipo de desarrollo, abre **Iniciar Mi Video Studio.cmd**. Para preparar otro entorno de desarrollo con Python 3.12 x64, ejecuta estos comandos desde la carpeta del proyecto.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m mi_video_studio
```

En **Componentes y dependencias**, puedes descargar FFmpeg o seleccionar una carpeta que contenga `ffmpeg.exe` y `ffprobe.exe`. Para incorporar subtítulos al MP4, usa una compilación con `libass`. **Verificar** prueba codificación, decodificación y el filtro ASS cuando está disponible. La descarga usa la versión y el SHA-256 registrados en `mi_video_studio/components.py`.

Cuando falta algún componente al abrir la aplicación, **Preparar Mi Video Studio** muestra los pendientes y habilita **Abrir editor** al detectarlos todos. La lista incluye FFmpeg y FFprobe, el motor local y los modelos Whisper Small, Whisper Base y PP-HumanSeg. Si FFmpeg y FFprobe están disponibles, también puedes pulsar **Abrir solo para editar** para trabajar sin modelos de IA; la preparación completa sigue disponible en el mismo diálogo. Si tienes modelos guardados, usa **Abrir carpeta de modelos** para reutilizarlos y pulsa **Volver a comprobar**.

**Reparar FFmpeg** valida la copia nueva antes de activarla y guarda la anterior como respaldo. **Verificar modelo** comprueba los archivos de Whisper o PP-HumanSeg con sus huellas locales sin descargar datos.

El inventario de **Componentes y dependencias** usa un catálogo común y muestra el estado (Pendiente, Incompleto, Detectado por tamaño, Verificado, Dañado o En uso), la ubicación local o vinculada, la categoría, la versión o revisión, la licencia registrada, el espacio requerido, las capacidades, las acciones disponibles y la fecha de la última prueba. Las reparaciones comprueban el espacio libre, bloquean operaciones concurrentes sobre el mismo componente, preparan y verifican un conjunto aparte antes de activarlo y conservan el conjunto anterior hasta confirmar. Nunca escriben en una carpeta de modelos vinculada.

Para las funciones de IA, prepara el entorno y descarga **Whisper Small** para transcripción o **PP-HumanSeg** para quitar fondos desde el mismo panel. **Whisper Base** también se puede elegir al transcribir o alinear. Después de preparar los componentes, el editor procesa los archivos sin conexión. Si abriste solo para editar, las acciones de IA muestran qué falta y permiten abrir **Componentes y dependencias** para descargar solo lo necesario; al terminar satisfactoriamente, la acción solicitada continúa.

En **Más → Espacio y mantenimiento…** puedes revisar el inventario local por categoría, ruta, tamaño, última modificación y motivo de protección. Liberar espacio solo afecta elementos regenerables seleccionados; protege proyectos, medios derivados, fondos referenciables, recuperaciones, biblioteca y modelos compartidos. Los modelos locales requieren selección independiente y muestran el coste de reinstalación.

En **Más → Diagnóstico y soporte…** puedes revisar sistema, versiones, espacio, memoria, FFmpeg, Quick Sync, motor de IA y modelos, junto con errores recientes y acciones de reparación. La prueba ampliada de voz, alineación, fondo y exportación solo usa las muestras que elijas; si faltan, indica «Sin probar». El informe se previsualiza, copia o guarda en un archivo local sin envío automático y oculta rutas personales. El registro rotativo de arranque y trabajos se guarda en `.cache/logs`, y **Restablecer preferencias…** pide confirmación y crea antes una copia verificada en `.cache/preferences-backups`.

Para llevar modelos o preferencias a otro equipo sin internet, abre **Componentes y dependencias → Traslado sin internet…** o **Más → Traslado sin internet…**. Los modelos se exportan e importan como una carpeta verificada contra el catálogo local; las preferencias portables van en un JSON aparte que excluye rutas personales, recientes y ajustes de hardware. También puedes usar `python -m scripts.maintenance` con las acciones `exportar-modelos`, `importar-modelos`, `exportar-preferencias` e `importar-preferencias`.

**Más → Actualización local…** revisa un paquete antes de aplicarlo: muestra versión anterior y nueva, cambios, espacio y plan de recuperación, conserva la versión y configuración anteriores y restaura automáticamente si falla la activación o la verificación. Las copias portable e instalada mantienen rutas de datos y respaldos separadas. [Guía de traslado y actualización local](docs/traslado-actualizacion.md).

## Edición básica

1. Importa o arrastra archivos. El primer video inicia el montaje. Usa **Añadir a pista de video** para incorporar más clips, o **Reemplazar clip** para cambiar el seleccionado.
2. Selecciona un clip en la línea de tiempo y ajusta su recorte o volumen en **Lienzo**. Sitúa el cabezal donde quieras cortar y pulsa **Dividir** (`Ctrl+B`). En la misma barra puedes duplicar clips, moverlos antes o después y quitarlos.
3. En **Editar subtítulos**, importa SRT, VTT o ASS. Para TXT o texto pegado, ingresa sus tiempos manualmente o alinéalo con la voz en **Herramientas de IA**. Usa **Por palabra** para mostrar una palabra a la vez o **Resaltado** para mantener la frase visible. La importación de ASS conserva texto y tiempos y aplica el estilo del editor. Puedes guardar SRT, VTT y ASS.
4. En el monitor, **Reproducir original** abre el archivo del clip seleccionado. **Reproducir edición** reproduce el montaje y genera la vista previa cuando se modifica.
5. Pulsa **Exportar MP4**. Revisa la duración, resolución, audio activo y subtítulos de la edición. Pulsa **Elegir archivo…** y confirma el nombre y la carpeta en el resumen con **Exportar MP4**. El MP4 usa la edición actual. Ante una cancelación o fallo, se descarta el archivo parcial.
6. En **Proyecto**, guarda, abre o recupera una copia automática. Usa `Ctrl+Z` y `Ctrl+Y` para deshacer y rehacer. Si moviste un medio, selecciona su nueva ubicación cuando el editor te lo pida. Un `.mvs` contiene la edición y referencias a los medios, que deben acompañarlo al cambiar de computador.

Selecciona un clip y abre **Imagen y transición** en el inspector. La transición mezcla la imagen y el audio del clip con el siguiente. El solapamiento reduce la duración del montaje y mantiene los tiempos guardados de las demás pistas.

En **Lienzo**, usa **Codificador MP4** para elegir **CPU** o **Intel Quick Sync**. El editor prueba Quick Sync con la resolución y los FPS de la exportación y usa CPU si el dispositivo o la codificación fallan. La barra de estado indica cuál se usó. Los proyectos guardados pueden exportarse en otro equipo con su configuración local.

Junto a **Exportar MP4**, abre **Perfiles de exportación** para elegir **Vertical 1080p (9:16)** u **Horizontal 1080p (16:9)**. Para reutilizar tus propios ajustes, cambia el formato, la resolución, los FPS y el codificador en **Lienzo** y elige **Guardar configuración actual…**. El perfil queda disponible para otros proyectos de la misma instalación o portable.

Pulsa **Mover subtítulos** en el monitor. Se pausa un fotograma con texto y puedes arrastrar el subtítulo hacia arriba o abajo. Al soltar, la altura se aplica a toda la pista de subtítulos, incluida la previsualización, el MP4 y ASS. Usa **Volver al video** para salir y **Ctrl+Z** para deshacer. También puedes ajustar el porcentaje en **Editar subtítulos → Altura desde abajo**.

Para quitar un elemento, selecciona su bloque en la línea de tiempo y pulsa **Quitar** en la barra superior. El texto del botón indica qué elemento seleccionaste.

Usa **Recortar…** en la línea de tiempo. Selecciona un bloque, marca el punto en la regla y elige **Recortar antes del cabezal** o **Recortar después del cabezal**. Para recortar todas las pistas a la vez, usa las acciones de **Todas las pistas**. Al recortar antes del cabezal en todas las pistas, ese punto pasa a ser el inicio del montaje. Usa **Ctrl+Z** para deshacer.

Pulsa **+** o **−** para cambiar el zoom alrededor del cabezal. También puedes acercarte al puntero con **Ctrl + rueda**. Usa la barra horizontal para recorrer el tramo ampliado y pulsa **Todo** para ver el montaje completo.

Para acortar un video o audio, toma el borde izquierdo o derecho del bloque y arrástralo hacia dentro. Al recortar video, los clips de la pista principal se acomodan uno tras otro. Arrastra el centro de un bloque de audio, capa, subtítulo o texto para moverlo. Con **Ajustar** activo, la guía turquesa marca la coincidencia con el cabezal o el borde de otro bloque. Mantén **Mayús** durante el arrastre para omitir el ajuste. Pulsa **Esc** para cancelar el gesto en curso.

Mantén **Ctrl** al hacer clic en varios bloques. Arrastra uno de ellos para mover audio, capas, textos y subtítulos juntos. En **Video principal**, selecciona solo clips consecutivos y arrástralos hasta el corte donde quieras colocarlos. **Supr** quita el grupo y **Ctrl+Z** deshace el movimiento o la eliminación.

Usa **Títulos y precios** para añadir textos al lienzo. Cada texto tiene su intervalo, posición, tamaño y color. Las capas, la pista de audio, los títulos y los subtítulos usan tiempos relativos al inicio del montaje.

En **Títulos y precios**, elige una plantilla de oferta, presentación o antes y después y pulsa **Añadir plantilla**. Ajusta sus textos, tiempos y colores en la tabla. **Guardar como plantilla** crea un archivo `.mvst` con los textos. Al abrirlo en otro montaje, los tiempos se ajustan a la duración del nuevo video.

## Editar superposiciones

1. Selecciona un video, una imagen o un meme y pulsa **Añadir superposición**. Repite la acción para apilar más capas. Cada una aparece en su propia fila de la línea de tiempo.
2. En **Superposición**, selecciona una capa y ajusta su tiempo, posición, tamaño, opacidad, chroma key y volumen. Usa **Atrás** y **Adelante** para cambiar su posición en la pila.
3. Pulsa **Editar sobre el video**. Arrastra una capa o un texto para moverlo y usa la esquina inferior derecha para cambiar su tamaño. Haz doble clic en un texto para cambiar su contenido. Las flechas ajustan su posición y **Márgenes** muestra una referencia del 10 %. Usa `Ctrl+D` para duplicar la selección y `Ctrl+Z` para deshacer.

Para un clip grabado con fondo verde, ponlo como superposición y activa **Superposición → Eliminar fondo verde** en esa capa. El video de fondo puede ir en **Video principal**. Para usar una imagen de fondo, deja un video base que marque la duración y coloca la imagen como capa debajo del clip verde. Pulsa **Reproducir edición** para revisar el resultado.

## Biblioteca de memes

Selecciona un video, una imagen o un recorte transparente en **Medios**, abre **Biblioteca de memes** y pulsa **Guardar medio seleccionado**. Puedes asignar nombre, categoría y etiquetas, ver la miniatura y buscarlo desde otro proyecto. **Añadir al proyecto** coloca el elemento como superposición cuando hay un video principal. El archivo queda disponible para los proyectos que lo usan aunque retires su ficha de la biblioteca.

Marca **Quitar fondo verde al añadir** al guardar o editar un meme con croma. Al añadirlo a un proyecto se quitará el verde de esa capa. Con clic derecho elige **Añadir quitando el verde** o **Añadir conservando el fondo** para ese uso.

## IA local y línea de tiempo

**Asistente local** permite proponer y confirmar ediciones mediante instrucciones en español. En **Motor y modelos**, puedes reutilizar Ollama o preparar una copia portable y elegir Qwen3 4B u 8B. Los modelos de voz se administran en **Componentes y dependencias**. [Guía del asistente local](docs/asistente-local.md).

- **Generar subtítulos automáticos** permite elegir el video principal, una pista de audio o la mezcla completa. Para subtitular solo la voz, haz clic derecho en su bloque de audio y elige **Generar subtítulos de esta pista**. Se conservan los recortes y tiempos de esa pista. Puedes elegir el idioma o detectarlo automáticamente.
- **Alinear transcripción** asigna tiempos a las palabras originales de un texto pegado o importado como TXT. El montaje puede durar hasta 29,5 segundos. Revisa el aviso si la transcripción difiere de la voz reconocida.
- **Quitar fondo de una persona** procesa el video seleccionado. Añade el resultado como superposición y conserva el audio. Usa **Guardar video transparente** para exportar ese medio a WebM con alfa.
- **Añadir como audio** copia la referencia de sonido del medio seleccionado a la pista de audio. Ajusta el recorte, la aparición, el volumen y los fundidos en **Audio**. Arrastra el audio o la superposición en la línea de tiempo para moverlos.
- Si un video o audio contiene varios flujos, el inspector muestra **Flujo de audio** en **Lienzo**, **Superposición** o **Audio**. La elección se aplica a todas las referencias del medio en el proyecto, se usa al previsualizar y exportar, y se guarda en el `.mvs` (versión `35`).

## Pruebas de desarrollo

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
$env:MVS_TEST_UI = '1'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Las pruebas multimedia necesitan FFmpeg y FFprobe. Para conservar el detalle de errores de inicio, ejecuta el módulo con `python.exe`. El alcance y los resultados de esta sesión están en [PROJECT_STATE.md](PROJECT_STATE.md).

Para probar IA, ejecuta `tests/prepare_ai_fixtures.ps1` en Windows con una voz en español instalada. El script genera un audio local de prueba y descarga un retrato de Eileen Collins de dominio público. Con los modelos disponibles, define `MVS_TEST_AI=1` y ejecuta la suite. Puedes usar `MVS_TEST_FIXTURES` para señalar otra ubicación de esos archivos. [Retrato NASA en scikit-image](https://scikit-image.org/docs/0.21.x/api/skimage.data.html#skimage.data.astronaut).
