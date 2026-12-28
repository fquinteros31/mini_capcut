"""Build the Spanish Windows and editing manuals using ReportLab."""

from pathlib import Path

import reportlab
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate


FONT_DIR = Path(reportlab.__file__).parent / "fonts"
VERSION = "0.14.0"
pdfmetrics.registerFont(TTFont("Vera", str(FONT_DIR / "Vera.ttf")))
pdfmetrics.registerFont(TTFont("Vera-Bold", str(FONT_DIR / "VeraBd.ttf")))
pdfmetrics.registerFontFamily("Vera", normal="Vera", bold="Vera-Bold")

INK = colors.HexColor("#142635")
MUTED = colors.HexColor("#425565")
ACCENT = colors.HexColor("#006B62")
LINE = colors.HexColor("#CFDCD9")

LABEL = ParagraphStyle("label", fontName="Vera-Bold", fontSize=10, leading=13,
                       textColor=ACCENT, spaceAfter=10)
TITLE = ParagraphStyle("title", fontName="Vera-Bold", fontSize=32, leading=36,
                       textColor=INK, spaceAfter=12)
INTRO = ParagraphStyle("intro", fontName="Vera", fontSize=12, leading=18, textColor=MUTED, spaceAfter=23)
HEADING = ParagraphStyle("heading", fontName="Vera-Bold", fontSize=15, leading=19,
                         textColor=INK, spaceBefore=10, spaceAfter=5, keepWithNext=True)
BODY = ParagraphStyle("body", fontName="Vera", fontSize=10.5, leading=15.5, textColor=INK, spaceAfter=9)


def page(label, title, intro, sections):
    story = [Paragraph(label, LABEL), Paragraph(title, TITLE), Paragraph(intro, INTRO)]
    for heading, paragraphs in sections:
        story.append(Paragraph(heading, HEADING))
        story.extend(Paragraph(paragraph, BODY) for paragraph in paragraphs)
    return story


def footer(canvas, document):
    width, height = A4
    canvas.saveState()
    canvas.setFillColor(colors.white)
    canvas.rect(0, 0, width, height, fill=1, stroke=0)
    canvas.setStrokeColor(LINE)
    canvas.line(48, 47, width - 48, 47)
    canvas.setFillColor(MUTED)
    canvas.setFont("Vera", 9)
    canvas.drawString(48, 31, f"Mi Video Studio  /  {VERSION}")
    canvas.drawRightString(width - 48, 31, f"{document.page}")
    canvas.restoreState()


def installation():
    return page("GUÍA DE INSTALACIÓN", "Instala Mi Video Studio",
                "Para Windows 10 u 11 de 64 bits. El editor y el motor de IA vienen incluidos.",
                [
                    ("Usar el instalador", [
                        f"Abre <b>MiVideoStudio_{VERSION}_Setup.exe</b> y sigue el asistente. Elige una carpeta dedicada "
                        "al programa. La instalación se hace para tu cuenta de Windows y añade un acceso al "
                        "menú Inicio. El instalador de esta versión carece de firma digital.",
                    ]),
                    ("Usar la versión portable", [
                        f"Extrae por completo <b>MiVideoStudio_{VERSION}_Portable.zip</b> a una carpeta donde puedas "
                        "guardar archivos. Dentro de <b>MiVideoStudio</b>, abre <b>MiVideoStudio.exe</b>. "
                        "Conserva sus subcarpetas y el archivo <b>portable.flag</b>. La configuración y los "
                        "componentes descargados se guardan en <b>datos</b>.",
                    ]),
                    ("Preparar FFmpeg y los modelos", [
                        "<b>Preparar Mi Video Studio</b> aparece si faltan componentes. Pulsa "
                        "<b>Instalar pendientes</b> y espera a que se habilite <b>Abrir editor</b>. La "
                        "lista incluye FFmpeg, FFprobe, el motor de IA, Whisper Small, Whisper Base y PP-HumanSeg.",
                        "Si FFmpeg y FFprobe ya están disponibles, <b>Abrir solo para editar</b> permite entrar "
                        "sin modelos de IA y preparar los componentes más adelante desde <b>Componentes y dependencias</b>.",
                        "Si ya tienes FFmpeg, selecciónalo con <b>Buscar FFmpeg</b>. Pulsa "
                        "<b>Usar modelos existentes</b> y selecciona la carpeta de otra copia para reutilizarlos "
                        "sin copiarlos. Después puedes trabajar sin conexión.",
                        "<b>Componentes y dependencias</b> muestra el estado, la versión, la licencia y la última "
                        "prueba de cada componente, y permite verificar o reparar solo lo elegido sin escribir en "
                        "una carpeta de modelos vinculada.",
                        "Para usar el asistente opcional, abre <b>Asistente local</b> y entra en "
                        "<b>Motor y modelos</b>. Usa <b>Detectar e iniciar</b> si instalaste Ollama. "
                        "Si falta, <b>Instalar o reparar Ollama</b> te muestra el tamaño antes de descargar.",
                    ]),
                    ("Actualizar y conservar tus datos", [
                        "Cierra el editor antes de actualizarlo. Instala la versión nueva en la misma carpeta. "
                        "Para desinstalarlo, usa la opción de Windows o abre <b>Desinstalar.exe</b>. "
                        "Los datos del programa se conservan en <b>%LOCALAPPDATA%\\MiVideoStudio</b>. "
                        "En el portable, conserva la carpeta <b>datos</b> al cambiar de versión.",
                        "En <b>Más → Traslado sin internet…</b> puedes exportar e importar modelos o preferencias "
                        "portables entre equipos sin red. <b>Más → Actualización local…</b> revisa un paquete, "
                        "muestra versión, cambios, espacio y recuperación, y conserva la versión anterior si falla.",
                        "En <b>Más → Diagnóstico y soporte…</b> reúne versiones, modelos, errores recientes y pruebas "
                        "locales sin enviar datos. <b>Más → Espacio y mantenimiento…</b> permite liberar solo "
                        "elementos regenerables seleccionados y protege proyectos, medios y recuperaciones.",
                        "Mantén tus archivos <b>.mvs</b> junto con los videos, imágenes y audios que usan. "
                        "Si cambias sus rutas, el editor te pedirá que localices los medios.",
                    ]),
                ])


def user_guide():
    first = page("MANUAL DE USUARIO", "Del primer clip al MP4",
                 "Recorta clips, ajusta la imagen y exporta tu montaje.",
                 [
                     ("Importar y editar en la línea de tiempo", [
                         "Arrastra desde <b>Medios</b> o elige el destino con clic derecho. Usa <b>Ctrl + clic</b> "
                         "en la línea de tiempo, arrastra un bloque para mover el grupo o pulsa <b>Supr</b> para quitarlo.",
                         "Acerca o aleja la regla con <b>+</b> y <b>−</b>. Desplázate con la barra horizontal "
                         "y pulsa <b>Todo</b> para recuperar la vista completa.",
                         "Arrastra un borde hacia dentro para acortar un video o audio. También puedes marcar "
                         "un punto con la regla y usar <b>Recortar</b> para eliminar a un lado en un bloque "
                         "o en todas las pistas. Para dividir un clip, pulsa <b>Ctrl+B</b>.",
                     ]),
                     ("Ajustar imagen y añadir transiciones", [
                         "Selecciona el clip y abre <b>Imagen y transición</b>. Ajusta brillo, contraste y "
                         "saturación. Para pasar al siguiente clip, elige fundido, fundido a negro o "
                         "barrido. La duración aplicada aparece en el cuadro de diálogo y depende del "
                         "recorte de ambos clips. El audio se mezcla durante la transición.",
                         "Cada transición solapa dos clips y acorta el montaje. Comprueba los tiempos de "
                         "las superposiciones, música, títulos y subtítulos después de cambiarla.",
                     ]),
                     ("Reproducir y exportar", [
                         "Elige la relación de aspecto, resolución y frecuencia de la salida en "
                         "<b>Lienzo</b>. <b>Reproducir original</b> muestra el archivo del clip. "
                         "<b>Reproducir edición</b> genera la vista previa cuando hace falta. "
                         "Con <b>Exportar MP4</b>, revisa la edición y la carpeta de salida. <b>Esc</b> cierra la pantalla completa.",
                         "En <b>Perfiles de exportación</b>, elige un formato o guarda tus ajustes "
                         "para reutilizarlos en otros proyectos.",
                         "En <b>Codificador MP4</b>, elige <b>Intel Quick Sync</b> para usar un "
                         "dispositivo compatible. El editor usa <b>CPU</b> si Quick Sync falla.",
                         "En <b>Proyecto</b>, usa <b>Exportar por lotes</b> para elegir varios proyectos "
                         "guardados, un perfil y una carpeta de destino. Puedes reintentar los que tengan error.",
                         "En <b>Proyecto → Exportar audio WAV…</b> elige la mezcla, el video principal o una pista "
                         "y un intervalo con tiempos o marcadores.",
                     ]),
                     ("Guardar y recuperar proyectos", [
                         "En <b>Proyecto</b>, guarda la edición como <b>.mvs</b> con <b>Ctrl+S</b>. El "
                         "menú ofrece proyectos recientes y recuperación. Usa <b>Ctrl+Z</b> para deshacer "
                         "y <b>Ctrl+Y</b> para rehacer.",
                         "Los proyectos nuevos guardan el flujo de audio elegido por medio en la versión 35 y "
                         "siguen abriendo los formatos anteriores.",
                         "Usa las barras verticales para recorrer los paneles y el editor.",
                     ]),
                 ])
    second = page("MANUAL DE USUARIO", "Capas, audio y subtítulos",
                  "Superpone medios, añade música, transcribe voz y quita fondos.",
                  [
                      ("Superposiciones y memes", [
                          "Selecciona un video o imagen en <b>Medios</b> y pulsa <b>Añadir superposición</b>. "
                          "Usa <b>Editar sobre el video</b> para mover capas o textos y cambia el tamaño desde la esquina.",
                          "Selecciona el clip verde en <b>Superposición</b> y activa <b>Eliminar fondo verde</b>. "
                          "En la biblioteca, guarda <b>Quitar fondo verde al añadir</b> o elige el fondo con clic derecho.",
                      ]),
                      ("Música, títulos y plantillas", [
                          "Arrastra a una fila de <b>Audio</b> para añadir un clip o a <b>Nueva pista de audio</b> "
                          "para separarlo. Divide con <b>Ctrl+B</b>. La onda ayuda a ubicar pausas. "
                          "Ajusta los fundidos por clip y el volumen, silencio y bloqueo por pista.",
                          "En <b>Mezclador de audio…</b> revisa pico y sonoridad, activa la normalización, "
                          "reduce ruido o atenúa la música con la voz. <b>Quitar silencios…</b> propone "
                          "tramos a eliminar y <b>Separar audio del clip</b> crea una pista nueva.",
                          "En <b>Títulos y precios</b>, elige un <b>Diseño</b> por texto o añade una plantilla. "
                          "Arrastra un borde del bloque para ajustar la duración o usa <b>Todo el video</b>. "
                          "Haz doble clic en un texto para editarlo. Usa <b>Ctrl+D</b> para duplicar un texto o una capa.",
                          "Los perfiles de marca guardan paleta, tipografía, estilo y logo; sus plantillas "
                          "insertan textos y logo como un paso que se puede deshacer.",
                      ]),
                      ("Subtítulos y flujos de audio", [
                          "En <b>Editar subtítulos</b>, ajusta los tiempos o importa un archivo SRT, VTT "
                          "o ASS. Usa buscar y reemplazar, dividir o unir filas, escuchar el tramo elegido "
                          "y revisar la legibilidad. En <b>Herramientas de IA</b>, usa "
                          "<b>Generar subtítulos automáticos</b> y elige el video principal, una pista de voz "
                          "o la mezcla. Para transcribir una pista directamente, haz clic derecho en su bloque de audio.",
                          "Pulsa <b>Mover subtítulos</b> en el monitor y arrastra el texto hacia arriba "
                          "o abajo en el fotograma pausado. La altura se aplica a todos los subtítulos "
                          "del proyecto. Usa <b>Volver al video</b> para salir o ajusta el número en "
                          "<b>Editar subtítulos</b> con <b>Altura desde abajo</b>.",
                          "Usa <b>Alinear transcripción</b> para sincronizar un texto propio con la voz de "
                          "un montaje de hasta 29,5 segundos. Puedes mostrar una palabra a la vez o "
                          "resaltar la palabra activa dentro de la frase.",
                          "Si un video o audio tiene varios flujos, <b>Flujo de audio</b> aparece en "
                          "<b>Lienzo</b>, <b>Superposición</b> y <b>Audio</b>. La elección se aplica a todas "
                          "las referencias del medio, a la vista previa y a la exportación.",
                      ]),
                      ("Quitar el fondo de una persona", [
                          "Selecciona el video y usa <b>Herramientas de IA</b> &gt; "
                          "<b>Quitar fondo de una persona</b>. Añade el resultado al montaje como capa "
                          "o usa <b>Guardar video transparente</b> para exportar un WebM con alfa y audio.",
                          "El recorte se guarda en la caché y se reutiliza sin volver a segmentar. "
                          "También puedes exportar una secuencia PNG con alfa o invertir un clip.",
                      ]),
                      ("Asistente local", [
                          "Activa <b>Asistente local</b>. Usa <b>Proponer cambios</b> para preparar el plan y "
                          "<b>Confirmar y aplicar</b> para ejecutarlo. Consulta la guía con <b>Preguntar cómo hacerlo</b>.",
                      ]),
                  ])
    return first + [PageBreak()] + second


def main():
    destination = Path(__file__).resolve().parents[1] / "dist"
    destination.mkdir(exist_ok=True)
    for name, title, content in (
        ("Manual_Instalacion.pdf", "Manual de instalación de Mi Video Studio", installation()),
        ("Manual_Usuario.pdf", "Manual de usuario de Mi Video Studio", user_guide()),
    ):
        document = SimpleDocTemplate(str(destination / name), pagesize=A4, title=title,
                                     author="Mi Video Studio", leftMargin=48, rightMargin=48,
                                     topMargin=48, bottomMargin=62)
        document.build(content, onFirstPage=footer, onLaterPages=footer)


if __name__ == "__main__":
    main()
