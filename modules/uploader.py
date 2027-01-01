"""
Subida de videos a YouTube usando YouTube Data API v3, con autenticación
OAuth 2.0 (flujo de aplicación instalada).
"""

import http.client
import mimetypes
import re
import socket
import ssl
import time
from pathlib import Path
from typing import Callable, Optional

import google.auth.transport.requests
from google.auth.exceptions import RefreshError, TransportError
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload
from rich.progress import (
    BarColumn,
    DownloadColumn,
    Progress,
    TimeElapsedColumn,
    TransferSpeedColumn,
)

from modules import config
from modules.errores import ErrorArchivoNoEncontrado, ErrorConfiguracion, ErrorSubidaYouTube

# Callback de progreso: recibe (bytes_subidos, bytes_totales). Lo usa la
# interfaz gráfica para actualizar su propia barra de progreso; la interfaz
# de terminal no lo necesita porque usa la barra de 'rich' directamente.
CallbackProgreso = Callable[[int, int], None]

# Callback de reintento: recibe un mensaje de texto describiendo el corte de
# conexión y el intento actual, para que la interfaz gráfica pueda mostrarlo.
CallbackReintento = Callable[[str], None]

# Tamaño de cada fragmento al subir el video (8 MB). Con esto la subida se
# hace por partes y se puede mostrar una barra de progreso real, en vez de
# bloquearse en una sola llamada sin señal de avance (crítico para archivos
# de varios GB, donde la subida puede tardar bastante).
TAMANO_FRAGMENTO_BYTES = 8 * 1024 * 1024

# Errores transitorios de red: en subidas de varios GB es normal que la
# conexión se corte a mitad de camino (wifi, ISP, etc.). La subida es
# resumible, así que reintentar el fragmento que falló es más barato que
# perder todo el progreso y obligar a reiniciar desde cero.
ERRORES_RED_REINTENTABLES = (
    ConnectionError,
    ConnectionResetError,
    TimeoutError,
    ssl.SSLError,
    socket.timeout,
    http.client.IncompleteRead,
    http.client.BadStatusLine,
)
MAX_REINTENTOS = 10
ESPERA_MAXIMA_SEGUNDOS = 60


def _obtener_credenciales() -> Credentials:
    """Obtiene credenciales OAuth válidas, reutilizando el token guardado si existe.

    En el primer uso abre el navegador para que el usuario autorice la app.
    En usos posteriores reutiliza token.json y lo refresca automáticamente.
    """
    credenciales = None
    ruta_token = config.YOUTUBE_TOKEN_FILE

    if ruta_token.exists():
        credenciales = Credentials.from_authorized_user_file(str(ruta_token), config.YOUTUBE_SCOPES)

    if not credenciales or not credenciales.valid:
        if credenciales and credenciales.expired and credenciales.refresh_token:
            try:
                credenciales.refresh(google.auth.transport.requests.Request())
            except RefreshError:
                credenciales = None
            except TransportError as error:
                raise ErrorSubidaYouTube(
                    f"No se pudo conectar con Google para renovar la sesión: {error}"
                ) from error

        if not credenciales:
            ruta_secrets = config.DIR_RAIZ / config.YOUTUBE_CLIENT_SECRETS_FILE
            flujo = InstalledAppFlow.from_client_secrets_file(
                str(ruta_secrets), config.YOUTUBE_SCOPES
            )
            credenciales = flujo.run_local_server(port=0)

        ruta_token.write_text(credenciales.to_json(), encoding="utf-8")

    return credenciales


def _construir_servicio():
    """Crea el cliente de la YouTube Data API ya autenticado."""
    credenciales = _obtener_credenciales()
    return build(
        config.YOUTUBE_API_SERVICE_NAME,
        config.YOUTUBE_API_VERSION,
        credentials=credenciales,
    )


def leer_pie_descripcion() -> str:
    """Lee el texto fijo que se añade al final de cada descripción.

    Viene de config.RUTA_PIE_DESCRIPCION. Las líneas que empiezan con '//'
    son comentarios y se ignoran. Si el archivo no existe, devuelve "".
    """
    ruta = config.RUTA_PIE_DESCRIPCION
    if not ruta.exists():
        return ""
    try:
        lineas = ruta.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise ErrorConfiguracion(f"No se pudo leer '{ruta.name}': {error}") from error
    return "\n".join(l for l in lineas if not l.lstrip().startswith("//")).strip()


def construir_hashtags(etiquetas: list[str]) -> list[str]:
    """Convierte las etiquetas más relevantes en pocos hashtags cortos y limpios.

    Quita espacios y puntuación (apóstrofos, guiones, etc.) que cortarían el
    hashtag, descarta los muy largos o repetidos y se queda con
    config.MAX_HASHTAGS (YouTube muestra solo los 3 primeros sobre el título).
    """
    hashtags: list[str] = []
    vistos: set[str] = set()
    for etiqueta in etiquetas:
        limpio = re.sub(r"[\W_]", "", etiqueta)  # \W respeta letras con tilde
        if not limpio or len(limpio) > config.MAX_LARGO_HASHTAG or limpio.lower() in vistos:
            continue
        vistos.add(limpio.lower())
        hashtags.append(f"#{limpio}")
        if len(hashtags) == config.MAX_HASHTAGS:
            break
    return hashtags


def construir_descripcion_final(descripcion: str, etiquetas: list[str]) -> str:
    """Devuelve la descripción tal como se publica: texto + pie fijo + hashtags."""
    partes = [descripcion.strip()]
    pie = leer_pie_descripcion()
    if pie:
        partes.append(pie)
    hashtags = " ".join(construir_hashtags(etiquetas))
    if hashtags:
        partes.append(hashtags)
    return "\n\n".join(partes)


def _largo_etiquetas(etiquetas: list[str]) -> int:
    """Largo de las etiquetas como lo cuenta YouTube: comas entre ellas y
    comillas alrededor de las que tienen espacios."""
    total = sum(len(e) + (2 if " " in e else 0) for e in etiquetas)
    return total + max(len(etiquetas) - 1, 0)


def problemas_metadatos(
    titulo: str,
    descripcion: str,
    etiquetas: list[str],
    ruta_miniatura: Optional[Path] = None,
) -> list[str]:
    """Revisa los límites de YouTube y devuelve la lista de problemas (vacía si todo está bien).

    La descripción se mide ya con el pie fijo y los hashtags incluidos.
    """
    problemas = []

    if not titulo.strip():
        problemas.append("El título está vacío.")
    elif len(titulo) > config.MAX_CARACTERES_TITULO:
        problemas.append(
            f"El título tiene {len(titulo)} caracteres (máximo {config.MAX_CARACTERES_TITULO})."
        )

    descripcion_final = construir_descripcion_final(descripcion, etiquetas)
    bytes_descripcion = len(descripcion_final.encode("utf-8"))
    if bytes_descripcion > config.MAX_BYTES_DESCRIPCION:
        problemas.append(
            f"La descripción final (con pie y hashtags) ocupa {bytes_descripcion} bytes "
            f"(máximo {config.MAX_BYTES_DESCRIPCION}). Acórtala o quita etiquetas."
        )

    for campo, texto in (("El título", titulo), ("La descripción", descripcion_final)):
        if "<" in texto or ">" in texto:
            problemas.append(f"{campo} contiene '<' o '>', que YouTube no permite.")

    largo_tags = _largo_etiquetas(etiquetas)
    if largo_tags > config.MAX_CARACTERES_ETIQUETAS:
        problemas.append(
            f"Las etiquetas suman {largo_tags} caracteres "
            f"(máximo {config.MAX_CARACTERES_ETIQUETAS}). Quita o acorta algunas."
        )

    # El peso de la miniatura no se revisa aquí: si pasa de 2 MB,
    # subir_miniatura la comprime automáticamente (comprimir_miniatura).

    return problemas


def validar_metadatos(
    titulo: str,
    descripcion: str,
    etiquetas: list[str],
    ruta_miniatura: Optional[Path] = None,
) -> None:
    """Lanza ErrorSubidaYouTube con todos los problemas si algo supera los límites."""
    problemas = problemas_metadatos(titulo, descripcion, etiquetas, ruta_miniatura)
    if problemas:
        raise ErrorSubidaYouTube(
            "Hay que corregir esto antes de subir:\n- " + "\n- ".join(problemas)
        )


def subir_video(
    ruta_video: Path,
    titulo: str,
    descripcion: str,
    etiquetas: list[str],
    privacidad: str = config.PRIVACIDAD_POR_DEFECTO,
    categoria: str = "general",
    on_progreso: Optional[CallbackProgreso] = None,
    on_reintento: Optional[CallbackReintento] = None,
) -> str:
    """Sube un video a YouTube y devuelve su videoId.

    Si se pasan on_progreso/on_reintento, se usan para reportar avance en vez
    de la barra de 'rich' (así lo usa la interfaz gráfica); si se omiten, se
    muestra una barra de progreso en la terminal (comportamiento de main.py).

    Lanza ErrorArchivoNoEncontrado, ErrorConfiguracion o ErrorSubidaYouTube
    con un mensaje claro ante errores de autenticación, cuota excedida o
    problemas de red, en vez de propagar la excepción cruda.
    """
    if not ruta_video.exists():
        raise ErrorArchivoNoEncontrado(f"No se encontró el archivo de video en '{ruta_video}'.")

    validar_metadatos(titulo, descripcion, etiquetas)
    descripcion_con_hashtags = construir_descripcion_final(descripcion, etiquetas)

    cuerpo_peticion = {
        "snippet": {
            "title": titulo,
            "description": descripcion_con_hashtags,
            "tags": etiquetas,
            "categoryId": config.CATEGORIAS_YOUTUBE.get(
                categoria, config.CATEGORIA_YOUTUBE_POR_DEFECTO
            ),
        },
        "status": {
            "privacyStatus": privacidad,
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(
        str(ruta_video), chunksize=TAMANO_FRAGMENTO_BYTES, resumable=True, mimetype="video/*"
    )

    try:
        servicio = _construir_servicio()
        peticion = servicio.videos().insert(
            part="snippet,status",
            body=cuerpo_peticion,
            media_body=media,
        )
        respuesta = _ejecutar_subida_con_reintentos(
            peticion, ruta_video, on_progreso, on_reintento
        )
    except FileNotFoundError as error:
        raise ErrorConfiguracion(
            f"No se encontró el archivo de credenciales OAuth "
            f"'{config.YOUTUBE_CLIENT_SECRETS_FILE}'. Revisa el README.md."
        ) from error
    except HttpError as error:
        raise ErrorSubidaYouTube(
            f"Error de la YouTube Data API ({error.resp.status}): {error}"
        ) from error
    except (OSError, TransportError, http.client.HTTPException) as error:
        raise ErrorSubidaYouTube(f"Error de red durante la subida: {error}") from error

    return respuesta["id"]


def _ejecutar_subida_con_reintentos(
    peticion,
    ruta_video: Path,
    on_progreso: Optional[CallbackProgreso],
    on_reintento: Optional[CallbackReintento],
) -> dict:
    """Ejecuta una petición de subida resumible, con reintentos ante cortes de red.

    Sube el archivo en fragmentos (en vez de una sola llamada bloqueante) para
    poder reportar avance real — necesario en archivos de varios GB, donde una
    subida sin progreso visible parece "trabada" aunque esté avanzando.

    Si un fragmento falla por un corte de conexión transitorio, reintenta ese
    mismo fragmento con espera creciente en vez de abortar toda la subida:
    en archivos de varios GB es normal que la red falle a mitad de camino,
    y la API de YouTube permite retomar la subida justo donde se quedó.

    Si se pasan callbacks (modo GUI), se usan para reportar avance/reintentos.
    Si no (modo terminal), se muestra una barra de progreso con 'rich'.
    """
    tamano_total = ruta_video.stat().st_size

    if on_progreso is not None:
        return _bucle_subida(
            peticion,
            tamano_total,
            on_progreso=on_progreso,
            on_reintento=on_reintento or (lambda _mensaje: None),
        )

    with Progress(
        "[progress.description]{task.description}",
        BarColumn(),
        DownloadColumn(),
        TransferSpeedColumn(),
        TimeElapsedColumn(),
    ) as progreso:
        tarea = progreso.add_task("Subiendo video...", total=tamano_total)

        def _reportar_progreso(subido: int, _total: int) -> None:
            progreso.update(tarea, completed=subido)

        def _reportar_reintento(mensaje: str) -> None:
            progreso.console.print(f"[yellow]{mensaje}[/yellow]")

        respuesta = _bucle_subida(
            peticion, tamano_total, _reportar_progreso, _reportar_reintento
        )
        progreso.update(tarea, completed=tamano_total)

    return respuesta


def _bucle_subida(
    peticion,
    tamano_total: int,
    on_progreso: CallbackProgreso,
    on_reintento: CallbackReintento,
) -> dict:
    """Bucle de subida por fragmentos compartido entre el modo terminal y GUI."""
    respuesta = None
    intentos_fallidos = 0
    max_subido = 0

    while respuesta is None:
        try:
            estado, respuesta = peticion.next_chunk()
        except ERRORES_RED_REINTENTABLES as error:
            intentos_fallidos += 1
            if intentos_fallidos > MAX_REINTENTOS:
                raise ErrorSubidaYouTube(
                    f"Se perdió la conexión repetidamente y se agotaron los "
                    f"{MAX_REINTENTOS} reintentos: {error}"
                ) from error

            espera = min(2**intentos_fallidos, ESPERA_MAXIMA_SEGUNDOS)
            on_reintento(
                f"Se cortó la conexión ({error}). "
                f"Reintentando en {espera}s (intento {intentos_fallidos}/{MAX_REINTENTOS})..."
            )
            time.sleep(espera)
            continue
        except HttpError as error:
            if error.resp.status not in (500, 502, 503, 504):
                raise ErrorSubidaYouTube(
                    f"Error de la YouTube Data API ({error.resp.status}): {error}"
                ) from error
            intentos_fallidos += 1
            if intentos_fallidos > MAX_REINTENTOS:
                raise ErrorSubidaYouTube(
                    f"El servidor de YouTube siguió fallando tras "
                    f"{MAX_REINTENTOS} reintentos: {error}"
                ) from error

            espera = min(2**intentos_fallidos, ESPERA_MAXIMA_SEGUNDOS)
            on_reintento(
                f"Error temporal del servidor de YouTube ({error.resp.status}). "
                f"Reintentando en {espera}s (intento {intentos_fallidos}/{MAX_REINTENTOS})..."
            )
            time.sleep(espera)
            continue

        intentos_fallidos = 0
        if estado:
            max_subido = max(max_subido, estado.resumable_progress)
            on_progreso(max_subido, tamano_total)

    on_progreso(tamano_total, tamano_total)
    return respuesta


def comprimir_miniatura(ruta_miniatura: Path) -> Path:
    """Crea una copia JPG de la miniatura que pese menos del límite de YouTube.

    Si es más grande que 1280x720 la reduce a ese tamaño (el recomendado por
    YouTube) y baja la calidad JPG poco a poco hasta que quepa. La copia se
    guarda en salidas/ y el archivo original no se modifica.
    """
    # Import local: QImage no necesita una ventana abierta y así la
    # interfaz de terminal no carga Qt si no hay que comprimir nada.
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
    from PySide6.QtGui import QImage

    imagen = QImage(str(ruta_miniatura))
    if imagen.isNull():
        raise ErrorSubidaYouTube(f"No se pudo abrir la miniatura '{ruta_miniatura.name}'.")

    if imagen.width() > 1280 or imagen.height() > 720:
        imagen = imagen.scaled(
            1280, 720, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    # JPG no tiene transparencia: se aplana sobre fondo opaco.
    imagen = imagen.convertToFormat(QImage.Format.Format_RGB32)

    for calidad in (95, 90, 85, 80, 75, 70, 60, 50):
        datos = QByteArray()
        buffer = QBuffer(datos)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        imagen.save(buffer, "JPG", calidad)
        buffer.close()
        if datos.size() <= config.MAX_BYTES_MINIATURA:
            config.DIR_SALIDAS.mkdir(exist_ok=True)
            ruta_salida = config.DIR_SALIDAS / f"{ruta_miniatura.stem}_youtube.jpg"
            try:
                ruta_salida.write_bytes(bytes(datos))
            except OSError as error:
                raise ErrorSubidaYouTube(
                    f"No se pudo guardar la miniatura comprimida: {error}"
                ) from error
            return ruta_salida

    raise ErrorSubidaYouTube(
        "No se pudo reducir la miniatura por debajo de 2 MB. Prueba exportarla como JPG."
    )


def subir_miniatura(video_id: str, ruta_miniatura: Path) -> None:
    """Sube una imagen como miniatura personalizada de un video ya subido.

    Requiere que el canal tenga la verificación de teléfono habilitada en
    YouTube; si no la tiene, la API devuelve un error que se relanza aquí
    con un mensaje explicativo en vez de propagarlo crudo.
    """
    if not ruta_miniatura.exists():
        raise ErrorArchivoNoEncontrado(
            f"No se encontró la imagen de miniatura en '{ruta_miniatura}'."
        )

    if ruta_miniatura.stat().st_size > config.MAX_BYTES_MINIATURA:
        ruta_miniatura = comprimir_miniatura(ruta_miniatura)

    tipo_mime, _ = mimetypes.guess_type(ruta_miniatura.name)
    if tipo_mime not in ("image/jpeg", "image/png"):
        raise ErrorSubidaYouTube(
            f"Formato de miniatura no soportado ('{ruta_miniatura.suffix}'). Usa JPG o PNG."
        )
    media = MediaFileUpload(str(ruta_miniatura), mimetype=tipo_mime)

    try:
        servicio = _construir_servicio()
        servicio.thumbnails().set(videoId=video_id, media_body=media).execute()
    except HttpError as error:
        raise ErrorSubidaYouTube(
            f"Error al subir la miniatura ({error.resp.status}): {error}\n"
            "Nota: subir miniaturas personalizadas requiere tener la verificación "
            "de teléfono habilitada en YouTube (Configuración del canal → Función avanzada)."
        ) from error
    except (OSError, TransportError, http.client.HTTPException) as error:
        raise ErrorSubidaYouTube(f"Error de red al subir la miniatura: {error}") from error
