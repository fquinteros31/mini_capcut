# Cambios

## 0.14.1 · Ajuste del monitor

- Se eliminó el botón **Pantalla completa** del monitor por fallos de funcionamiento.
- Los botones de reproducción ahora se llaman **Play original** y **Play edición** y están encima del monitor.
- El tiempo y los controles secundarios permanecen debajo del monitor; en modo foto los saltos de ±5 s siguen disponibles.
- Se actualizaron la ayuda, el README, el manual y la guía del asistente.

## 0.14.0 · Portable e instalador

- Edición sobre el video con subtítulos, títulos, varias superposiciones, chroma, opacidad, movimiento, efectos por clip, transiciones y perfiles de marca con plantillas.
- Audio ampliado con varias pistas, mezclador, medidor de niveles, normalización, reducción de ruido, atenuación con voz, eliminación de silencios, separación de audio, exportación WAV y selector de flujos de audio por medio en proyectos de formato 35.
- Exportación MP4 con perfiles para redes, tamaño personalizado, calidad o bitrate, revisión previa, respaldo CPU ante fallos de Quick Sync, lotes con perfiles y reintento de fallidos.
- Subtítulos con búsqueda y reemplazo, división y unión de filas, escucha por tramo, revisión de legibilidad, estilos personalizados, importación y exportación SRT, VTT y ASS, alineación y transcripción por pista.
- IA local con Whisper Small, Base, Tiny y Medium, PP-HumanSeg, recortes persistentes, caché separada por flujo de audio y asistente local opcional con Ollama.
- Mantenimiento y distribución: catálogo y reparación de componentes, diagnóstico y soporte, espacio y mantenimiento seguro, traslado sin internet de modelos y preferencias, actualización local recuperable y limpieza expresa de paquetes anteriores.

## 0.14.0-prueba.1 · Portable de prueba

- El editor de subtítulos incorpora búsqueda y reemplazo, división y unión de filas, escucha por tramo y revisión de legibilidad. Permite guardar SRT, VTT y ASS.
- La línea de tiempo incorpora marcadores, miniaturas y recorte de tramos con cierre del hueco. Reemplazar un clip conserva sus ajustes y dividir audio dentro de un fundido conserva su nivel.
- La revisión previa detecta medios ilegibles antes de exportar un MP4 o un lote. La escucha abre los medios del tramo elegido y el editor descarta resultados de trabajos cancelados o de un proyecto anterior.
- Se mejoraron la recuperación automática, la revisión de fichas de memes y la conservación de recortes con transparencia. El editor abre proyectos de las versiones 1 a 13 y usa la versión mínima necesaria al guardar.

## 0.13.0 · Desarrollo

- **Editar sobre el video** permite seleccionar, mover, redimensionar y modificar textos en el monitor. Añade guías de centrado, márgenes de referencia y ajuste con flechas.
- El panel contextual muestra controles del texto o subtítulo elegido. Doble clic abre la edición desde la pista y **Ctrl+D** duplica el video, la capa o el texto seleccionado.
- Los subtítulos automáticos y la alineación permiten usar el audio del video principal, una pista independiente o la mezcla completa. El menú del bloque de audio permite elegir directamente su pista.

## 0.12.5 · Desarrollo

- La línea de tiempo muestra la selección y la causa de los bloqueos. Las pistas de audio muestran el volumen y los estados de silencio y bloqueo. **Recortar** usa el cabezal como referencia.
- El monitor distingue **Original**, **Edición actual** y **Vista previa pendiente de actualizar**. Los textos seleccionados tienen **Todo el video** junto al monitor y la edición de subtítulos indica el alcance de la altura.
- El resumen de exportación muestra el nombre y la carpeta del MP4 antes de confirmarlo. La biblioteca usa las mismas acciones para añadir memes conservando el fondo o quitando el verde.

## 0.12.4 · Desarrollo

- **Exportar MP4** muestra la duración, resolución, codificador, audio activo y subtítulos de la edición antes de elegir el archivo.
- La biblioteca de memes recuerda **Eliminar fondo verde al superponer** por elemento. Su menú permite elegir entre aplicar el recorte verde o conservar el fondo en cada uso.

## 0.12.3 · Desarrollo

- Arrastra una selección para mover juntos clips de audio, capas, textos y subtítulos conservando sus distancias. La guía muestra el destino y el editor protege las pistas bloqueadas y los clips que ocupan el destino.
- Arrastra clips consecutivos de **Video principal** para cambiar su orden en grupo. Ambos movimientos se pueden deshacer en un solo paso.

## 0.12.2 · Desarrollo

- **Ctrl + clic** selecciona varios bloques de la línea de tiempo. **Supr** o el menú contextual quitan la selección en una sola acción que se puede deshacer.
- El editor protege las pistas de audio bloqueadas y conserva al menos un clip en Video principal.

## 0.12.1 · Desarrollo

- Una pista de audio admite varios clips. Arrastra a una fila existente o selecciónala desde el menú de **Medios**.
- Si la posición está ocupada, el arrastre busca el siguiente espacio libre. Los clips se pueden dividir, recortar y quitar por separado. El volumen, silencio y bloqueo se aplican a la pista entera.
- El formato 8 conserva los clips que comparten pista. Los proyectos anteriores siguen abriendo.

## 0.12.0 · Desarrollo

- Se pueden añadir pistas independientes de voz y música con volumen, fundidos, onda, silencio, bloqueo y nombre por pista.
- El menú de un medio ofrece añadir una pista de audio nueva o reemplazar una existente. Arrastrar audio crea otra pista.
- Títulos y precios incluye cinco diseños adicionales por título y las plantillas Nombre y cargo, Anuncio breve y Portada editorial.
- Se leen los proyectos anteriores. El formato 7 guarda las pistas adicionales y los diseños de título.

## 0.11.6 · Desarrollo

- En **Medios**, el clic derecho ofrece los destinos compatibles para video, imágenes y audio.
- Al arrastrar un medio, la línea de tiempo resalta su destino. El video se inserta entre clips. Las capas y el audio comienzan en el punto elegido. La línea de tiempo se desplaza al acercarse al borde durante el arrastre.

## 0.11.5 · Desarrollo

- **Proyecto → Exportar por lotes** procesa varios proyectos guardados y conserva los ajustes de cada montaje.
- El lote elige nombres disponibles, muestra los errores por proyecto y permite cancelar o reintentar los pendientes. Los MP4 ya exportados se conservan.

## 0.11.4 · Desarrollo

- La preparación inicial y el administrador de componentes permiten vincular una carpeta con modelos existentes de otra instalación o portable. La inferencia valida las huellas y reutiliza los archivos sin copiarlos.
- El ZIP portable, el ZIP de código fuente y el instalador incluyen la versión en su nombre.

## 0.11.3 · Desarrollo

- El clic derecho sobre un bloque muestra las acciones de su pista. Supr quita el bloque seleccionado cuando la línea de tiempo tiene el foco.
- Los textos se pueden extender o acortar arrastrando sus bordes. **Todo el video** ajusta el texto seleccionado a la duración del montaje desde la línea de tiempo o el editor de títulos.

## 0.11.2 · Desarrollo

- Lienzo, Superposición y Audio tienen desplazamiento independiente. Los campos conservan su altura y los botones inferiores siguen accesibles en ventanas bajas.
- El espacio de trabajo permite desplazarse cuando la ventana es pequeña. El modo de video a pantalla completa se puede cerrar con Esc.

## 0.11.1 · Desarrollo

- El campo admite borradores antes de activar el asistente y explica cuándo se puede enviar una instrucción.
- El botón de Ollama consulta el paquete oficial y pide confirmación en un paso. La descarga para Windows queda a mano.
- La guía breve del editor se incorpora al contexto del modelo. El esquema distingue un plan ejecutable de una respuesta de ayuda.

## 0.11.0 · Desarrollo

- Asistente local opcional con instrucciones en español, planes validados, fotograma del borrador y confirmación de cambios.
- Gestión de Ollama portable y de Qwen3 4B y 8B con detección, comprobación y descargas solicitadas desde la aplicación.
- Whisper Tiny y Medium opcionales junto con Base y Small en los controles independientes de voz.

## 0.10.0 · Desarrollo

- **Mover subtítulos** permite arrastrar el texto hacia arriba o abajo en un fotograma pausado. La altura se guarda en el proyecto y se usa en el MP4 y ASS.
- **Perfiles de exportación** incluye ajustes vertical y horizontal a 1080p y permite guardar formato, resolución, FPS y codificador para reutilizarlos.

## 0.9.0 · Desarrollo

- Zoom en la línea de tiempo con **+**, **−** y **Todo**, desplazamiento horizontal y zoom alrededor del puntero con **Ctrl + rueda**.
- Recorte al arrastrar los bordes del video y del audio. El marco de previsualización sigue el gesto y cada recorte se puede deshacer.
- Arrastre de audio, capas, subtítulos y textos con ajuste a los bordes de otros bloques y al cabezal. **Mayús** permite mover libremente.

## 0.8.0 · Desarrollo

- **Reproducir original** y **Reproducir edición** en el monitor. La edición genera la vista previa automáticamente cuando hace falta.
- Pantalla inicial para instalar los componentes pendientes antes de entrar al editor.
- Recortes a izquierda y derecha del cabezal para un bloque o todas las pistas. El proyecto guarda el inicio en el archivo de una capa recortada.

## 0.7.0 · Desarrollo

- Whisper Small multilingüe como modelo predeterminado para reconocer y alinear voz. Base se puede elegir en el mismo diálogo.
- Altura vertical de subtítulos en la previsualización, el MP4 y ASS. Los proyectos con altura personalizada se guardan en el formato `5`.
- Botón **Quitar** en la línea de tiempo para el clip, capa, audio, subtítulo o texto seleccionado.

## 0.6.0 · Desarrollo

- Intel Quick Sync como opción de codificación H.264 para exportar MP4. La elección se guarda en este equipo.
- Prueba del codificador con la resolución y los FPS elegidos, y cambio a CPU si Quick Sync no puede completar la exportación.

## 0.5.1 · Desarrollo

- Reparación de FFmpeg y FFprobe desde el editor, con validación de descarga, respaldo y recuperación si falla la activación.
- Resultados separados para FFmpeg, el entorno de IA y la integridad de cada modelo.
- Verificación de modelos sin conexión y reparación de sus archivos desde el mismo panel.

## 0.5.0 · Desarrollo

- Brillo, contraste y saturación por clip. Fundidos y barridos entre clips con mezcla gradual del audio.
- Formato de proyecto `4` para ajustes de imagen y transiciones. Apertura de proyectos en las versiones `1` a `3`.
- Instalador por usuario y ZIP portable para Windows x64 con el motor de IA y avisos de terceros. FFmpeg y los modelos se preparan desde el editor.

## 0.4.0 · Desarrollo

- Capas simultáneas de video e imagen con orden, opacidad, volumen y tiempos independientes.
- Selección, movimiento y redimensionamiento de capas directamente en el monitor.
- Plantillas de texto para ofertas, presentaciones y videos de antes y después. Guardado e importación de formatos reutilizables `.mvst`.
- Perfil de proyecto `3` para apilamiento y opacidad. Apertura de las versiones `1` y `2`.

## 0.3.0 · Desarrollo

- Pista de video con varios clips y controles de selección, recorte, división, duplicado, reordenamiento y eliminación.
- Unión de clips con distintas resoluciones y frecuencias. Los clips mudos mantienen su intervalo en el video y en el audio de voz.
- Títulos, precios y llamadas a la acción con posición, intervalo, tamaño y color editables.
- Biblioteca local de memes con búsqueda, miniaturas y reutilización de videos transparentes con audio.
- Formato de proyecto `2` para secuencias y textos. Apertura de proyectos guardados en la versión anterior.

## 0.2.0 · Desarrollo

- Reconocimiento local con Whisper base y tiempos por palabra. Alineación forzada de texto manual con aviso de discrepancia y estilo de palabra activa resaltada.
- Segmentación de personas en CPU, caché de recortes y exportación WebM con alfa y audio conservado.
- Instalación y verificación del entorno de IA y descarga individual de modelos con huellas fijadas.
- Proyectos `.mvs` con recientes, guardado automático, recuperación de medios movidos, deshacer y rehacer.
- Línea de tiempo con arrastre de la superposición y del audio adicional. Recorte, volumen y fundidos de la pista de audio.

## 0.1.0 · Desarrollo

- Aplicación PySide6 de escritorio en español.
- Importación múltiple y por arrastre, monitor, recorte, escala de lienzo y control de volumen.
- Una superposición de video o imagen, controles de posición y tiempo, y fondo verde configurable como activado o desactivado.
- Edición manual de subtítulos, tiempos por palabra e intercambio SRT, VTT y ASS.
- Previsualización renderizada y exportación local a MP4 con progreso y cancelación.
- Administrador básico para seleccionar, instalar y verificar FFmpeg y FFprobe.
