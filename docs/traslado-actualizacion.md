# Traslado sin internet y actualizaciones locales

## Modelos y preferencias por separado

En **Componentes y dependencias** o en la preparación inicial, **Traslado sin internet…** permite exportar e importar modelos de IA y preferencias portables como paquetes independientes. Ninguna de estas operaciones descarga datos ni envía información fuera del equipo.

### Paquete de modelos

La exportación crea una carpeta con `modelos-mvs.json` y los archivos de cada modelo dentro de `archivos/<modelo>/<revisión>/`. El manifiesto incluye formato, versión `1`, repositorio, revisión, etiqueta y, por archivo, nombre, tamaño, huella y ruta relativa. No guarda rutas absolutas ni archivos ajenos al catálogo.

La importación vuelve a comprobar tamaños y huellas contra el catálogo local confiable, no contra valores declarados por el propio paquete. Rechaza modelos o revisiones desconocidas, archivos ausentes, sobrantes, enlaces, uniones y rutas fuera del paquete. Las huellas se verifican antes de copiar; la copia se prepara en una carpeta temporal aparte, se valida con `minimal_model_test` sin ejecutar binarios del paquete, bloquea reparaciones concurrentes, comprueba espacio y activa de forma recuperable. Un modelo local sano ya verificado se conserva sin copiarlo. Si falla la activación, se restaura el conjunto anterior.

### Preferencias portables

La exportación crea un único archivo JSON `preferencias-mvs.json` con formato, versión `1` y una entrada por preferencia con clave, tipo, valor, tamaño y SHA-256. Solo viajan claves portables y validadas:

- `captions/styles` y `captions/brandDictionaries`.
- `export/profiles`, sin el campo `encoder` de hardware.
- `assistant/enabled`, `assistant/engine` y `assistant/model`.

Quedan fuera `ffmpeg_folder`, `assistant/executable`, `export_encoder`, `projects/recent`, `storage/exports`, `library/recent_use`, `library/favorites` y los tamaños de paneles. Al importar se valida cada entrada y su huella, se crea antes una copia verificada de `settings.ini` en `.cache/preferences-backups` y se aplican solo esas claves; las rutas y preferencias locales del otro equipo permanecen intactas. Si el respaldo falla, no se modifica la configuración.

### Línea de comandos

```powershell
python -m scripts.maintenance exportar-modelos D:\paquete-modelos whisper human
python -m scripts.maintenance importar-modelos D:\paquete-modelos
python -m scripts.maintenance importar-modelos D:\paquete-modelos --confirmar

python -m scripts.maintenance exportar-preferencias D:\preferencias-mvs.json
python -m scripts.maintenance importar-preferencias D:\preferencias-mvs.json
python -m scripts.maintenance importar-preferencias D:\preferencias-mvs.json --confirmar
```

La importación sin `--confirmar` solo revisa y muestra el resumen. `--configuracion RUTA` permite trabajar con otro `settings.ini` en pruebas.

## Actualización local de la aplicación o un componente

**Más → Actualización local…** pide un paquete local y una carpeta de destino, revisa la compatibilidad y muestra antes de aplicar la versión anterior y la nueva, la lista de cambios, el espacio requerido y libre, y el plan de recuperación. La aplicación solo se aplica tras confirmación explícita.

El manifiesto `actualizacion-mvs.json` declara formato, versión `1`, tipo (`aplicacion` o `componente`), modo (`portable`, `instalada` o `cualquiera`), versión nueva, versión mínima compatible, cambios y archivos con ruta relativa, tamaño y SHA-256. El paquete debe incluir `version.txt` con la versión nueva y no puede contener archivos no declarados, enlaces, uniones, rutas con `..`, rutas absolutas, datos personales (`datos/`), caché ni marcas de instalación.

La carpeta portable y la instalación mantienen sus rutas separadas:

- En la copia portable, los datos están en `datos/components` y los respaldos de actualización en `datos/.cache/updates`.
- En la instalación, los datos están en `%LOCALAPPDATA%\MiVideoStudio\components` y los respaldos en `%LOCALAPPDATA%\MiVideoStudio\.cache\updates`, fuera de la carpeta del programa.

Un paquete para un modo no se aplica al otro. La versión actual debe cumplir la versión mínima y la nueva debe ser posterior. Antes de cambiar archivos se verifica el paquete, se comprueba el espacio y se guarda una copia completa de la versión anterior junto con una copia verificada de `settings.ini`. La activación escribe desde una carpeta temporal, vuelve a comprobar todas las huellas y `version.txt`, y llama a la verificación posterior. Si falla antes de activar, no cambia la versión en uso. Si falla después de activar, restaura automáticamente los archivos y la configuración anteriores. Un marcador pendiente permite repetir la recuperación en el siguiente arranque si el proceso se interrumpe. Tras una actualización correcta se conserva el respaldo recuperable y se retira el marcador.

```powershell
python -m scripts.maintenance planificar-actualizacion D:\paquete-actualizacion D:\MiVideoStudio
python -m scripts.maintenance aplicar-actualizacion D:\paquete-actualizacion D:\MiVideoStudio --confirmar
```

En una copia instalada puede añadirse `--datos RUTA` para pruebas aisladas. Si se actualiza la misma copia que está en ejecución, ciérrala antes; el intento sobre archivos bloqueados se revierte o queda marcado para recuperación al volver a abrir.

La verificación de integridad usa las huellas del manifiesto elegido localmente. No sustituye una firma digital ni una instalación limpia en otro Windows: antes de publicar deben probarse paquetes reales, el arranque posterior sin red y la recuperación tras fallo en un entorno limpio.

## Evaluación independiente pendiente

La narración local, otros aceleradores y modelos de segmentación adicionales no se incorporaron en esta entrega. Quedan como evaluación independiente: medir calidad en español, memoria, latencia, tamaño y funcionamiento sin red, y revisar permisos de uso y distribución antes de incorporar cualquier motor o pesos nuevos. No se instalaron motores ni modelos nuevos sin autorización.
