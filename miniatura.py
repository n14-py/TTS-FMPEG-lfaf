# -*- coding: utf-8 -*-
"""
Miniatura del video.

La base es siempre la foto original de la noticia. Si hay fotos del hecho,
entran chicas arriba de esa foto. El logo y el titular ocupan poco.
No escribe créditos.
"""

import os
import re
import logging

from PIL import Image, ImageDraw, ImageFont

from config import ASSETS_DIR

logger = logging.getLogger(__name__)

ANCHO = 1280
ALTO = 720
AZUL = (11, 72, 176, 255)
BLANCO = (255, 255, 255, 255)
MARGEN = 22
BARRA = 58
LOGO = 84
# Una foto extra, o dos más chicas. Nunca tapan el centro de la original.
FICHA_UNA = (286, 172)
FICHA_DOS = (214, 128)


def _fuente(nombre, tamano):
    rutas = [
        os.path.join(ASSETS_DIR, "fonts", nombre),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), nombre),
    ]
    for ruta in rutas:
        if os.path.isfile(ruta):
            return ImageFont.truetype(ruta, tamano)
    return ImageFont.load_default()


def _caja(texto, font):
    lienzo = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    box = lienzo.textbbox((0, 0), texto, font=font)
    return box[2] - box[0], box[3] - box[1]


def _sirve(path):
    if not path or not os.path.isfile(path):
        return False
    try:
        with Image.open(path) as imagen:
            ancho, alto = imagen.size
        return ancho >= 480 and alto >= 320 and ancho <= alto * 3.6 and alto <= ancho * 3.6
    except Exception:
        return False


def _abrir(path):
    imagen = Image.open(path)
    imagen.load()
    return imagen.convert("RGB")


def _cubrir(imagen, ancho, alto):
    origen_w, origen_h = imagen.size
    escala = max(ancho / float(origen_w), alto / float(origen_h))
    nuevo_w = max(ancho, int(round(origen_w * escala)))
    nuevo_h = max(alto, int(round(origen_h * escala)))
    imagen = imagen.resize((nuevo_w, nuevo_h), Image.Resampling.LANCZOS)
    x = max(0, (nuevo_w - ancho) // 2)
    # En un retrato la cara suele estar arriba. El recorte no la corta.
    if origen_h > origen_w * 1.05:
        y = max(0, int((nuevo_h - alto) * 0.12))
    else:
        y = max(0, (nuevo_h - alto) // 2)
    if y + alto > nuevo_h:
        y = max(0, nuevo_h - alto)
    return imagen.crop((x, y, x + ancho, y + alto)).convert("RGBA")


def _logo(base):
    diametro = LOGO
    x, y = MARGEN, 16
    capa = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(capa)
    draw.ellipse((x + 2, y + 3, x + diametro + 2, y + diametro + 3), fill=(0, 0, 0, 90))
    draw.ellipse((x, y, x + diametro, y + diametro), fill=AZUL, outline=BLANCO, width=3)
    fuente_lat = _fuente("ARIBLK.TTF", 28)
    fuente_sub = _fuente("ARIALBD.TTF", 11)
    ancho_lat, _alto_lat = _caja("LAT", fuente_lat)
    ancho_sub, _alto_sub = _caja("NOTICIAS", fuente_sub)
    draw.text((x + (diametro - ancho_lat) / 2, y + 18), "LAT", font=fuente_lat, fill=BLANCO)
    draw.text((x + (diametro - ancho_sub) / 2, y + 50), "NOTICIAS", font=fuente_sub, fill=BLANCO)
    base.alpha_composite(capa)


def _linea(titulo, ancho_max):
    texto = re.sub(r"\s+", " ", (titulo or "").replace("\n", " ")).strip()
    texto = texto.replace("«", "").replace("»", "").replace('"', "")
    font = _fuente("ARIALBD.TTF", 32)
    if not texto:
        return "", font
    tamano = 32
    font = _fuente("ARIALBD.TTF", tamano)
    if _caja(texto, font)[0] <= ancho_max:
        return texto, font
    while tamano > 22:
        tamano -= 2
        font = _fuente("ARIALBD.TTF", tamano)
        if _caja(texto, font)[0] <= ancho_max:
            return texto, font
    recorte = texto
    while recorte and _caja(recorte + "…", font)[0] > ancho_max:
        recorte = recorte[:-1].rstrip()
    if not recorte:
        return "", font
    return recorte + "…", font


def _titular(base, titulo):
    if not (titulo or "").strip():
        return 0
    texto, font = _linea(titulo, ANCHO - MARGEN * 2 - 16)
    if not texto:
        return 0
    alto = BARRA
    y = ALTO - alto
    velo = Image.new("RGBA", (ANCHO, alto), (0, 0, 0, 148))
    base.alpha_composite(velo, (0, y))
    _ancho, alto_texto = _caja(texto, font)
    ImageDraw.Draw(base).text(
        (MARGEN + 8, y + (alto - alto_texto) / 2 - 1),
        texto, font=font, fill=BLANCO,
    )
    return alto


def _ficha(imagen, ancho, alto):
    borde = 5
    foto = _cubrir(imagen, ancho, alto)
    marco = Image.new("RGBA", (ancho + borde * 2, alto + borde * 2), BLANCO)
    marco.paste(foto, (borde, borde), foto)
    return marco


def _pegar_ficha(base, imagen, x, y, ancho, alto):
    marco = _ficha(imagen, ancho, alto)
    sombra = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(sombra).rectangle(
        (x + 3, y + 4, x + marco.size[0] + 3, y + marco.size[1] + 4),
        fill=(0, 0, 0, 70),
    )
    base.alpha_composite(sombra)
    base.alpha_composite(marco, (x, y))


def _rutas_extra(imagenes_ctx, usada):
    personas = []
    otras = []
    vistas = set(usada)
    for imagen in imagenes_ctx or []:
        path = imagen.get("path") if isinstance(imagen, dict) else imagen
        rol = imagen.get("rol") if isinstance(imagen, dict) else "contexto"
        if not path or path in vistas or not _sirve(path):
            continue
        vistas.add(path)
        if rol == "persona":
            personas.append(path)
        else:
            otras.append(path)
    return (personas + otras)[:2]


def _foto_original(fotos_originales):
    for path in fotos_originales or []:
        if path and _sirve(path):
            return path
    return None


def _posiciones(cantidad, reserva):
    if cantidad <= 0:
        return []
    ancho, alto = FICHA_UNA if cantidad == 1 else FICHA_DOS
    y = ALTO - reserva - 14 - (alto + 10)
    if cantidad == 1:
        return [(ANCHO - MARGEN - ancho - 10, y, ancho, alto)]
    separacion = 12
    total = ancho * 2 + separacion
    x = ANCHO - MARGEN - total
    return [
        (x, y, ancho, alto),
        (x + ancho + separacion, y, ancho, alto),
    ]


def crear(ruta_salida, titular, imagenes_ctx=None, fotos_originales=None):
    """Escribe la miniatura JPG. Sin foto original, no reemplaza el cuadro."""
    original = None
    extras = []
    try:
        ruta = _foto_original(fotos_originales)
        if not ruta:
            return False
        original = _abrir(ruta)
        lienzo = _cubrir(original, ANCHO, ALTO)
        reserva = _titular(lienzo, titular)
        for path in _rutas_extra(imagenes_ctx, {ruta}):
            extras.append(_abrir(path))
        for foto, (x, y, ancho, alto) in zip(extras, _posiciones(len(extras), reserva)):
            _pegar_ficha(lienzo, foto, x, y, ancho, alto)
        _logo(lienzo)
        carpeta = os.path.dirname(ruta_salida)
        if carpeta:
            os.makedirs(carpeta, exist_ok=True)
        temporal = ruta_salida + ".tmp.jpg"
        lienzo.convert("RGB").save(temporal, "JPEG", quality=90, optimize=True)
        os.replace(temporal, ruta_salida)
        logger.info("  [Miniatura] Lista (%s).", os.path.basename(ruta_salida))
        return True
    except Exception as exc:
        logger.warning("  [Miniatura] No se pudo componer: %s", exc)
        return False
    finally:
        if original is not None:
            original.close()
        for foto in extras:
            foto.close()
