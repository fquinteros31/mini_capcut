# Plan técnico de Mi Video Studio

## Fase 0

El equipo informa Windows x64, compilación NT 26300 (registro 26H2), Intel Core i5-1135G7, 8 procesadores lógicos, 15,7 GiB de RAM, 23,2 GiB libres e Iris Xe con controlador 32.0.101.7085. WMI denegó el acceso. Registro y API de Windows sirvieron para el inventario. CUDA queda fuera de la configuración inicial. La presencia de controladores Intel permite evaluar Quick Sync después de una prueba real de codificación.

Python 3.12 es la base de desarrollo. PySide6 6.8 ofrece widgets nativos, arrastrar y soltar y Qt Multimedia. FFprobe inspecciona archivos y FFmpeg compone subtítulos, capas y audio en un proceso separado. Previsualización de la edición y exportación comparten la misma composición. Remotion y HyperFrames añaden una cadena web. Se reservan para reevaluar animaciones que excedan ASS o los filtros disponibles. El toolkit Cecil-IA se evaluó para diagnóstico de desarrollo, y el editor invoca FFmpeg directamente para gestionar composición, progreso y cancelación.

## Orden de implementación y aceptación

| Hito | Verificación |
| --- | --- |
| 1. Base multimedia | Importar un video real por selección o arrastre, reproducir y buscar, recortar, componer una capa y exportar H.264/AAC. FFprobe confirma dimensión, duración y pistas. El original conserva su hash. |
| 1. Subtítulos manuales | Abrir SRT/VTT/ASS, introducir texto con tiempos, editar, guardar subtítulos y confirmar que aparecen en la composición. El render usa el texto entregado por el usuario. |
| 1. IA de voz | Faster Whisper en CPU INT8 con modelo multilingüe instalado localmente. Validar español con audio real, palabras temporizadas y cancelación. Evaluar alineación forzada y medir discrepancias con texto manual. |
| 1. Superposición y fondo | Verificar mezcla y posición de la capa. Evaluar PP-HumanSeg ONNX en CPU con clips reales, caché y bordes. Confirmar transparencia exportada en un lector compatible. |
| 2. Editor | Modelo JSON versionado, guardado atómico, pistas, edición no destructiva, historial y recuperación de medios movidos. |
| 3. Funciones avanzadas | Comparar efectos y estilos en el render, validar plantillas y pruebas de rendimiento. |
| 4. Distribución | PyInstaller `onedir`, NSIS por usuario, ZIP portable, motor de IA separado y descarga de modelos. Probar ambos paquetes en Windows limpio y sin red tras preparar componentes. |
| 5. Optimización | Medir CPU, memoria, latencia y estabilidad en clips largos y verificar actualizaciones y recuperación. |

## Instalación y componentes

El desarrollo usa un entorno virtual local. El editor busca FFmpeg y FFprobe juntos en una carpeta seleccionada, en `.components/ffmpeg/bin`, junto al ejecutable distribuido o en el PATH. El administrador básico prueba decodificación, codificación y filtros. La distribución deberá preservar el estado en datos del usuario y descargar componentes verificados a un área de preparación antes de activarlos. Los workers opcionales de IA tendrán un runtime externo versionado. Las inferencias cargarán pesos locales y las descargas requerirán acciones explícitas desde la interfaz.

La reparación administrada conserva el directorio activo mientras descarga, verifica el SHA-256 y prueba la copia temporal. Un bloqueo de Windows evita reparaciones simultáneas sobre el mismo perfil. Al activar la copia validada se conserva el directorio anterior en `ffmpeg-respaldo`. El editor puede usar ese respaldo si una interrupción deja la ruta activa vacía. La verificación de los archivos de cada modelo reutiliza sus huellas locales.

## Implementación de voz y segmentación

El editor lanza un Python externo con `requirements-ai.txt` en `.components/ai`. Cada trabajo usa un directorio temporal con solicitud, progreso, señal de cancelación y resultado. FFmpeg decodifica el audio a PCM mono de 16 kHz. Faster Whisper recibe el audio en memoria y funciona en CPU INT8. La alineación usa `Whisper.align` vía Faster Whisper y compara el texto con un reconocimiento independiente para advertir discrepancias. El límite de 29,5 segundos conserva un margen dentro de la ventana de Whisper. Los estilos ASS reutilizan los tiempos existentes.

`models.py` declara los pesos multilingües de Whisper Small y Base de Systran. La interfaz usa Small por defecto y pasa al proceso local la ruta de los archivos del modelo elegido después de validar sus huellas. La altura de los subtítulos se guarda en el proyecto y se resuelve como margen vertical ASS para la previsualización y la exportación.

PP-HumanSeg procesa fotogramas en ONNX Runtime CPU. El tamaño interno de entrada es 192 × 192. Los modos varían resolución de salida, límite de cuadros y calidad de codificación. El recorte conserva alfa en WebM VP9 e incorpora el audio original en Opus. La caché usa SHA-256 del video, revisión del modelo y parámetros de render. Al componer WebM transparente, FFmpeg selecciona un decodificador que expone el alfa.

El proyecto JSON referencia los archivos externos y guarda el estado de la composición. El cargador vuelve a inspeccionar los medios y puede solicitar ubicaciones nuevas. Las copias automáticas se escriben por separado mediante reemplazo atómico. [Formato `.mvs`](docs/project-format.md).

El corte al cabezal modifica intervalos en el proyecto. El corte de todas las pistas recorta video, audio, superposiciones, textos y palabras temporizadas. Al quitar la parte izquierda, el intervalo conservado empieza en cero. Un corte en medio de una transición conserva el clip del lado que permanece. Si el recorte acorta otra transición cercana y desplaza el montaje, el editor avisa antes de aplicar el cambio.

El monitor distingue el medio en reproducción y el archivo temporal de la edición. Los cambios invalidan la vista previa y **Reproducir edición** la regenera. La exportación toma una copia de la edición actual. La preparación inicial usa los instaladores de componentes existentes y un trabajo en segundo plano para completar las descargas pendientes.

El montaje normaliza cada entrada al lienzo y FPS de salida y aplica los ajustes de imagen con `eq`. Los límites y solapamientos se redondean a la rejilla de fotogramas. Usa `concat` en cortes directos y `xfade` con `acrossfade` en transiciones. El audio principal se mezcla internamente a 48 kHz estéreo con silencios explícitos para clips sin audio. La extracción para Whisper reutiliza esa pista y la convierte a PCM mono de 16 kHz. Los textos y subtítulos se dibujan con libass después de unir los clips. [Filtros de FFmpeg](https://ffmpeg.org/ffmpeg-filters.html#xfade).

Quick Sync usa `h264_qsv` con formato NV12 después de componer los fotogramas. Un clip sintético comprueba la resolución y los FPS solicitados. Si la prueba falla o falla el render con Quick Sync, la exportación usa `libx264`. Cada intento escribe en un archivo temporal. La comprobación final de resolución, duración y pistas precede a la publicación. La preferencia de codificador reside en la configuración del equipo y la previsualización usa CPU. [Codificadores QSV de FFmpeg](https://ffmpeg.org/ffmpeg-codecs.html#QSV-Encoders).

La biblioteca guarda copias byte por byte, identificadas por SHA-256, junto con fichas JSON y miniaturas PNG. Los proyectos referencian la copia persistente. Editar o quitar una ficha conserva el recurso para los montajes que lo usan.

La pila de superposiciones usa los filtros `overlay` de FFmpeg y aplica la opacidad al alfa existente, incluido el de WebM y chroma key. El monitor de capas busca un fotograma acotado y comparte con la exportación el cálculo de tamaño y posición. El trabajo se cancela cuando un cambio vuelve obsoleta la solicitud. [FFmpeg overlay](https://ffmpeg.org/ffmpeg-filters.html#overlay).

## Compilación de Windows

Con los entornos de desarrollo y de IA preparados, ejecuta `scripts/setup_build_tools.ps1` y `scripts/build.ps1`. Usa el directorio que devuelve el segundo script como parámetro `-Bundle` de `scripts/build_installer.ps1` y `scripts/build_portable.ps1`. El instalador y los ZIP de portable y código fuente se escriben en `dist` con la versión de `version.txt` en su nombre. Para regenerar los manuales, ejecuta `packaging/build_manuals.py` con un Python que tenga ReportLab.

`scripts/verify_distribution.ps1` prueba los paquetes con rutas con espacios, un perfil aislado y sin Python en el PATH del proceso. Reutiliza FFmpeg, los modelos locales y la muestra de voz de `.cache/ai-fixtures` para probar subtítulos y exportación. El modo de prueba inhibe los cambios en registro y accesos directos. Usa `-ExpectedVersion` para probar una versión concreta, `-PreviousInstaller` para comprobar una actualización y `-ExpectedEncoder h264_qsv` para exigir Quick Sync. Usa `-SharedModelsFolder` para probar modelos vinculados y `-FFmpegFolder` para seleccionar FFmpeg y FFprobe sin copiarlos al perfil de prueba.

Para publicar una versión, ejecuta la verificación completa después de generar los tres paquetes. Al terminar con éxito, el script conserva la versión verificada y elimina sus paquetes anteriores de `dist`. Mantiene los manuales y cualquier paquete posterior que todavía esté en preparación. Usa el instalador de la versión anterior con `-PreviousInstaller` durante esa misma verificación.

En el entorno de desarrollo, `scripts/setup.ps1` prepara PySide6 y `scripts/test.ps1 -Interface -IA` ejecuta la suite completa con las muestras de prueba disponibles. Desde la carpeta del código fuente, `.\.venv\Scripts\python.exe -m scripts.maintenance comprobar` comprueba FFmpeg, la IA y las huellas de ambos modelos. Cambia la acción a `reparar` y especifica `ffmpeg`, `ia`, `whisper` o `segmentacion` para recuperar ese componente.

`scripts/check_hardware.ps1` devuelve la edición de Windows, la CPU, el espacio en el volumen del proyecto y los controladores de video que Windows permite consultar. El parámetro `-ProbeVideo` comprueba en memoria los codificadores H.264 de CPU, Quick Sync, AMF y NVENC con un clip sintético y registra el error de cada prueba fallida.
