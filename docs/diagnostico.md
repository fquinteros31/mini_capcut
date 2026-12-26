# Diagnóstico de Mi Video Studio

| Qué ocurre | Cómo comprobarlo |
| --- | --- |
| Aparece Preparar Mi Video Studio al abrir | Revisa qué componentes figuran como pendientes. Pulsa **Instalar pendientes** o usa **Abrir carpeta de modelos** para reutilizar los que ya tengas. Pulsa **Volver a comprobar** después de copiarlos. Si FFmpeg y FFprobe están listos, **Abrir solo para editar** permite usar el editor sin modelos de IA y prepararlos después. |
| No aparecen las opciones de importar o exportar | Abre **Componentes y dependencias**. Instala FFmpeg o selecciona la carpeta con ambos ejecutables, `ffmpeg.exe` y `ffprobe.exe`. Pulsa **Verificar**. |
| Fallan los subtítulos al exportar | La verificación de FFmpeg debe indicar que el filtro ASS está disponible. Si usas tu propia compilación, instala una con `libass` o selecciona la distribución desde el editor. |
| La exportación que pedí con Quick Sync terminó en CPU | El editor prueba el codificador con el tamaño y los FPS elegidos. Abre **Lienzo** y revisa **Codificador MP4**. El resultado indica el codificador que produjo el archivo. |
| El editor pide un modelo al ejecutar IA | Pulsa **Abrir Componentes** en el aviso o abre **Componentes y dependencias** manualmente. Comprueba el entorno con **Verificar entorno**. En **Whisper Small**, **Whisper Base** o **PP-HumanSeg**, usa **Verificar modelo** para comprobar las huellas sin conexión. Usa **Descargar modelo** o **Reparar modelo** para recuperar los archivos faltantes o dañados; después de reparar, la acción de IA solicitada puede continuar. El diálogo de transcripción abre con Small seleccionado. |
| Falla una descarga | Comprueba la conexión y el espacio libre. Vuelve a intentar desde **Componentes y dependencias**. Los archivos descargados se comprueban antes de activarlos. |
| Necesito revisar el entorno o preparar un informe | Abre **Más → Diagnóstico y soporte…**. Comprueba sistema, versiones, espacio, memoria, FFmpeg, Quick Sync, motor de IA, modelos, errores recientes y acciones de reparación. Para probar voz, alineación, fondo o exportación, elige muestras autorizadas; sin muestra figura «Sin probar». Copia o guarda el informe localmente: no se envía solo y no incluye rutas personales. |
| Quiero revisar fallos de arranque o trabajos | El editor guarda un registro rotativo local en `.cache/logs/mi-video-studio.log` con fase, duración, resultado y detalle acotado. El informe de diagnóstico muestra los errores recientes saneados. |
| Necesito restablecer las preferencias | Usa **Restablecer preferencias…** en Diagnóstico y soporte. Primero pide confirmación, crea una copia verificada en `.cache/preferences-backups` y solo después deja la configuración vacía; si no se puede respaldar, no cambia nada. |
| Quiero llevar modelos o preferencias a otro equipo sin internet | Abre **Componentes y dependencias → Traslado sin internet…** o **Más → Traslado sin internet…**. Exporta e importa modelos y preferencias por separado; los paquetes se verifican contra el catálogo local o las claves portables permitidas. Las rutas personales, recientes y el codificador de hardware no se incluyen. |
| Falla o se interrumpe una actualización local | Abre **Más → Actualización local…** o usa `scripts.maintenance planificar-actualizacion` antes de aplicar. Un fallo antes de activar deja intacta la versión actual; un fallo posterior restaura archivos y configuración. Si el proceso se interrumpe, el siguiente arranque recupera la versión anterior. El respaldo queda en `.cache/updates/backups` dentro de los datos de la copia correspondiente. [Guía de traslado y actualización](traslado-actualizacion.md). |
| Falta espacio en disco | Abre **Más → Espacio y mantenimiento…** para revisar el inventario por categoría, ruta, tamaño, fecha y protección. La liberación solo permite elementos regenerables seleccionados; los proyectos, derivados, fondos referenciables, recuperaciones, biblioteca y modelos compartidos quedan protegidos. Los modelos locales requieren selección independiente y avisan del coste de reinstalación. |
| Hay un FFmpeg administrado que falla | En **Componentes y dependencias**, pulsa **Reparar FFmpeg**. El editor comprueba la huella, codifica y decodifica un video corto y prueba el filtro ASS antes de activar la copia nueva. Conserva la copia anterior en `components/ffmpeg-respaldo`. |
| Falla una copia de FFmpeg que instalaste por tu cuenta | Usa **Seleccionar carpeta** para elegir otra copia o instala la copia administrada desde el editor. El editor solo reemplaza su propia copia. |
| El portable no guarda la configuración | Extrae el ZIP completo a una carpeta escribible. Verifica que `portable.flag` esté al lado de `MiVideoStudio.exe`. Los componentes se guardan en `datos/components`. |
| Un proyecto indica que falta un medio | Selecciona su ubicación actual en el diálogo del editor. Los proyectos `.mvs` guardan referencias a los archivos de origen. |
| Se corta un título o un sonido después de añadir una transición | El solapamiento acorta la pista de video. Revisa el intervalo de cada elemento y la duración resultante en la línea de tiempo. |
| La alineación pide un video más breve | La alineación forzada admite hasta 29,5 segundos por montaje. Para una secuencia más larga, puedes generar la transcripción automáticamente y editarla. |

En la versión instalada, la ruta del componente interno es `%LOCALAPPDATA%\MiVideoStudio\components`. Guarda los proyectos y sus medios en carpetas propias.

El panel conserva los resultados de cada componente durante la sesión. Las reparaciones sucesivas guardan los respaldos anteriores en carpetas con nombres que empiezan por `ffmpeg-respaldo-`. Esos respaldos ocupan espacio extra. El inventario de **Componentes y dependencias** muestra estado (Pendiente, Incompleto, Detectado por tamaño, Verificado, Dañado o En uso), ubicación local o vinculada, categoría, versión o revisión, licencia registrada, espacio requerido, capacidades, acciones y última prueba con su fecha. Las reparaciones de modelos se preparan y verifican en una carpeta aparte, comprueban espacio libre y bloqueo concurrente, y conservan el conjunto anterior hasta confirmar sin escribir en una carpeta vinculada.

## Inventario de dependencias

| Componente | Versión o revisión | Entrega |
| --- | --- | --- |
| CPython x64 y PySide6 | 3.12.10 y 6.8.3 | Incluidos en el instalador y el portable. |
| FFmpeg y FFprobe | 9.1, compilación Gyan Essentials | Descarga desde el editor o selección manual de una carpeta compatible. |
| Faster Whisper, CTranslate2 y ONNX Runtime | 1.2.1, 4.6.0 y 1.23.2 | Incluidos en el motor de IA autónomo. |
| Whisper Small, Whisper Base, Whisper Tiny, Whisper Medium y PP-HumanSeg | Revisiones y huellas en `mi_video_studio/models.py` y el catálogo común | Descargas independientes que se usan localmente. Los modelos Whisper son multilingües. |
| PyInstaller y NSIS | 6.19.0 y 3.12 | Herramientas para construir en el entorno de desarrollo. |
| ReportLab | Disponible en el Python de documentación | Genera los dos PDF. |

Las dependencias directas de desarrollo y de IA están en los archivos `requirements*.txt`. Los paquetes de Windows contienen los avisos recopilados en `avisos`. [Licencias](../LICENSES.md).
