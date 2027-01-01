"""
Plantillas de prompts para la generación de metadatos con Claude,
separadas por categoría de video.

Cada plantilla recibe la descripción del video escrita por el usuario
y debe devolver un prompt completo listo para enviar a la API.
El formato de salida esperado es idéntico en todas las categorías
para que ai_generator.py pueda parsear la respuesta de forma genérica.
"""

FORMATO_SALIDA = """
Responde ÚNICAMENTE en este formato exacto, sin texto adicional antes o después:

## TITULO
(un solo título siguiendo el FORMATO DEL TÍTULO indicado arriba, máximo 100 caracteres)

## DESCRIPCION
(2-4 párrafos cortos siguiendo las REGLAS DE VOZ indicadas arriba)

## ETIQUETAS
(exactamente 15 etiquetas separadas por comas, sin el símbolo #, ordenadas de más a menos relevante.
Las primeras 4 deben ser cortas (1-3 palabras) porque se usan como hashtags.
NO incluyas años (2024, 2025, etc.) salvo que el creador los mencione.)

## MINIATURA
(sugerencia breve de qué mostrar en la miniatura: composición, texto sugerido, emoción a transmitir)
"""

# Reglas comunes para que la descripción suene a una persona real y no a
# una plantilla de marketing.
REGLAS_VOZ = """REGLAS DE VOZ PARA LA DESCRIPCIÓN:
- Escribe como el propio creador, en primera persona, con tono cercano y natural,
  como si le contara el video a un amigo. Español neutro latinoamericano, tuteando
  (tienes, cuéntame, tú); nunca voseo (tenés, contame, vos).
- Empieza directamente con algo concreto del video (lo que pasó, lo que sentí),
  no con una frase genérica de introducción.
- Usa SOLO lo que dice la descripción del creador. No inventes momentos, opiniones,
  datos del juego ni reacciones que no se mencionen.
- Prohibido usar frases de relleno o cliché como: "viene cargado", "no te lo puedes
  perder", "no es la excepción", "solo lo sabrás viendo el video", "épico",
  "prepárate", "sin más preámbulos", "en el video de hoy".
- Frases cortas y variadas. Máximo 1-2 emojis en toda la descripción.
- No repitas la misma palabra en una frase (mal: "un juego donde juego como...") ni
  muletillas como "la verdad" o "bastante".
- Las palabras clave (nombre del juego, equipo, artista, lugar) deben aparecer de
  forma natural en las primeras dos líneas.
- Cierra con una pregunta o invitación simple a comentar, relacionada con el video
  (no un genérico "suscríbete y dale like").
"""

INSTRUCCION_BASE = """Eres el creador del canal de YouTube PinitoPlays y escribes tus propios títulos y descripciones.
Sabes de SEO y CTR, pero tu prioridad es sonar auténtico.

Categoría del video: {categoria_nombre}
Descripción del video (dada por el creador): {descripcion}

{contexto_categoria}

""" + REGLAS_VOZ + FORMATO_SALIDA


def _prompt_gaming(descripcion: str) -> str:
    contexto = (
        "Este es un video de gaming/gameplay.\n\n"
        "FORMATO DEL TÍTULO: GANCHO EN MAYÚSCULAS + 1 emoji - Nombre oficial completo del juego #N\n"
        "Ejemplo: EXPLORANDO LEONIDA KEYS 🐊 - Grand Theft Auto VI #2\n"
        "- El gancho (2-5 palabras) resume el momento más llamativo del episodio, sin clickbait engañoso.\n"
        "- Usa el nombre oficial completo del juego con su escritura oficial, no todo en "
        "mayúsculas (Grand Theft Auto VI, no GTA 6; Dispatch, no DISPATCH).\n"
        "- Si el creador menciona un capítulo del juego, va dentro del nombre "
        "(Poppy Playtime Chapter 3). Nunca escribas 'Chapter #N'.\n"
        "- Agrega ' #N' solo si el creador indica el número de episodio; si no, omítelo.\n"
        "En las etiquetas incluye también las variantes cortas del nombre del juego (ej. GTA 6)."
    )
    return INSTRUCCION_BASE.format(
        categoria_nombre="Gaming / Gameplay",
        descripcion=descripcion,
        contexto_categoria=contexto,
    )


def _prompt_vlog(descripcion: str) -> str:
    contexto = (
        "Este es un vlog personal.\n\n"
        "FORMATO DEL TÍTULO: GANCHO EN MAYÚSCULAS + 1 emoji - Lugar, evento o tema | VLOG\n"
        "Ejemplo: NO ESTABA LISTO PARA ESTO 🎧 - Concierto de Martin Garrix | VLOG\n"
        "- El gancho transmite la emoción o anécdota central del video.\n"
        "La descripción cuenta la experiencia como una anécdota personal."
    )
    return INSTRUCCION_BASE.format(
        categoria_nombre="Vlog personal",
        descripcion=descripcion,
        contexto_categoria=contexto,
    )


def _prompt_futbol(descripcion: str) -> str:
    contexto = (
        "Este es un video de análisis o reacción de fútbol.\n\n"
        "FORMATO DEL TÍTULO: GANCHO EN MAYÚSCULAS + 1 emoji - Equipo A vs Equipo B | Competición\n"
        "Ejemplo: QUÉ PARTIDAZO ⚽ - Saprissa vs Alajuelense | Liga Promerica\n"
        "- Si no es un partido concreto, usa el jugador, equipo o tema en lugar de 'A vs B'.\n"
        "- Incluye la competición solo si el creador la menciona.\n"
        "La descripción transmite pasión futbolera con opiniones del creador, sin inventar resultados."
    )
    return INSTRUCCION_BASE.format(
        categoria_nombre="Fútbol (análisis/reacción)",
        descripcion=descripcion,
        contexto_categoria=contexto,
    )


def _prompt_reaccion(descripcion: str) -> str:
    contexto = (
        "Este es un video de reacción.\n\n"
        "FORMATO DEL TÍTULO: GANCHO EN MAYÚSCULAS + 1 emoji - Reaccionando a <qué>\n"
        "Ejemplo: NO ME LO ESPERABA 😱 - Reaccionando al tráiler de Grand Theft Auto VI\n"
        "- Debe quedar claro a qué se reacciona.\n"
        "En la descripción no copies letras ni textos con derechos de autor."
    )
    return INSTRUCCION_BASE.format(
        categoria_nombre="Videoreacción",
        descripcion=descripcion,
        contexto_categoria=contexto,
    )


def _prompt_general(descripcion: str) -> str:
    contexto = (
        "FORMATO DEL TÍTULO: GANCHO EN MAYÚSCULAS + 1 emoji - Tema principal del video\n"
        "- Las palabras clave del tema van después del guion."
    )
    return INSTRUCCION_BASE.format(
        categoria_nombre="General",
        descripcion=descripcion,
        contexto_categoria=contexto,
    )


CONSTRUCTORES_POR_CATEGORIA = {
    "gaming": _prompt_gaming,
    "vlog": _prompt_vlog,
    "futbol": _prompt_futbol,
    "reaccion": _prompt_reaccion,
    "general": _prompt_general,
}


def construir_prompt(categoria: str, descripcion: str) -> str:
    """Construye el prompt final según la categoría del video.

    Si la categoría no está registrada, cae en la plantilla general
    en vez de fallar, ya que 'general' está pensada como categoría comodín.
    """
    constructor = CONSTRUCTORES_POR_CATEGORIA.get(categoria, _prompt_general)
    return constructor(descripcion)
