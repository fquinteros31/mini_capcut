# Asistente de edición local

Abre **Asistente local → Motor y modelos**. **Detectar e iniciar** primero busca un servicio de Ollama en este equipo. Si no está activo, busca un ejecutable existente y puede iniciar una instancia de Mi Video Studio. **Localizar Ollama** permite elegir la ruta de una instalación existente.

Si falta el motor, pulsa **Instalar o reparar Ollama**. La aplicación consulta la versión y el tamaño del ZIP de Windows x64 y los muestra antes de pedir confirmación. Usa la misma opción para actualizar la copia portable. También puedes pulsar **Abrir descarga oficial de Windows** y usar `OllamaSetup.exe`. Después de instalarlo, regresa al editor y usa **Detectar e iniciar**. Los modelos detectados se reutilizan. **Reparar modelo** comprueba las capas de una copia administrada, recupera las pendientes mediante Ollama y verifica la inferencia. Para una instalación externa, usa la descarga nativa de Ollama y verifica la respuesta.

| Modelo de edición | Tamaño publicado | RAM orientativa |
| --- | --- | --- |
| Qwen3 4B, recomendado | 2,5 GB | 8 GiB |
| Qwen3 8B | 5,2 GB | 12 GiB |

El uso real de memoria depende de la cuantización, del contexto, del equipo y de otros programas abiertos. El ZIP del motor, la extracción y los modelos necesitan espacio durante la preparación. La interfaz muestra el espacio libre del volumen de la aplicación. [Modelos Qwen3 en Ollama](https://ollama.com/library/qwen3) · [Ollama para Windows](https://docs.ollama.com/windows).

## Preparar y confirmar un plan

1. Selecciona el modelo en **Motor y modelos** y usa **Probar modelo** para comprobar una respuesta estructurada. Marca **Activar asistente local**.
2. Importa el video y los demás medios que quieras usar. Escribe la instrucción en **Editar** y pulsa **Proponer cambios**. Puedes escribir un borrador con el asistente apagado. **Activar asistente local** habilita el envío.
3. Revisa las operaciones y el fotograma del borrador. Si el plan quita un fondo o genera subtítulos, pulsa **Previsualizar con IA** para calcular esos pasos antes de comprometer el proyecto.
4. Pulsa **Confirmar y aplicar**. Usa **Ctrl+Z** para deshacer el plan en el proyecto. Si incluiste una exportación, el editor te pide el destino con el diálogo habitual.

Ejemplos de instrucciones

- «Conserva del segundo 3 al 15 y baja el volumen del primer clip al 45 %.»
- «Superpone el video que seleccioné a partir del segundo 2. Pon la capa en el centro al 35 % de tamaño».
- «Genera subtítulos en español con Whisper Small, aplica el estilo Minimalista y súbelos al 30 %.»
- «Genera subtítulos en español usando solo la pista Voz». También puedes seleccionar un bloque de audio en la línea de tiempo y pedir «Genera subtítulos de esta pista».

El plan trabaja con medios importados. La exportación usa el formato elegido en el editor y el destino que seleccionas. Un MP4 ya exportado es un archivo independiente del historial del proyecto. Desactiva el asistente con su casilla cuando quieras.

## Voz, fondo y motores

**Componentes y dependencias** administra Whisper Tiny, Base, Small y Medium, además de PP-HumanSeg. Small es el valor inicial. Tiny y Medium se descargan desde sus controles. Qwen propone operaciones. Whisper transcribe y PP-HumanSeg recorta el fondo.

El motor recibe la instrucción, una referencia breve de las operaciones y controles del editor y, al proponer cambios, un inventario acotado del proyecto. El inventario usa identificadores, nombres de medios y tiempos. Para preguntar por un control, escribe por ejemplo «¿Cómo subo los subtítulos con el mouse?» y pulsa **Preguntar cómo hacerlo**. Esa opción funciona también sin un proyecto abierto. La referencia está incluida en la aplicación. Los manuales PDF son documentos de consulta para la persona. El adaptador de Ollama exige un modelo GGUF local y solicita una respuesta JSON estructurada por loopback. [Salidas estructuradas de Ollama](https://docs.ollama.com/capabilities/structured-outputs).

Para añadir otro motor, implementa el contrato `LocalEngine` y registra su constructor en `ENGINES`. El catálogo de operaciones, la validación del plan y los comandos de edición están en `assistant_plan.py`. La interfaz de gestión distingue el catálogo portable de Ollama del contrato común de detección, generación y descarga.
