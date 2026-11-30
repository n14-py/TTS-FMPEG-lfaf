# -*- coding: utf-8 -*-
"""
Miniatura del video. Usa la foto de la nota y las fotos de contexto,
con el logo de Noticias.lat y un titular grande. No escribe créditos.
"""

import os
import re
import logging

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from config import ASSETS_DIR

logger = logging.getLogger(__name__)

ANCHO = 1280
ALTO = 720
ROJO = (226, 6, 18, 255)
AZUL = (11, 72, 176, 255)
BLANCO = (255, 255, 255, 255)
NEGRO = (8, 8, 10, 255)


def _palabras(titulo):
    limpio = re.sub(r"\s+", " ", (titulo or "").replace("\n", " ")).strip()
    limpio = limpio.replace("«", "").replace("»", "").replace('"', "").replace("'", "")
    palabras = []
    for parte in limpio.upper().split():
        parte = parte.strip(".,;:¡!¿?()[]")
        if parte:
            palabras.append(parte)
    return palabras


def _pelar_lugar(palabras):
    if len(palabras) < 5:
        return palabras, ""
    for cantidad in (3, 2):
        if len(palabras) <= cantidad + 2:
            continue
        if palabras[-cantidad] in ("EN", "EM", "IN"):
            return palabras[:-cantidad], " ".join(palabras[-cantidad:])
    return palabras, ""


def partir_titular(titulo):
    """Parte el titular en franja, línea blanca, palabra roja y lugar."""
    palabras = _palabras(titulo)
    if not palabras:
        return {"kicker": "NOTICIAS", "medio": "", "golpe": "", "lugar": ""}
    palabras, lugar = _pelar_lugar(palabras)
    if not palabras:
        return {"kicker": "", "medio": "", "golpe": lugar, "lugar": ""}
    if len(palabras) == 1:
        return {"kicker": "", "medio": "", "golpe": palabras[0], "lugar": lugar}

    kicker = []
    for palabra in palabras:
        prueba = " ".join(kicker + [palabra])
        if kicker and (len(prueba) > 22 or len(kicker) >= 3):
            break
        kicker.append(palabra)
        if len(kicker) >= 3:
            break
    resto = palabras[len(kicker):]
    if not resto:
        resto = [kicker.pop()]
    if len(resto) == 1:
        golpe = resto[0]
        medio = ""
    elif len(resto[-1]) >= 5:
        golpe = resto[-1]
        medio = " ".join(resto[:-1])
    else:
        golpe = " ".join(resto[-2:])
        medio = " ".join(resto[:-2])
    if not medio and len(kicker) >= 2:
        medio = kicker.pop()
    palabras_medio = medio.split()
    if len(palabras_medio) > 4:
        medio = " ".join(palabras_medio[-4:])
    return {"kicker": " ".join(kicker), "medio": medio, "golpe": golpe, "lugar": lugar}


def _fuente(nombre, tamano):
    rutas = [
        os.path.join(ASSETS_DIR, "fonts", nombre),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), nombre),
    ]
    for ruta in rutas:
        if os.path.isfile(ruta):
            return ImageFont.truetype(ruta, tamano)
    return ImageFont.load_default()


def _caja(texto, font, stroke):
    lienzo = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    box = lienzo.textbbox((0, 0), texto, font=font, stroke_width=stroke)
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
    return imagen


def _punch(imagen):
    rgb = imagen.convert("RGB")
    rgb = ImageEnhance.Contrast(rgb).enhance(1.12)
    rgb = ImageEnhance.Color(rgb).enhance(1.16)
    return rgb.convert("RGBA")


def _cubrir(imagen, ancho, alto, ancla="centro"):
    imagen = _punch(imagen)
    origen_w, origen_h = imagen.size
    escala = max(ancho / float(origen_w), alto / float(origen_h))
    nuevo_w = max(ancho, int(round(origen_w * escala)))
    nuevo_h = max(alto, int(round(origen_h * escala)))
    imagen = imagen.resize((nuevo_w, nuevo_h), Image.Resampling.LANCZOS)
    if ancla == "derecha":
        x = max(0, nuevo_w - ancho)
    elif ancla == "izquierda":
        x = 0
    else:
        x = max(0, (nuevo_w - ancho) // 2)
    # En un retrato la cara va arriba: el titular tapa el pecho, no los ojos.
    if origen_h > origen_w * 1.05:
        y = 0
    else:
        y = max(0, int((nuevo_h - alto) * 0.08))
    if y + alto > nuevo_h:
        y = max(0, nuevo_h - alto)
    if x + ancho > nuevo_w:
        x = max(0, nuevo_w - ancho)
    return imagen.crop((x, y, x + ancho, y + alto))


def _degradado(base, y0, alfa_final):
    ancho, alto = base.size
    mascara = Image.new("L", (1, alto), 0)
    pixeles = mascara.load()
    for y in range(alto):
        if y < y0:
            pixeles[0, y] = 0
        else:
            avance = (y - y0) / float(max(1, alto - y0))
            pixeles[0, y] = int(alfa_final * (avance ** 1.12))
    negro = Image.new("RGBA", (ancho, alto), (0, 0, 0, 255))
    negro.putalpha(mascara.resize((ancho, alto)))
    base.alpha_composite(negro)


def _pinceladas(base):
    draw = ImageDraw.Draw(base)
    draw.polygon([(0, 210), (0, 560), (26, 520), (16, 250)], fill=ROJO)
    draw.polygon([(0, ALTO - 70), (0, ALTO), (180, ALTO), (24, ALTO - 28)], fill=ROJO)
    draw.polygon([(ANCHO - 150, 0), (ANCHO, 0), (ANCHO, 86), (ANCHO - 36, 18)], fill=ROJO)


def _circulo(imagen, diametro, borde=12):
    lado = diametro - borde * 2
    cara = _cubrir(imagen, lado, lado, "centro")
    lienzo = Image.new("RGBA", (diametro, diametro), (0, 0, 0, 0))
    mascara = Image.new("L", (lado, lado), 0)
    ImageDraw.Draw(mascara).ellipse((0, 0, lado - 1, lado - 1), fill=255)
    cara.putalpha(mascara)
    lienzo.paste(cara, (borde, borde), cara)
    ImageDraw.Draw(lienzo).ellipse(
        (borde // 2, borde // 2, diametro - 1 - borde // 2, diametro - 1 - borde // 2),
        outline=BLANCO, width=borde,
    )
    return lienzo


def _pegar_circulo(base, imagen, x, y, diametro):
    sombra = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(sombra).ellipse(
        (x + 8, y + 10, x + diametro + 8, y + diametro + 10), fill=(0, 0, 0, 130),
    )
    base.alpha_composite(sombra)
    base.alpha_composite(_circulo(imagen, diametro), (x, y))


def _recuadro(imagen, ancho, alto):
    foto = _cubrir(imagen, ancho, alto, "centro")
    marco = Image.new("RGBA", (ancho + 14, alto + 14), BLANCO)
    marco.paste(foto, (7, 7))
    return marco.rotate(-6, expand=True, resample=Image.Resampling.BICUBIC)


def _desgarro(base, hasta=ALTO):
    capa = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(capa)
    puntos = []
    for y in range(0, hasta + 24, 18):
        desplazamiento = 16 if (y // 18) % 2 == 0 else -12
        puntos.append((ANCHO // 2 + desplazamiento, y))
    derecha = [(punto[0] + 12, punto[1]) for punto in reversed(puntos)]
    draw.polygon(puntos + derecha, fill=BLANCO)
    base.alpha_composite(capa)


def _logo(base):
    diametro = 118
    x, y = 24, 20
    sombra = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(sombra).ellipse((x + 4, y + 6, x + diametro + 4, y + diametro + 6), fill=(0, 0, 0, 140))
    base.alpha_composite(sombra)
    capa = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(capa)
    draw.ellipse((x, y, x + diametro, y + diametro), fill=AZUL, outline=BLANCO, width=5)
    fuente_lat = _fuente("ARIBLK.TTF", 38)
    fuente_sub = _fuente("ARIALBD.TTF", 14)
    ancho_lat, _alto_lat = _caja("LAT", fuente_lat, 0)
    ancho_sub, _alto_sub = _caja("NOTICIAS", fuente_sub, 0)
    draw.text((x + (diametro - ancho_lat) / 2, y + 26), "LAT", font=fuente_lat, fill=BLANCO)
    draw.text((x + (diametro - ancho_sub) / 2, y + 70), "NOTICIAS", font=fuente_sub, fill=BLANCO)
    base.alpha_composite(capa)


def _banner(base, x, y, ancho, alto):
    draw = ImageDraw.Draw(base)
    draw.polygon([
        (x - 16, y + 7),
        (x + ancho + 26, y - 3),
        (x + ancho + 8, y + alto + 5),
        (x - 28, y + alto - 2),
    ], fill=ROJO)


def _kicker(base, texto, x, y, ancho_max):
    if not texto:
        return 0
    tamano = 44
    font = _fuente("ARIBLK.TTF", tamano)
    ancho, alto = _caja(texto, font, 0)
    while tamano > 26 and ancho > max(80, ancho_max - 36):
        tamano -= 2
        font = _fuente("ARIBLK.TTF", tamano)
        ancho, alto = _caja(texto, font, 0)
    alto_barra = alto + 16
    _banner(base, x, y, min(ancho_max, ancho + 24), alto_barra)
    ImageDraw.Draw(base).text((x + 12, y + 6), texto, font=font, fill=BLANCO)
    return alto_barra + 10


def _linea(base, texto, tam_max, x, y, ancho_max, fill, stroke, piso):
    if not texto:
        return 0
    tamano = tam_max
    font = _fuente("ARIBLK.TTF", tamano)
    trazo = stroke
    ancho, alto = _caja(texto, font, trazo)
    while tamano > piso and ancho > ancho_max:
        tamano -= 2
        trazo = stroke if tamano >= 48 else max(2, stroke - 2)
        font = _fuente("ARIBLK.TTF", tamano)
        ancho, alto = _caja(texto, font, trazo)
    ImageDraw.Draw(base).text(
        (x, y), texto, font=font, fill=fill, stroke_width=trazo, stroke_fill=(0, 0, 0, 255),
    )
    return alto + 6


def _lugar(base, texto, x, y, ancho_max):
    if not texto:
        return 0
    tamano = 34
    font = _fuente("ARIALBD.TTF", tamano)
    ancho, alto = _caja(texto, font, 0)
    while tamano > 20 and ancho > ancho_max - 28:
        tamano -= 2
        font = _fuente("ARIALBD.TTF", tamano)
        ancho, alto = _caja(texto, font, 0)
    alto_barra = alto + 12
    ImageDraw.Draw(base).polygon([
        (x - 8, y + 4),
        (x + ancho + 28, y),
        (x + ancho + 16, y + alto_barra),
        (x - 14, y + alto_barra - 2),
    ], fill=BLANCO)
    ImageDraw.Draw(base).text((x + 8, y + 4), texto, font=font, fill=(12, 12, 12, 255))
    return alto_barra


def _titular(base, lineas, y, x_kicker=34, tam_medio=70, tam_golpe=102):
    x = 34
    ancho = ANCHO - 68
    reserva = 78 if lineas.get("lugar") else 8
    suelo = ALTO - reserva
    cursor = y
    if lineas.get("kicker"):
        cursor += _kicker(base, lineas["kicker"], x_kicker, cursor, ANCHO - x_kicker - 28)
    if lineas.get("medio"):
        cursor += _linea(base, lineas["medio"], tam_medio, x, cursor, ancho, BLANCO, 6, 28)
    if lineas.get("golpe"):
        libre = suelo - cursor - 6
        tamano = tam_golpe if libre >= tam_golpe + 18 else max(40, int(libre * 0.68))
        cursor += _linea(base, lineas["golpe"], tamano, x, cursor, ancho, ROJO, 7, 36)
    if lineas.get("lugar"):
        _lugar(base, lineas["lugar"], x, max(cursor + 12, ALTO - 62), 420)


def _clase(item):
    if item.get("rol") == "persona":
        return "persona"
    try:
        with Image.open(item["path"]) as imagen:
            ancho, alto = imagen.size
        if alto > ancho * 1.05 and item.get("rol") != "lugar":
            return "persona"
    except Exception:
        pass
    return item.get("rol") or "contexto"


def _plan(banco):
    personas = [item for item in banco if item["clase"] == "persona"]
    otras = [item for item in banco if item["clase"] != "persona"]
    if len(personas) >= 2:
        return "caras", personas[0], personas[1]
    if len(personas) == 1 and otras:
        return "circulo", personas[0], otras[0]
    if len(otras) >= 2 and personas:
        return "circulo", personas[0], otras[0]
    if len(otras) >= 2:
        return "inset", otras[0], otras[1]
    if personas:
        return "hero", personas[0], None
    if otras:
        return "hero", otras[0], None
    return None, None, None


def _banco(imagenes_ctx, fotos_originales):
    banco = []
    vistos = set()
    for path in fotos_originales or []:
        if path and path not in vistos and os.path.isfile(path) and _sirve(path):
            banco.append({"path": path, "rol": "original"})
            vistos.add(path)
    for imagen in imagenes_ctx or []:
        path = imagen.get("path") if isinstance(imagen, dict) else imagen
        rol = imagen.get("rol") if isinstance(imagen, dict) else "contexto"
        if path and path not in vistos and os.path.isfile(path) and _sirve(path):
            banco.append({"path": path, "rol": rol or "contexto"})
            vistos.add(path)
    for item in banco:
        item["clase"] = _clase(item)
    return banco


def _componer(banco, lineas):
    modo, principal, secundaria = _plan(banco)
    if principal is None:
        return None
    lienzo = Image.new("RGBA", (ANCHO, ALTO), (7, 10, 18, 255))
    foto = _abrir(principal["path"])
    extra = _abrir(secundaria["path"]) if secundaria else None
    try:
        if modo == "caras":
            lienzo.paste(_cubrir(foto, ANCHO // 2 + 24, ALTO, "centro"), (0, 0))
            lienzo.paste(_cubrir(extra, ANCHO // 2 + 24, ALTO, "centro"), (ANCHO // 2 - 24, 0))
            _desgarro(lienzo, 500)
            _degradado(lienzo, 470, 230)
            _pinceladas(lienzo)
            _titular(lienzo, lineas, 508, 34, 58, 88)
        elif modo == "circulo":
            lienzo.paste(_cubrir(foto, ANCHO, ALTO, "centro"), (0, 0))
            _degradado(lienzo, 450, 230)
            _pinceladas(lienzo)
            _pegar_circulo(lienzo, extra, 22, 150, 318)
            _titular(lienzo, lineas, 478, 34, 58, 90)
        elif modo == "inset":
            lienzo.paste(_cubrir(foto, ANCHO, ALTO, "izquierda"), (0, 0))
            _degradado(lienzo, 400, 220)
            _pinceladas(lienzo)
            marco = _recuadro(extra, 340, 210)
            lienzo.alpha_composite(marco, (ANCHO - marco.size[0] - 28, 36))
            _titular(lienzo, lineas, 418, 34, 66, 98)
        else:
            lienzo.paste(_cubrir(foto, ANCHO, ALTO, "centro"), (0, 0))
            _degradado(lienzo, 380, 225)
            _pinceladas(lienzo)
            _titular(lienzo, lineas, 400, 34, 72, 108)
    finally:
        foto.close()
        if extra is not None:
            extra.close()
    _logo(lienzo)
    return lienzo


def crear(ruta_salida, titular, imagenes_ctx=None, fotos_originales=None):
    """Escribe la miniatura JPG. Devuelve False si no hay fotos útiles."""
    try:
        banco = _banco(imagenes_ctx, fotos_originales)
        if not banco:
            return False
        lineas = partir_titular(titular)
        lienzo = _componer(banco, lineas)
        if lienzo is None:
            return False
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
