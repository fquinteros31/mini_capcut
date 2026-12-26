# Formato de proyecto `.mvs`

El documento usa JSON UTF-8 con `format` igual a `mi-video-studio`. El editor abre las versiones 1 a 23 y guarda en la mínima que representa el proyecto.

| Versión | Datos incorporados |
| --- | --- |
| 1 | Video principal, subtítulos, una capa y una pista de audio adicional. |
| 2 | Secuencia de video principal y títulos. |
| 3 | Capas adicionales y opacidad. |
| 4 | Ajustes de imagen y transiciones. |
| 5 | Altura de los subtítulos. |
| 6 | Recorte de origen de las capas. |
| 7 | Pistas de audio adicionales, nombre, silencio, bloqueo y diseños de título. |
| 8 | Varias partes por pista de audio. |
| 9 | Marcadores. |
| 10 | Grupos de bloques. |
| 11 | Estilo personalizado de subtítulos. |
| 12 | Imágenes fijas en cualquier posición del video principal. Cada intervalo indica cuánto tiempo se muestra la imagen y el medio se vuelve a inspeccionar al abrir. |
| 13 | Fases de fundidos de audio después de una división o un recorte. |
| 14 | Ajustes de color, tolerancia y suavidad de chroma por capa. |
| 15 | Repetición de capas de video con duración y fase de ciclo. |
| 16 | Fondo, opacidad, alineación, anclaje horizontal y espaciado de subtítulos personalizados. |
| 17 | Segmentación visual, mayúsculas, minúsculas y color por palabra en subtítulos. |
| 18 | Animaciones de aparición y desvanecimiento de subtítulos. |
| 19 | Resaltado progresivo de subtítulos con los tiempos por palabra. |
| 20 | Animación de zoom de entrada para subtítulos. |
| 21 | Animación de rebote de escala para subtítulos. |
| 22 | Desplazamiento vertical de entrada de subtítulos. |
| 23 | Animación de escritura de subtítulos. |

| Campo | Contenido |
| --- | --- |
| `media` | Lista ordenada de rutas a medios. Se guardan rutas relativas al documento si están en el mismo volumen. |
| `sources` | Rutas adicionales a archivos importados, como subtítulos o transcripciones de texto. |
| `markers` | Lista de marcadores ordenados por `time_ms` sin tiempos repetidos. Cada entrada incluye `label`. Opcional desde la versión `9`. |
| `edit` | Configuración de la edición. Vale `null` en proyectos sin video principal. |
| `edit.base` | Índice en `media` del primer clip de video, desde cero. |
| `edit.start`, `edit.end` | Intervalo del primer clip en segundos de su archivo de origen. |
| `edit.following_clips` | Lista ordenada de los clips siguientes. Cada clip tiene índice `media`, `start`, `end` y `volume`. Opcional desde la versión `2`. |
| `look` | Ajustes opcionales del primer clip dentro de `edit` y de cada clip en `edit.following_clips`. Valores en porcentaje para `brightness` de −50 a 50, `contrast` de 25 a 200 y `saturation` de 0 a 200. Por defecto 0, 100 y 100. Disponible desde la versión `4`. |
| `transition` | Transición opcional del clip al siguiente. Contiene `kind` (`fade`, `fadeblack`, `wipeleft` o `wiperight`) y la duración solicitada en `seconds`. Se guarda junto a `look`. Disponible desde la versión `4`. |
| `edit.aspect`, `edit.edge`, `edit.fps` | Proporción, resolución del lado corto y cuadros por segundo de salida. El lado corto `0` conserva el del origen. |
| `edit.volume`, `edit.style` | Porcentaje de volumen principal y nombre del estilo de subtítulos. |
| `edit.style` personalizado | Objeto `CaptionStyle` con `name`, `base`, `font`, `size`, `color`, `outline`, `shadow`, `highlight` y `border`. Disponible desde la versión `11`. |
| Disposición de `edit.style` | Campos opcionales desde la versión `16`. `background_color` es RGB hexadecimal y por defecto vale `#000000`. `background_opacity` y `text_opacity` van de `0` a `100` y por defecto valen `0` y `100`. `alignment` admite `left`, `center` (predeterminado) y `right`. `horizontal_position` mide el anclaje en porcentaje desde la izquierda. `0` conserva el anclaje automático de la alineación. `character_spacing` va de `−10` a `30` por ciento del tamaño de letra y vale `0` por defecto. Se omiten los valores predeterminados. |
| Segmentación de `edit.style` | Opcional desde la versión `17`. `words_per_line` va de `0` a `20`, `max_lines` de `0` a `6` y `words_per_group` de `0` a `60`. `0` conserva el comportamiento automático. `letter_case` admite `original` (predeterminado), `upper` y `lower`. Solo afectan al texto que se dibuja. Se omiten los valores predeterminados. |
| Fundidos de `edit.style` | `fade_in_ms` y `fade_out_ms` son opcionales desde la versión `18` y van de `0` a `5000` milisegundos. El valor predeterminado es `0` y se omite. Cada grupo visible usa el reloj del montaje, incluidos sus cambios de resaltado. Cuando el tiempo es insuficiente, ambas transiciones se acortan proporcionalmente y se reservan hasta 50 ms a la opacidad del estilo. |
| Resaltado progresivo de `edit.style` | `progressive_highlight` es opcional desde la versión `19`. Solo se activa en el estilo base `Resaltado`. Al omitirlo se conserva el resaltado de la palabra actual. El color avanza según los tiempos de cada palabra y queda visible hasta que termina el grupo. Un color individual conserva prioridad. |
| Zoom de `edit.style` | `zoom_in_ms` va de `0` a `5000` ms y vale `0` por defecto. `zoom_start` va de `50` a `100` por ciento y vale `80` por defecto. Ambos campos son opcionales desde la versión `20`. El zoom empieza con cada grupo y termina al alcanzar el tamaño del estilo. En los grupos breves se acorta para reservar hasta 50 ms en ese tamaño. |
| Rebote de `edit.style` | `bounce_in_ms` va de `0` a `5000` ms y vale `0` por defecto. `bounce_peak` va de `100` a `140` por ciento y vale `118` por defecto. Ambos campos son opcionales desde la versión `21`. El rebote supera el tamaño normal, baja ligeramente y se estabiliza. Si hay zoom, el rebote se aplica después. En grupos breves ambos efectos se acortan proporcionalmente. |
| Desplazamiento de `edit.style` | `slide_in_ms` va de `0` a `5000` ms y vale `0` por defecto. `slide_offset` va de `−30` a `30` por ciento de la altura y vale `12` por defecto. Ambos campos son opcionales desde la versión `22`. Un valor inicial negativo entra desde arriba y uno positivo desde abajo. El anclaje final deriva de la alineación y la altura del montaje. |
| Escritura de `edit.style` | `type_on_ms` es un entero opcional desde la versión `23`, de `0` a `5000` ms, con `0` como valor predeterminado. Controla cuánto tarda en aparecer el texto de cada grupo. El efecto se acorta en grupos breves para dejar un intervalo con el texto completo. |
| `edit.cues` | Segmentos con `start`, `end`, `text` y `words`. Cada palabra contiene los mismos campos de tiempo y texto. `color` es opcional desde la versión `17` y usa RGB hexadecimal. En una frase completa, el color se aplica cuando el texto escrito corresponde a las palabras temporizadas. |
| `edit.caption_height` | Altura desde el borde inferior, entre `1` y `85` por ciento del lienzo. La ausencia del campo o el valor `0` aplica la altura automática. Disponible desde la versión `5`. |
| `edit.overlay` | Primera capa de la pila, con índice `media`, inicio, duración, posición, escala, volumen y activación del chroma en `chroma`. Puede ser `null`. La opacidad opcional (`opacity`) va de `0` a `100` y su valor predeterminado es `100`. |
| `edit.extra_overlays` | Capas posteriores en orden de fondo al frente. Cada capa emplea el formato de `edit.overlay`. Opcional desde la versión `3`. |
| `overlay.source_start` | Inicio dentro del archivo de video de una capa, en segundos. El valor predeterminado es `0`. Disponible desde la versión `6` y aplicable a cualquier capa de la pila. |
| `overlay.chroma_settings` | Objeto opcional desde la versión `14` con `color` en RGB hexadecimal, `similarity` de `1` a `100` y `blend` de `0` a `100`, ambos en porcentaje entero. `chroma` activa el efecto. Cuando se omite el objeto, se aplican `#00FF00`, `22` y `12`. |
| `overlay.loop` | Objeto opcional desde la versión `15`. `seconds` indica la duración del ciclo desde `source_start`. `offset` indica el avance inicial del ciclo y vale `0` por defecto. El ciclo se ajusta a fotogramas completos según los FPS del proyecto. `duration` sigue indicando cuánto se muestra la capa. Las capas de imagen fija se mantienen durante su duración. |
| `edit.sound` | Primera pista de audio adicional. Guarda el índice `media`, inicio en el proyecto, recorte, volumen y fundidos. Los campos `name`, `muted` y `locked` son opcionales desde la versión `7`. |
| `edit.extra_audio` | Lista de pistas posteriores con el formato de `edit.sound`. Opcional desde la versión `7`. |
| `sound.following_clips` | Fragmentos adicionales de una pista. Cada uno guarda `media`, `start`, `duration`, `source_start`, `fade_in` y `fade_out`. El volumen, el nombre, el silencio y el bloqueo pertenecen a la pista. Opcional desde la versión `8`. |
| `fade_in_phase`, `fade_out_phase` | Campos opcionales de la primera parte de una pista y de cualquier parte posterior, desde la versión `13`. Se miden en segundos. El primero indica cuánto había avanzado la rampa de entrada al comienzo de la parte. El segundo mide el tiempo desde el final de la parte hasta el final de la rampa de salida y puede ser negativo si esta termina antes. Cuando hay fase, el `fade_in` o `fade_out` correspondiente guarda la duración efectiva de la rampa original. En ausencia de fase, el fundido se calcula desde el borde audible de la parte. El valor cero indica una rampa heredada cuyo borde coincide con el de la parte. |
| `group_id` | Identificador de grupo de un clip de video, capa, parte de audio, subtítulo o título. Se omite cuando vale cero. Los grupos del video principal contienen clips contiguos y solo agrupan miembros de esa pista. Opcional desde la versión `10`. |
| `edit.titles` | Textos con `text`, `start`, `end`, posición `x` e `y` en porcentaje del lienzo, `size` en porcentaje del lado corto y `color` hexadecimal. Opcional desde la versión `2`. El campo opcional `design` se guarda desde la versión `7`. |

La salida ASS del resaltado progresivo usa `\kf` para el barrido y `\kt` para los inicios de palabra, incluidas las pausas. `\kt` se admite desde libass 0.17. [Notas de libass 0.17](https://github.com/libass/libass/releases/tag/0.17.0)

La salida ASS del zoom anima la escala horizontal y vertical con `\fscx`, `\fscy` y `\t`. [Referencia de etiquetas ASS de Aegisub](https://aegisub.org/es-us/docs/latest/ass_tags/)

El desplazamiento vertical en ASS usa `\move` durante la entrada y `\pos` cuando un evento posterior empieza con el movimiento terminado. [Movimiento y posición en ASS](https://aegisub.org/docs/latest/ass_tags/#movement)

Los tiempos de superposición, audio, subtítulos y títulos se miden desde el inicio del montaje. Al cambiar las transiciones, conservan sus tiempos guardados y solo se componen durante la duración resultante del video. `sound.source_start` indica la posición de inicio dentro del archivo de sonido. El primer clip determina la relación de aspecto cuando se selecciona **Original**. Los medios se vuelven a validar al abrir un proyecto. Puedes relocalizarlos si cambian de carpeta. Las copias automáticas y los borradores de recortes con transparencia se guardan en la caché local. Los recortes aceptados se conservan en la carpeta de medios derivados `.derived`.
