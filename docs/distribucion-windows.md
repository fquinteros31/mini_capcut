# Mi Video Studio para Windows

Usa Windows 10 u 11 de 64 bits. El paquete incluye el intérprete y el motor local de IA. Si falta algún componente, aparece **Preparar Mi Video Studio**. Pulsa **Instalar pendientes**. **Abrir editor** se habilita al detectar FFmpeg, FFprobe, el motor de IA y los modelos Whisper Small, Whisper Base y PP-HumanSeg. Si FFmpeg y FFprobe están disponibles, **Abrir solo para editar** permite entrar sin modelos de IA y preparar los componentes más adelante desde **Componentes y dependencias**. Tras la preparación completa, puedes editar y procesar medios sin conexión.

## Instalador

Abre `MiVideoStudio_<versión>_Setup.exe`, elige una carpeta dedicada al editor y sigue el asistente. La instalación se realiza para el usuario actual. Guarda tus proyectos en una carpeta propia. Al actualizar o desinstalar, los datos que conserva la aplicación se mantienen en `%LOCALAPPDATA%\MiVideoStudio`.

## Versión portable

Extrae `MiVideoStudio_<versión>_Portable.zip` en una carpeta donde puedas escribir. Abre `MiVideoStudio.exe` y conserva juntos el ejecutable y sus subdirectorios. El archivo `portable.flag` activa el almacenamiento local en `datos`. Puedes llevar esa carpeta a otro equipo para conservar los componentes descargados y la configuración. Un proyecto `.mvs` referencia sus medios por ruta y puede pedir que vuelvas a localizarlos.

Para actualizar el portable, cierra el editor y conserva la carpeta `datos` al cambiar los archivos del programa. También puedes usar **Más → Actualización local…** con un paquete compatible con el modo portable; los respaldos de esa copia quedan en `datos/.cache/updates`, separados de los de la instalación. [Guía de traslado y actualización local](traslado-actualizacion.md).

## Reutilizar modelos

Pulsa **Usar modelos existentes** en la preparación inicial o en **Componentes y dependencias**. Selecciona la carpeta de otra copia del editor, o directamente su carpeta `models`. El portable guarda sus modelos en `datos/components/models`. La edición instalada los guarda en `%LOCALAPPDATA%\MiVideoStudio\components\models`.

El editor vincula esa ubicación y usa las revisiones compatibles sin copiarlas. Las descargas nuevas se guardan en la carpeta local de la copia que las solicita. **Desvincular** conserva todos los archivos. Si mueves la carpeta externa o llevas el portable a otro equipo, puedes volver a seleccionarla. Los modelos administrados por Ollama se seleccionan desde **Asistente local**.

## Limpieza de paquetes anteriores

`scripts/verify_distribution.ps1` solo verifica y no modifica `dist`. La retirada de paquetes anteriores es una acción expresa con vista previa:

```powershell
.\scripts\clean_release_artifacts.ps1 -Version 0.14.0
.\scripts\clean_release_artifacts.ps1 -Version 0.14.0 -Apply
```

La vista previa lista solo los archivos que se retirarían. Se conservan la versión actual, las versiones posteriores, los archivos ajenos y el instalador de la versión anterior más cercana para poder probar la actualización; puede indicarse otra con `-KeepInstallerVersion`.

Los generadores de paquetes excluyen datos de usuario, registros, preferencias, proyectos, medios de prueba, pesos de modelos y archivos ocultos de entorno. El ZIP de código fuente usa una lista explícita de archivos raíz y solo incluye código y documentación permitidos.

## Diagnóstico y verificación pendiente

El instalador local se genera sin firma digital. Usa **Componentes y dependencias** para verificar la codificación con FFmpeg y el motor local de IA. La validación en una máquina limpia debe cubrir instalación por usuario, descarga de componentes, exportación, actualización, desinstalación y una segunda ejecución con la red desconectada. Las pruebas de política de limpieza y contenido de archivos se hacen con carpetas ficticias; no sustituyen probar instalador y portable reales en un Windows limpio ni justifican generar paquetes sin solicitud expresa.
