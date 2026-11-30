# -*- coding: utf-8 -*-
"""
Prueba local de una noticia completa.

Genera el video y la miniatura con el mismo motor de producción y los deja
en output/. No sube a YouTube ni a R2, y no borra esos dos archivos. Los
temporales sí se limpian al terminar, igual que en un trabajo real.

Desde la carpeta del proyecto, con el mismo .env de siempre:

    python probar_noticia.py
    python probar_noticia.py mi_noticia.json

Sin argumentos usa una noticia de ejemplo (Guterres y Palestina), con intro,
mapa, videos de Pexels y fotos de la nota. Con un JSON usa ese pedido, el
mismo que recibe POST /generate_video: article_id, youtube_title y scenes.

Hacen falta ffmpeg, ffprobe y las claves PEXELS_API_KEY y MAPBOX_API_KEY.
Si falta una clave, el mapa o Pexels de esa escena fallan y el resto sigue.
"""

import json
import os
import sys

RAIZ = os.path.dirname(os.path.abspath(__file__))

IMAGEN_NOTICIA = (
    "https://upload.wikimedia.org/wikipedia/commons/b/bd/"
    "Ant%C3%B3nio_Guterres_2013-grau.jpg"
)


def noticia_de_ejemplo():
    """Noticia real, corta, con todos los tipos de escena del noticiero."""
    return {
        "article_id": "prueba-local",
        "youtube_title": "Guterres exige reconocer a Palestina",
        "youtube_description": (
            "António Guterres pidió a los países reconocer a Palestina. "
            "Prueba local: este archivo no se publica."
        ),
        "youtube_tags": ["Guterres", "Palestina", "Naciones Unidas", "Noticias"],
        "scenes": [
            {
                "type": "intro",
                "text": "António Guterres pidió a los países reconocer a Palestina como Estado.",
                "layout_category": "sin_presentador",
                "voice": "hombre_1",
                "bgm_mood": "urgencia",
                "sfx_type": "impactos",
            },
            {
                "type": "mapa",
                "ubicacion": "Nueva York",
                "text": "La sede de las Naciones Unidas, en Nueva York, volvió a ser el escenario del pedido.",
                "voice": "hombre_1",
                "bgm_mood": "analisis",
                "sfx_type": "transiciones",
            },
            {
                "type": "body",
                "image_url": IMAGEN_NOTICIA,
                "layout_category": "hombre",
                "text": (
                    "El secretario general António Guterres dijo que reconocer a Palestina "
                    "abre una vía política. La imagen de la nota queda en pantalla y, si hay "
                    "más fotos del hecho, también entran."
                ),
                "voice": "hombre_1",
                "bgm_mood": "analisis",
                "sfx_type": "transiciones",
            },
            {
                "type": "pexels",
                "termino_busqueda": "united nations headquarters",
                "layout_category": "sin_presentador",
                "text": "Delegaciones de varios países escucharon el llamado durante la sesión en Nueva York.",
                "voice": "hombre_1",
                "bgm_mood": "tension",
                "sfx_type": "transiciones",
            },
            {
                "type": "body",
                "image_url": IMAGEN_NOTICIA,
                "layout_category": "hombre",
                "text": (
                    "Guterres insistió en que la comunidad internacional tiene que moverse "
                    "ya, y que Palestina no puede seguir esperando un reconocimiento formal."
                ),
                "voice": "hombre_1",
                "bgm_mood": "analisis",
                "sfx_type": "transiciones",
            },
        ],
    }


def cargar_pedido(ruta):
    """Lee el JSON de una noticia. Acepta el mismo cuerpo que la API."""
    with open(ruta, encoding="utf-8") as handle:
        pedido = json.load(handle)
    if not isinstance(pedido, dict) or not isinstance(pedido.get("scenes"), list) or not pedido["scenes"]:
        raise ValueError("El JSON tiene que traer una lista scenes, igual que el pedido de la API.")
    return pedido


def _avisar_claves():
    faltan = []
    pexels = os.getenv("PEXELS_API_KEY", "")
    mapa = os.getenv("MAPBOX_API_KEY", "")
    if not pexels or pexels == "TU_CLAVE_PEXELS_AQUI":
        faltan.append("PEXELS_API_KEY")
    if not mapa or mapa == "TU_CLAVE_MAPBOX_AQUI":
        faltan.append("MAPBOX_API_KEY")
    if faltan:
        print("Aviso: faltan %s en el .env. Esas escenas pueden fallar. El resto se renderiza." % " y ".join(faltan))
        print()


def _preparar_id(pedido):
    import service_guard

    article_id = service_guard.validate_article_id(pedido.get("article_id"))
    if not article_id:
        article_id = "prueba-local"
    pedido["article_id"] = article_id
    return article_id


def main(argv):
    if argv and argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    if len(argv) > 1:
        print("Uso: python probar_noticia.py [noticia.json]")
        return 2

    # La ruta se resuelve antes de cambiar de carpeta, para que un JSON
    # relativo funcione aunque el script se lance desde otro directorio.
    ruta = os.path.abspath(argv[0]) if argv else None
    os.chdir(RAIZ)
    if RAIZ not in sys.path:
        sys.path.insert(0, RAIZ)

    if ruta:
        if not os.path.isfile(ruta):
            print("No encuentro el archivo: %s" % ruta)
            return 2
        try:
            pedido = cargar_pedido(ruta)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print("No pude leer la noticia: %s" % exc)
            return 2
        origen = ruta
    else:
        pedido = noticia_de_ejemplo()
        origen = "noticia de ejemplo"

    import logging
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - [%(levelname)s] - %(message)s")
    # config carga el .env al importarse, y usa la carpeta actual como raíz.
    from main_orchestrator import process_video_payload
    from config import OUTPUT_DIR

    article_id = _preparar_id(pedido)
    video = os.path.join(OUTPUT_DIR, "%s.mp4" % article_id)
    miniatura = os.path.join(OUTPUT_DIR, "%s.jpg" % article_id)

    print()
    print("Prueba local. No se sube a YouTube ni a R2.")
    print("Noticia: %s" % origen)
    print("Titular: %s" % (pedido.get("youtube_title") or "(sin titular)"))
    print("Escenas: %s" % len(pedido["scenes"]))
    print("Al terminar quedan: %s" % video)
    print("              y: %s" % miniatura)
    print()
    _avisar_claves()

    resultado = process_video_payload(pedido)

    print()
    if resultado and os.path.isfile(resultado):
        mb = os.path.getsize(resultado) / (1024 * 1024)
        print("Video listo: %s (%.1f MB)" % (resultado, mb))
        if os.path.isfile(miniatura):
            print("Miniatura: %s" % miniatura)
        else:
            print("El video está, pero no se escribió la miniatura.")
        print("No se publicó nada. Los temporales de la render ya se borraron.")
        return 0

    print("La prueba no dejó un video. Revisá el log de arriba.")
    print("Si faltan PEXELS_API_KEY o MAPBOX_API_KEY, el mapa y Pexels no salen.")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
