# PROYECTO MAESTRO — EDITOR DE VIDEOS LOCAL CON INTELIGENCIA ARTIFICIAL

## 1. Rol y objetivo del proyecto

Actúa como un ingeniero de software senior especializado en desarrollo de aplicaciones de escritorio, inteligencia artificial, procesamiento multimedia, diseño UX/UI y arquitectura de software.

Quiero desarrollar mi propio editor de videos, inspirado en CapCut, con una interfaz moderna, intuitiva, profesional y completamente funcional.

La aplicación estará orientada principalmente a:

- Videos publicitarios.
- Instagram Reels.
- TikTok.
- Facebook.
- Presentación de productos.
- Memes.
- Subtítulos dinámicos.
- Edición de contenido para redes sociales.

El objetivo principal es disponer de una aplicación independiente que funcione localmente, sin suscripciones, sin marcas de agua obligatorias, sin API de pago y sin necesidad de utilizar Codex, Google Antigravity u otro agente de inteligencia artificial después de su desarrollo.

El nombre provisional será **Mi Video Studio**, pero debe poder modificarse fácilmente.

Todo el desarrollo debe realizarse directamente en la carpeta local del proyecto.

## 2. Instrucciones generales de desarrollo

Antes de comenzar:

- Analiza los requisitos completos del proyecto.
- Analiza el hardware y el sistema operativo del computador.
- Identifica las herramientas, complementos y skills disponibles.
- Evalúa las tecnologías más apropiadas.
- Comprueba la compatibilidad entre dependencias.
- Revisa las licencias de las herramientas y modelos.
- Diseña una arquitectura modular y escalable.
- Divide el desarrollo en fases.
- Define pruebas y criterios de aceptación para cada funcionalidad.

No instales herramientas innecesarias.

No desarrolles desde cero funcionalidades que puedan resolverse correctamente mediante bibliotecas gratuitas existentes.

Utiliza los complementos y skills disponibles en el entorno de desarrollo cuando aporten valor, incluyendo Cecil-IA Labs FFmpeg, Remotion y HyperFrames, si están disponibles y resultan técnicamente adecuados.

Los complementos del agente deben utilizarse como apoyo durante el desarrollo, pero la aplicación final no debe depender de ellos.

No utilices servicios de pago sin autorización expresa.

Antes de modificar archivos existentes, analiza su funcionamiento y evita cambios que puedan afectar funcionalidades previamente comprobadas.

## 3. Tecnologías y herramientas

Evalúa y utiliza, según corresponda:

### Procesamiento multimedia

- FFmpeg.
- FFprobe.
- OpenCV.
- PyAV.

### Reconocimiento de voz y subtítulos

- Faster Whisper.
- WhisperX.
- CTranslate2.
- Modelos Whisper.
- Herramientas de alineación forzada.

### Eliminación de fondos

- Robust Video Matting.
- BackgroundRemover.
- ONNX Runtime.
- PyTorch.
- MediaPipe.
- Otros modelos gratuitos de segmentación de personas compatibles con procesamiento local.

### Animaciones y composición

- FFmpeg con filtros y subtítulos ASS.
- Remotion, si su licencia permite el uso previsto.
- HyperFrames, si resulta conveniente y su licencia es compatible.
- Alternativas gratuitas para animaciones y composición.

### Interfaz gráfica

- Python.
- PySide6.
- Qt Multimedia.
- Otras tecnologías si ofrecen ventajas justificadas.

### Distribución

- PyInstaller.
- Inno Setup.
- PowerShell.
- Herramientas de empaquetado y distribución para Windows.

No es obligatorio utilizar todas estas herramientas. Selecciona únicamente las necesarias para conseguir estabilidad, rendimiento, facilidad de mantenimiento y compatibilidad.

Prioriza herramientas gratuitas, maduras, eficientes y que puedan funcionar sin conexión a internet después de su instalación.

## 4. Diseño de la interfaz gráfica

Diseñar una interfaz profesional inspirada en los editores modernos de video, sin copiar elementos protegidos de otras aplicaciones.

Características:

- Modo oscuro.
- Diseño moderno y limpio.
- Interfaz inicialmente en español.
- Posibilidad de incorporar otros idiomas.
- Iconos intuitivos.
- Paneles ajustables.
- Botones claramente identificados.
- Ventanas de configuración.
- Mensajes de error comprensibles.
- Ayuda contextual.
- Atajos de teclado.
- Compatibilidad con diferentes tamaños de pantalla.

### Distribución principal

**Panel izquierdo:**

- Archivos multimedia.
- Subtítulos.
- Textos.
- Audio.
- Música.
- Memes.
- Eliminación de fondos.
- Transiciones.
- Efectos.
- Plantillas.
- Componentes y dependencias.

**Panel central:**

- Vista previa del video.
- Controles de reproducción.
- Pausa.
- Avance y retroceso.
- Visualización en pantalla completa.
- Ajuste del zoom.
- Cambio de relación de aspecto.

**Panel derecho:**

- Propiedades del elemento seleccionado.
- Posición.
- Tamaño.
- Rotación.
- Opacidad.
- Volumen.
- Colores.
- Animaciones.
- Configuraciones específicas.

**Panel inferior:**

- Línea de tiempo.
- Pistas de video.
- Pistas de audio.
- Pistas de subtítulos.
- Pistas de texto.
- Pistas de imágenes.
- Pistas de elementos superpuestos.

La línea de tiempo debe permitir seleccionar, mover, recortar, dividir y ajustar los elementos del proyecto.

La interfaz debe mantenerse operativa durante el procesamiento y la exportación de videos.

## 5. Edición básica de videos

Implementar las siguientes funciones progresivamente:

- Importar videos, imágenes y audios.
- Arrastrar y soltar archivos.
- Importar múltiples archivos simultáneamente.
- Reproducir videos.
- Recortar clips.
- Dividir clips.
- Unir videos.
- Duplicar elementos.
- Eliminar fragmentos.
- Ajustar velocidad.
- Cámara lenta.
- Acelerar videos.
- Invertir videos.
- Congelar fotogramas.
- Rotar videos.
- Voltear horizontal y verticalmente.
- Ajustar tamaño y posición.
- Recortar áreas de la imagen.
- Ajustar opacidad.
- Ajustar brillo, contraste y saturación.
- Agregar transiciones.
- Incorporar imágenes y logotipos.
- Añadir fondos de colores.
- Cambiar la relación de aspecto.
- Deshacer y rehacer acciones.

Compatibilidad con formatos multimedia habituales, según los códecs disponibles:

- MP4.
- MOV.
- MKV.
- AVI.
- WebM.
- MP3.
- WAV.
- AAC.
- PNG.
- JPG.
- WebP.

No modificar nunca los archivos originales.

## 6. Subtítulos automáticos mediante inteligencia artificial

Esta será una de las funcionalidades prioritarias.

Permitir importar un video con audio y generar subtítulos automáticamente mediante herramientas locales gratuitas.

### Reconocimiento de voz

- Detectar automáticamente el idioma.
- Permitir seleccionar manualmente el idioma.
- Compatibilidad con español latinoamericano y español de Chile.
- Reconocimiento de voz mediante Faster Whisper u otra herramienta equivalente.
- Generación de tiempos por segmento y por palabra.
- Selección del modelo según precisión y hardware.
- Procesamiento mediante CPU o GPU compatible.
- Posibilidad de cancelar el procesamiento.
- Mostrar el progreso de la transcripción.

### Transcripción manual

Permitir:

- Pegar una transcripción existente.
- Importar archivos TXT.
- Importar archivos SRT.
- Importar archivos VTT.
- Importar archivos ASS.
- Editar la transcripción antes de sincronizarla.
- Sincronizar una transcripción proporcionada por el usuario con el audio original.

Utilizar alineación forzada mediante WhisperX o una alternativa compatible cuando el usuario proporcione una transcripción.

No reemplazar innecesariamente el texto proporcionado por el usuario.

Detectar y advertir cuando la transcripción no coincida con el audio.

Permitir corregir manualmente los tiempos de las palabras.

Si ya existe un archivo de subtítulos correctamente sincronizado, permitir utilizarlo directamente sin volver a procesar el audio mediante inteligencia artificial.

### Estilos de subtítulos

Incluir estilos similares a los utilizados en videos profesionales para redes sociales:

- Subtítulos clásicos.
- Subtítulos publicitarios.
- Subtítulos minimalistas.
- Subtítulos palabra por palabra.
- Subtítulos tipo karaoke.
- Palabra pronunciada resaltada.
- Subtítulos con fondo.
- Subtítulos con contorno.
- Subtítulos con sombras.
- Subtítulos con animaciones.

Permitir personalizar:

- Tipografía.
- Tamaño.
- Color.
- Color de resaltado.
- Contorno.
- Grosor del contorno.
- Sombra.
- Fondo.
- Opacidad.
- Posición.
- Alineación.
- Espaciado.
- Mayúsculas y minúsculas.
- Número de palabras por línea.
- Número máximo de líneas.
- Animación de entrada y salida.

### Animaciones de subtítulos

Implementar progresivamente:

- Aparición suave.
- Desvanecimiento.
- Rebote.
- Zoom.
- Efecto máquina de escribir.
- Resaltado progresivo.
- Cambio de color de la palabra pronunciada.
- Movimiento vertical.
- Animaciones por palabra.

### Editor de subtítulos

Crear un panel donde se pueda:

- Visualizar toda la transcripción.
- Reproducir cada fragmento.
- Corregir palabras.
- Modificar tiempos.
- Dividir y unir segmentos.
- Buscar y reemplazar palabras.
- Cambiar estilos globalmente.
- Aplicar estilos a palabras específicas.
- Guardar plantillas personalizadas.
- Exportar subtítulos como SRT, VTT y ASS cuando corresponda.
- Incorporar permanentemente los subtítulos al video exportado.

Permitir guardar diccionarios personalizados con nombres de marcas, productos y palabras habituales para mejorar la corrección de futuras transcripciones.

Permitir previsualizar los diferentes estilos antes de aplicarlos.

No volver a transcribir el audio cuando el usuario solamente modifica el diseño, color, tamaño o animación de los subtítulos.

## 7. Eliminación de fondos mediante inteligencia artificial

Implementar una herramienta para eliminar automáticamente el fondo de videos donde aparezcan personas.

Utilizar Robust Video Matting u otra alternativa gratuita que ofrezca resultados satisfactorios y cuya licencia permita el uso previsto.

Permitir:

- Eliminar fondos sin pantalla verde.
- Eliminar fondos verdes mediante chroma key.
- Eliminar fondos de colores seleccionados.
- Mantener los movimientos originales.
- Mantener las expresiones faciales.
- Mantener el audio original.
- Mejorar el recorte de cabello.
- Suavizar bordes.
- Ajustar tolerancia.
- Reducir artefactos.
- Visualizar una comparación antes y después.
- Exportar videos con transparencia en formatos compatibles, como WebM con alfa.
- Exportar secuencias PNG transparentes cuando corresponda.
- Reemplazar fondos por imágenes o videos.
- Superponer personas sobre otros videos.

Incorporar diferentes modos de procesamiento:

- Rápido.
- Equilibrado.
- Alta calidad.

Advertir que los resultados pueden variar según la iluminación, el movimiento, la resolución y las características del video original.

Permitir corregir o ajustar el recorte cuando el resultado automático no sea adecuado.

Guardar temporalmente los resultados del procesamiento para evitar repetir el análisis mediante inteligencia artificial cuando solamente se cambia la posición o el tamaño de la persona.

## 8. Editor de memes y videos superpuestos

Crear una sección específica para elaborar memes destinados a redes sociales.

El flujo debe permitir:

1. Seleccionar un video principal.
2. Seleccionar el video del meme.
3. Eliminar automáticamente el fondo del meme si es necesario.
4. Superponer el meme sobre el video principal.
5. Ajustar su posición y tamaño.
6. Seleccionar el momento exacto en que aparece.
7. Ajustar su duración.
8. Configurar el volumen de ambos videos.
9. Agregar textos y subtítulos.
10. Exportar el resultado.

Permitir mover y redimensionar el meme directamente desde la vista previa.

Incorporar:

- Superposición de múltiples elementos.
- Ajustes de posición mediante coordenadas.
- Animaciones de entrada y salida.
- Ajuste de transparencia.
- Conservación del audio original del meme.
- Silenciamiento del audio de fondo.
- Reducción automática del volumen del video principal cuando habla el meme.
- Recorte de silencios.
- Reproducción en bucle.

### Biblioteca de memes

Crear una biblioteca local que permita:

- Guardar memes con el fondo eliminado.
- Reutilizar memes en otros proyectos.
- Crear categorías.
- Agregar nombres y etiquetas.
- Visualizar miniaturas.
- Buscar memes.
- Eliminar o modificar elementos.
- Importar y exportar la biblioteca.

Evitar volver a procesar mediante inteligencia artificial un meme que ya tenga el fondo eliminado.

## 9. Edición de audio

Permitir:

- Extraer audio de videos.
- Importar música.
- Añadir efectos de sonido.
- Ajustar volumen.
- Silenciar pistas.
- Recortar audio.
- Dividir y unir audio.
- Fundido de entrada y salida.
- Normalizar volumen.
- Reducir ruido mediante herramientas locales cuando sea posible.
- Reducir automáticamente la música cuando hay voz.
- Separar pistas de audio.
- Visualizar la forma de onda.

Incorporar posteriormente herramientas gratuitas de narración mediante inteligencia artificial local, siempre que ofrezcan resultados adecuados y sus licencias sean compatibles.

Evaluar herramientas de texto a voz que permitan generar narraciones en español.

No depender de API de voz de pago.

## 10. Textos y elementos publicitarios

Permitir:

- Agregar títulos.
- Agregar precios.
- Incorporar ofertas y descuentos.
- Agregar llamadas a la acción.
- Agregar logotipos.
- Incorporar imágenes de productos.
- Crear textos animados.
- Agregar formas gráficas.
- Agregar etiquetas y distintivos.
- Crear fondos personalizados.
- Incorporar transparencias.

Incluir plantillas editables para:

- Ofertas de productos.
- Descuentos.
- Promociones.
- Presentación de productos.
- Videos de antes y después.
- Videos informativos.
- Memes.
- Videos de ventas.
- Instagram Reels.

Permitir guardar plantillas de marca con tipografías, logotipos, colores y estilos personalizados.

Permitir crear distintos perfiles de marca para reutilizar configuraciones en diferentes negocios.

## 11. Exportación de videos

Permitir exportar videos en:

### Relaciones de aspecto

- 9:16.
- 16:9.
- 4:5.
- 1:1.
- 3:4.
- Resoluciones personalizadas.

### Resoluciones

- 480p.
- 720p.
- 1080p.
- 1440p.
- 4K.
- Resolución original.

### Configuraciones

- Selección de FPS.
- Selección de calidad.
- Selección de bitrate.
- Selección de códec compatible.
- Selección de carpeta de destino.
- Nombre personalizado del archivo.
- Estimación del tamaño del archivo.
- Barra de progreso.
- Cancelación de exportación.
- Aceleración gráfica cuando esté disponible.
- Procesamiento mediante CPU como alternativa.

Utilizar MP4 con H.264 y AAC como configuración predeterminada para redes sociales.

No incorporar marcas de agua obligatorias.

No presentar un reescalado como si fuera una mejora real de la resolución original.

Verificar que el video final incluya correctamente los textos, subtítulos, efectos y audios mostrados en la vista previa.

Incluir configuraciones preestablecidas para Instagram Reels, TikTok, Facebook y YouTube.

## 12. Gestión de proyectos

Implementar:

- Crear proyectos nuevos.
- Guardar proyectos.
- Abrir proyectos existentes.
- Guardado automático.
- Recuperación de proyectos después de errores.
- Duplicar proyectos.
- Renombrar proyectos.
- Eliminar proyectos con confirmación.
- Historial de proyectos recientes.
- Exportar proyectos.
- Importar proyectos.

Separar:

- Archivos originales.
- Proyectos.
- Modelos de inteligencia artificial.
- Configuraciones.
- Plantillas.
- Archivos temporales.
- Videos exportados.
- Registros de errores.

Permitir identificar y recuperar archivos multimedia que hayan sido movidos a otra carpeta.

Utilizar un formato de proyecto documentado que permita futuras actualizaciones.

Permitir realizar copias de seguridad locales de los proyectos.

## 13. Administrador de componentes y dependencias

Esta funcionalidad es obligatoria.

Crear una sección gráfica denominada **Componentes y dependencias**.

La aplicación debe detectar automáticamente qué herramientas están disponibles y cuáles faltan.

Mostrar para cada componente:

- Nombre.
- Descripción.
- Función.
- Versión instalada.
- Versión compatible recomendada.
- Estado.
- Tamaño de descarga.
- Espacio requerido.
- Compatibilidad con el hardware.
- Licencia.
- Resultado de la última prueba de funcionamiento.

### Estados posibles

- Instalado.
- No instalado.
- Actualización disponible.
- Incompatible.
- Dañado.
- Requiere configuración.
- Descargando.
- Instalando.
- Verificando.

### Acciones disponibles

Incorporar botones para:

- Instalar componente.
- Instalar componentes esenciales.
- Instalar componentes faltantes.
- Actualizar.
- Verificar funcionamiento.
- Reparar.
- Reinstalar.
- Desinstalar componentes opcionales.
- Descargar modelos.
- Cancelar descargas.
- Eliminar modelos que no se utilizan.
- Liberar espacio.
- Abrir registros de errores.

### Componentes administrables

Según la arquitectura seleccionada:

- FFmpeg.
- FFprobe.
- Entorno de ejecución de Python.
- Faster Whisper.
- WhisperX.
- CTranslate2.
- PyTorch.
- ONNX Runtime.
- Robust Video Matting.
- OpenCV.
- MediaPipe.
- Bibliotecas de aceleración gráfica.
- Modelos Whisper.
- Modelos de eliminación de fondos.
- Modelos de reconocimiento de voz.
- Remotion y sus dependencias, únicamente si se utilizan.
- HyperFrames y sus dependencias, únicamente si se utilizan.
- Otros componentes necesarios.

Clasificar los componentes en:

- Esenciales.
- Opcionales.
- Avanzados.

Los modelos pesados deben poder descargarse individualmente.

Utilizar entornos de ejecución aislados y con versiones compatibles cuando sea necesario para evitar conflictos entre dependencias.

No intentar modificar mediante pip el entorno interno de una aplicación empaquetada si eso compromete su estabilidad. Utilizar un entorno externo administrado o ejecutables independientes cuando corresponda.

No requerir que el usuario conozca Python, PowerShell ni programación.

Cuando el usuario intente utilizar una funcionalidad cuyo componente no esté instalado, mostrar un mensaje que explique qué herramienta necesita y ofrecer un botón para instalarla automáticamente.

## 14. Scripts de instalación y mantenimiento

Crear una carpeta denominada `scripts`.

Incluir scripts equivalentes a:

- `setup.ps1`: preparación inicial.
- `install_dependencies.ps1`: instalación de dependencias.
- `check_dependencies.ps1`: comprobación de componentes.
- `repair.ps1`: reparación de instalaciones.
- `download_models.ps1`: descarga de modelos.
- `check_hardware.ps1`: diagnóstico del hardware.
- `update.ps1`: actualización controlada.
- `clean_cache.ps1`: limpieza de archivos temporales.
- `build.ps1`: construcción de la aplicación.
- `build_installer.ps1`: generación del instalador.
- `build_portable.ps1`: generación de la versión portable.
- `test.ps1`: ejecución de pruebas automatizadas.

Los scripts pueden implementarse mediante otras tecnologías si resulta más conveniente, conservando sus funciones.

Deben:

- Ser seguros.
- Ser repetibles.
- Evitar instalaciones duplicadas.
- Mostrar progreso.
- Registrar errores.
- Verificar versiones.
- Verificar integridad de archivos descargados.
- Gestionar interrupciones.
- Permitir recuperar instalaciones fallidas.
- Solicitar permisos administrativos únicamente cuando sean necesarios.
- Funcionar desde diferentes ubicaciones de instalación.
- Gestionar correctamente rutas con espacios y caracteres especiales.

Las acciones de instalación y mantenimiento deben poder ejecutarse desde la interfaz gráfica.

El usuario no debe verse obligado a abrir una terminal o escribir comandos.

## 15. Detección automática del hardware

Detectar:

- Sistema operativo.
- Arquitectura.
- Procesador.
- Núcleos disponibles.
- Memoria RAM.
- Tarjeta gráfica.
- Fabricante de la GPU.
- Memoria gráfica.
- Espacio disponible.
- Controladores gráficos.
- Compatibilidad con CUDA.
- Compatibilidad con otras aceleraciones disponibles.
- Capacidad de codificación y decodificación de video.

Seleccionar automáticamente una configuración compatible.

### Modos de rendimiento

**Rápido:**

- Modelos pequeños.
- Menor consumo de memoria.
- Prioridad a la velocidad.

**Equilibrado:**

- Calidad intermedia.
- Uso moderado de recursos.

**Alta calidad:**

- Modelos más precisos cuando corresponda.
- Mayor consumo de recursos.
- Procesamiento más exigente.

Permitir seleccionar:

- CPU.
- GPU.
- Automático.

Si un componente no es compatible con determinada GPU, utilizar CPU cuando sea posible.

Si no existe una alternativa compatible, informar claramente al usuario.

Evitar bloquear la interfaz durante el procesamiento.

Implementar procesamiento en segundo plano, colas de trabajos, cancelación y control de errores.

Permitir reducir el consumo de memoria y recursos cuando se utilicen computadores de menor potencia.

## 16. Instalación en computadores sin Codex ni Antigravity

La aplicación debe ser completamente independiente del agente utilizado durante su desarrollo.

Debe poder instalarse y ejecutarse en Windows 10 y Windows 11 de 64 bits, en versiones compatibles con las dependencias seleccionadas.

No debe requerir instalaciones previas de:

- Codex.
- Google Antigravity.
- Python.
- Node.js.
- FFmpeg.
- Editores de código.
- Herramientas de desarrollo.

Las dependencias necesarias deben estar incluidas o poder instalarse mediante el administrador de componentes.

### Versión instalable

Generar un archivo:

`MiVideoStudio_<versión>_Setup.exe`

Debe permitir:

- Elegir carpeta de instalación.
- Crear acceso directo.
- Crear acceso en el menú Inicio.
- Instalar componentes esenciales.
- Abrir la aplicación al finalizar.
- Desinstalar correctamente.
- Conservar los proyectos durante actualizaciones.
- Elegir si se desean conservar los modelos al desinstalar.

Utilizar Inno Setup o una alternativa apropiada.

### Versión portable

Generar:

`MiVideoStudio_<versión>_Portable.zip`

Debe contener:

- Ejecutable.
- Bibliotecas necesarias.
- Configuración.
- Administrador de componentes.
- Scripts de mantenimiento.
- Documentación.

La versión portable debe poder copiarse a otro computador y ejecutarse sin instalación tradicional, siempre que se cumplan los requisitos del sistema.

Utilizar rutas relativas para los componentes que se distribuyan con la aplicación.

Permitir elegir dónde almacenar los modelos de inteligencia artificial.

Documentar claramente cualquier requisito del sistema que no pueda empaquetarse, como determinados controladores gráficos.

### Empaquetado

Utilizar PyInstaller en modalidad onedir o una alternativa adecuada.

Evitar empaquetados excesivamente grandes o frágiles.

Separar la aplicación principal de los modelos pesados y de los componentes opcionales.

Permitir una instalación inicial relativamente ligera y la descarga posterior de componentes según las necesidades del usuario.

## 17. Funcionamiento sin internet

Una vez instaladas las herramientas y descargados los modelos necesarios, la aplicación debe poder funcionar sin conexión a internet.

No debe requerir:

- Inicio de sesión externo.
- Cuentas de Google.
- Cuentas de OpenAI.
- Claves API.
- Suscripciones.
- Créditos de inteligencia artificial.
- Conexión permanente a internet.
- Codex.
- Antigravity.

Permitir:

- Importar modelos descargados previamente.
- Exportar modelos.
- Transferir componentes entre computadores compatibles.
- Crear paquetes de instalación sin conexión.
- Respaldar configuraciones.
- Restaurar componentes.

Distinguir claramente qué funciones necesitan una descarga inicial y cuáles funcionan completamente sin internet.

## 18. Seguridad, privacidad y licencias

- Procesar archivos multimedia localmente.
- No enviar videos, audios o transcripciones a servidores externos sin autorización expresa.
- No recopilar información personal innecesaria.
- No incorporar telemetría obligatoria.
- Descargar dependencias desde fuentes oficiales o confiables.
- Verificar hashes cuando estén disponibles.
- Validar archivos descargados.
- No ejecutar código externo desconocido.
- No desactivar Windows Defender.
- No modificar las protecciones del sistema.
- No solicitar permisos administrativos innecesarios.
- No modificar los archivos originales.
- Evitar pérdidas de datos.
- Gestionar archivos y rutas de manera segura.
- Mantener registros de errores.
- Revisar las licencias de herramientas, modelos, fuentes y bibliotecas.
- Incluir los avisos de licencia correspondientes.
- Diferenciar las licencias aptas para uso personal de aquellas que permitan distribución y uso comercial.

Si una herramienta no permite el uso previsto, buscar una alternativa compatible.

No incorporar fuentes, música, imágenes o recursos protegidos sin las autorizaciones correspondientes.

Antes de realizar cambios importantes sobre archivos existentes, crear una copia de seguridad local cuando corresponda.

## 19. Diagnóstico y solución de problemas

Crear una sección denominada **Diagnóstico y soporte**.

Debe mostrar:

- Información del computador.
- Estado de las dependencias.
- Espacio disponible.
- Estado de los modelos.
- Disponibilidad de aceleración gráfica.
- Errores recientes.
- Consumo de recursos.
- Versiones instaladas.

Incluir botones para:

- Ejecutar diagnóstico completo.
- Probar FFmpeg.
- Probar reconocimiento de voz.
- Probar alineación de subtítulos.
- Probar eliminación de fondos.
- Probar exportación.
- Reparar dependencias.
- Limpiar archivos temporales.
- Restaurar configuraciones.
- Exportar un informe de diagnóstico.

El usuario debe poder copiar o guardar un informe de errores para solicitar ayuda posteriormente, incluso mediante Codex o Antigravity, sin que estos sean necesarios para utilizar el editor.

Las pruebas de diagnóstico deben comprobar el funcionamiento real de las herramientas y no limitarse a verificar que existan archivos instalados.

## 20. Actualizaciones y mantenimiento

Diseñar la aplicación de manera que pueda actualizarse sin reinstalar todos los componentes.

Permitir:

- Actualizar la aplicación mediante paquetes locales.
- Actualizar componentes individualmente.
- Mantener modelos descargados.
- Conservar proyectos.
- Conservar plantillas.
- Respaldar configuraciones.
- Restaurar versiones compatibles cuando sea posible.
- Consultar el historial de cambios.

No actualizar dependencias automáticamente si existe riesgo de incompatibilidad.

Utilizar versiones fijadas y verificadas de las bibliotecas.

Mantener separadas las herramientas de desarrollo y las herramientas necesarias para ejecutar la aplicación final.

No depender de servidores externos para actualizar manualmente la aplicación.

## 21. Arquitectura del proyecto

Utilizar una estructura modular, organizada y documentada.

Considerar una estructura equivalente a:

- `MiVideoStudio/`
  - `app/`
  - `ui/`
  - `core/`
  - `video/`
  - `audio/`
  - `subtitles/`
  - `transcription/`
  - `background_removal/`
  - `memes/`
  - `effects/`
  - `templates/`
  - `timeline/`
  - `export/`
  - `projects/`
  - `dependencies/`
  - `hardware/`
  - `models/`
  - `resources/`
  - `scripts/`
  - `tests/`
  - `docs/`
  - `installer/`
  - `dist/`
  - `backups/`
  - `README.md`
  - `CHANGELOG.md`
  - `DEVELOPMENT.md`
  - `PROJECT_STATE.md`
  - `AGENTS.md`
  - `LICENSES.md`

Adaptar esta estructura según las necesidades reales del proyecto.

Evitar archivos excesivamente grandes y responsabilidades mezcladas.

Separar la interfaz gráfica de la lógica de procesamiento.

Crear servicios reutilizables para cada módulo.

La aplicación debe poder incorporar nuevas funcionalidades sin reconstruir completamente su arquitectura.

Utilizar mecanismos apropiados para almacenar configuraciones y datos persistentes.

## 22. Pruebas automatizadas y control de calidad

Crear pruebas para:

- Importación de archivos.
- Recorte de videos.
- Edición de audio.
- Generación de subtítulos.
- Sincronización por palabra.
- Alineación de transcripciones.
- Eliminación de fondos.
- Superposición de memes.
- Guardado de proyectos.
- Recuperación de proyectos.
- Exportación.
- Detección de dependencias.
- Instalación de componentes.
- Manejo de errores.
- Cancelación de procesos.

Utilizar archivos de prueba pequeños, originales o con licencias apropiadas.

Verificar que:

- El video exportado se pueda reproducir.
- El audio se mantenga sincronizado.
- Los subtítulos aparezcan en el archivo final.
- Los subtítulos correspondan al audio.
- Los memes se superpongan correctamente.
- Los archivos originales no sean modificados.
- La aplicación no se cierre inesperadamente.
- El progreso de los trabajos se muestre correctamente.

Probar el instalador y la versión portable en un entorno limpio de Windows que no tenga herramientas de desarrollo instaladas.

Si no dispones de un entorno limpio, documenta esa limitación y prepara un procedimiento reproducible para realizar la prueba posteriormente.

No declares una función como terminada si no ha sido comprobada.

No utilices datos simulados para presentar funcionalidades inexistentes como si estuvieran operativas.

## 23. Desarrollo por fases

No intentes desarrollar todo en una única sesión.

### Fase 0 — Planificación

- Analizar el hardware.
- Definir arquitectura.
- Seleccionar tecnologías.
- Revisar licencias.
- Definir dependencias.
- Crear la estructura local del proyecto.
- Crear documentación inicial.
- Diseñar el sistema de instalación.

### Fase 1 — Aplicación mínima funcional

Prioridad máxima:

- Interfaz gráfica.
- Importación de videos.
- Vista previa.
- FFmpeg.
- Administrador básico de componentes.
- Subtítulos automáticos.
- Transcripción manual.
- Sincronización palabra por palabra.
- Estilos básicos de subtítulos.
- Eliminación de fondos de personas.
- Superposición de memes.
- Exportación MP4.

Entregar una primera versión funcional y comprobada.

### Fase 2 — Editor multimedia

- Línea de tiempo.
- Múltiples pistas.
- Recortes.
- División de clips.
- Ajustes de audio.
- Textos.
- Imágenes.
- Logotipos.
- Guardado de proyectos.
- Biblioteca de memes.

### Fase 3 — Funciones avanzadas

- Subtítulos animados.
- Plantillas publicitarias.
- Transiciones.
- Efectos.
- Optimización mediante GPU.
- Animaciones avanzadas.
- Procesamiento por lotes.
- Narración local mediante inteligencia artificial, si es viable.

### Fase 4 — Distribución

- Administrador completo de componentes.
- Scripts de instalación.
- Scripts de reparación.
- Instalador Setup.exe.
- Versión portable.
- Pruebas en Windows limpio.
- Funcionamiento sin conexión.
- Documentación de usuario.

### Fase 5 — Optimización

- Rendimiento.
- Estabilidad.
- Gestión de memoria.
- Compatibilidad.
- Mejoras de interfaz.
- Corrección de errores.
- Seguridad.
- Actualizaciones.

No avances a funcionalidades complejas si las funciones básicas todavía presentan errores relevantes.

Al terminar cada fase, entregar un resumen de las funcionalidades implementadas, pruebas realizadas, errores pendientes y próximos pasos.

## 24. Optimización del consumo de tokens del agente

Este requisito es importante.

Quiero desarrollar el proyecto utilizando la menor cantidad razonable de tokens y evitando desperdiciar mi cuota de Codex o Google Antigravity.

Para ello:

- Analiza antes de modificar.
- Realiza cambios pequeños y controlados.
- Evita reescribir archivos completos innecesariamente.
- Evita repetir análisis ya realizados.
- Reutiliza bibliotecas y código existente.
- No vuelvas a descargar herramientas instaladas.
- No vuelvas a procesar videos ya procesados si no es necesario.
- Utiliza scripts reutilizables.
- Utiliza archivos pequeños para las pruebas.
- Evita generar imágenes o videos de demostración pesados.
- No leas archivos binarios completos dentro del contexto del agente.
- No analices innecesariamente los fotogramas de videos completos.
- Resume las salidas extensas de terminal.
- Limita la lectura de registros a la información relevante.
- Evita explicaciones repetitivas.
- Ejecuta únicamente las pruebas pertinentes durante cambios pequeños y la suite completa en los hitos relevantes.
- Documenta decisiones importantes.
- Revisa únicamente los archivos relacionados con la tarea actual.
- Mantén el código estable.
- Evita soluciones excesivamente complejas cuando exista una alternativa más sencilla.
- No instales varias herramientas que cumplan exactamente la misma función sin una justificación técnica.

### Registro permanente del proyecto

Crear un archivo `PROJECT_STATE.md` que indique:

- Estado actual.
- Fase de desarrollo.
- Funciones terminadas.
- Funciones pendientes.
- Dependencias instaladas.
- Decisiones de arquitectura.
- Errores conocidos.
- Pruebas realizadas.
- Archivos modificados recientemente.
- Próximo paso recomendado.

Actualizar este archivo al terminar cada sesión de trabajo.

Crear también un archivo `AGENTS.md` con las reglas permanentes de desarrollo.

Antes de iniciar una nueva sesión, leer estos archivos para comprender el estado del proyecto sin necesidad de analizar nuevamente toda la aplicación.

Esto debe permitir continuar el mismo proyecto desde Codex o Google Antigravity utilizando la misma carpeta local.

No ejecutar ambos agentes simultáneamente sobre los mismos archivos.

## 25. Entregables finales

El proyecto terminado debe incluir:

- Aplicación funcional.
- Código fuente completo.
- Carpeta local organizada del proyecto.
- Instalador para Windows.
- Versión portable.
- Administrador de componentes.
- Scripts de instalación.
- Scripts de reparación.
- Scripts de construcción.
- Scripts de pruebas.
- Modelos descargables.
- Plantillas de subtítulos.
- Plantillas publicitarias.
- Biblioteca de memes.
- Manual de instalación.
- Manual de usuario.
- Guía de resolución de problemas.
- Documentación técnica.
- Inventario de dependencias.
- Documentación de licencias.
- Registro de cambios.

Archivos de distribución esperados:

- `MiVideoStudio_<versión>_Setup.exe`
- `MiVideoStudio_<versión>_Portable.zip`
- `MiVideoStudio_<versión>_Source.zip`
- `Manual_Usuario.pdf`
- `Manual_Instalacion.pdf`

Los archivos de distribución deben generarse localmente y quedar almacenados en una carpeta claramente identificada.

## 26. Criterios finales de aceptación

Consideraré que la aplicación cumple su objetivo cuando pueda:

1. Instalarla en un computador que no tenga Codex ni Antigravity.
2. Instalar o reparar los componentes desde la interfaz.
3. Importar un video con audio.
4. Generar subtítulos automáticos en español.
5. Proporcionar una transcripción y sincronizarla con el audio.
6. Crear subtítulos dinámicos con palabras resaltadas.
7. Importar un video de una persona.
8. Eliminar automáticamente su fondo.
9. Superponer esa persona sobre otro video.
10. Ajustar la posición, tamaño y duración del meme.
11. Agregar textos, precios, imágenes y logotipos.
12. Editar el audio.
13. Exportar el resultado en MP4.
14. Guardar y recuperar proyectos.
15. Utilizar la aplicación sin internet después de instalar sus componentes.
16. Realizar todo lo anterior sin pagar suscripciones adicionales ni consumir tokens del agente durante el uso normal.
17. Copiar la versión portable a otro computador compatible y utilizarla.
18. Detectar y solucionar dependencias faltantes desde la propia aplicación.
19. Reutilizar subtítulos, estilos, plantillas y memes previamente procesados.

## 27. Instrucción de inicio

Comienza realizando la Fase 0.

Analiza el computador, las herramientas disponibles, los complementos instalados y la arquitectura más apropiada.

Presenta un plan técnico concreto y priorizado. Identifica dependencias, posibles incompatibilidades y requisitos de hardware.

Después, comienza la implementación de la primera versión mínima funcional.

No entregues únicamente ejemplos de código o una maqueta visual. Crea los archivos reales, implementa las funcionalidades, ejecuta las pruebas y documenta los resultados.

Trabaja directamente sobre la carpeta local del proyecto.

Si la carpeta contiene archivos existentes, inspecciónalos antes de modificarlos y conserva aquellas funcionalidades que ya estén operativas.

Solicita autorización cuando sea necesario instalar dependencias, realizar acciones administrativas o efectuar cambios importantes en el sistema.

No elimines archivos existentes sin comprobar previamente su finalidad y sin autorización cuando corresponda.

Prioriza siempre:

- Funcionalidad real.
- Estabilidad.
- Facilidad de uso.
- Procesamiento local.
- Herramientas gratuitas.
- Compatibilidad.
- Portabilidad.
- Seguridad.
- Bajo consumo de tokens.
- Independencia de Codex y Antigravity.

El objetivo no es construir únicamente una demostración, sino una aplicación real que pueda utilizar diariamente para editar videos y crear contenido publicitario sin depender de suscripciones externas.
