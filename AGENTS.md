# Mi Video Studio

- Al iniciar, lee `PROJECT_STATE.md` hasta el encabezado **Historial de desarrollo**. Consulta solo las secciones de `prompt.md`, `PLAN_MEJORAS.md` y del historial que correspondan a la tarea.
- Ubica el cambio con `git status --short`, `git diff --stat` y búsquedas acotadas con `rg`. Busca primero en `mi_video_studio/` y en las pruebas relacionadas de `tests/`. Para la interfaz, empieza en `mi_video_studio/ui/`. Consulta `docs/`, `scripts/` y `packaging/` cuando el cambio los afecte.
- Lee funciones y rangos relevantes, limita la salida de los comandos y revisa el diff de los archivos que cambies. Omite en búsquedas generales `.venv/`, `.components/`, `.cache/`, `.library/`, `.derived/`, `build/`, `dist/` y las carpetas locales de proyectos, medios y exportaciones. Evita `rg --no-ignore` y los inventarios recursivos en la raíz.
- Antes de publicar, revisa los archivos preparados con `git diff --cached --stat` y busca credenciales, rutas personales y datos privados en el contenido preparado. Revisa cualquier excepción nueva a `.gitignore` y evita forzar la inclusión de archivos ignorados.
- Trabaja por fases. Mantén proyectos, medios originales, caché, modelos y exportaciones en rutas separadas. Nunca escribas sobre un medio original.
- Usa procesamiento local y evita dependencias redundantes. Solicita autorización antes de instalar dependencias o hacer cambios de sistema.
- Conserva la lógica multimedia independiente de la interfaz. Emplea procesos con listas de argumentos, verifica sus resultados y evita bloquear la interfaz.
- Por defecto, separa implementación y pruebas en dos solicitudes para que el usuario pueda cambiar de modelo. Si pide ambas en la misma solicitud, hazlas juntas.
- En la solicitud de implementación, aplica los cambios y revisa el diff. Deja la creación, actualización y ejecución de pruebas automáticas y las comprobaciones manuales para cuando el usuario pida probar. No las inicies automáticamente en el siguiente turno.
- Al cerrar cada sesión, actualiza `PROJECT_STATE.md`. Si quedan cambios sin probar, indica qué cambió, qué casos faltan y qué comandos o archivos de prueba conviene usar. Resume los pendientes en la respuesta final.
- En la solicitud de pruebas, retoma los pendientes, añade o ajusta los casos necesarios y comprueba las funciones afectadas con medios pequeños y originales cuando corresponda. Corrige los fallos menores relacionados y repite las pruebas afectadas en esa misma solicitud. Registra los resultados y lo que quede pendiente.
- Durante el desarrollo, prueba desde el código fuente. Genera o actualiza el portable, el instalador, el ZIP de código fuente y los manuales solo cuando el usuario lo pida expresamente.
- Usa Git para el historial del código. Evita crear copias de archivos fuente o carpetas de respaldo por cada cambio. Conserva las copias de recuperación de los proyectos del editor.
- Genera solo las muestras necesarias para verificar el cambio y reutilízalas cuando sirvan. Para las pruebas nuevas, usa un directorio temporal por ejecución, conserva únicamente los resultados necesarios para diagnosticar un fallo y retira los temporales de esa ejecución tras verificar sus resultados.
- No coordines dos agentes de desarrollo simultáneos sobre los mismos archivos.
