# -*- coding: utf-8 -*-
"""
Imágenes de contexto de la noticia.

Usa la misma vía que TTS-FMPEG-2.0 para las fotos, y nada más:
nombres propios del texto, resolución en Wikidata y búsqueda de imágenes
en Wikimedia Commons y Openverse. Entran solo licencias que permiten
reutilizarlas. No se pinta crédito encima de la foto.

No reemplaza los videos de Pexels ni el mapa de Mapbox. Si la búsqueda
no encuentra nada, el video sigue con la foto original de la nota.
"""

import html
import os
import re
import time
import logging
import unicodedata
import concurrent.futures

import requests

import background_fetcher
import process_guard

logger = logging.getLogger(__name__)

USER_AGENT = "NoticiasLat-Video/1.0 (https://noticias.lat; contacto@noticias.lat) imagenes-contexto"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
OPENVERSE_API = "https://api.openverse.org/v1/images/"

_CONNECT = {"de", "del", "la", "las", "los", "el", "of", "the", "da", "do", "dos", "van", "von", "bin", "al"}
_SKIP_START = set("""el la los las un una unos unas este esta estos estas ese esa esos esas aquel aquella en por para con sin
sobre tras entre desde hasta ante bajo segun durante mediante ayer hoy manana ademas tambien sin embargo pero aunque
como cuando donde mientras si no ya asi mas menos muy todo toda todos todas cada otro otra otros otras ningun ninguna algun
alguna the a an in on at of and but for with after before while according lunes martes miercoles jueves viernes sabado domingo
enero febrero marzo abril mayo junio julio agosto septiembre setiembre octubre noviembre diciembre su sus mi tu nuestro nuestra
presidente presidenta ministro ministra gobierno segun fuentes informo anuncio dijo afirmo aseguro""".split())
_TITLES = {
    "presidente", "presidenta", "ministro", "ministra", "secretario", "secretaria", "senador", "senadora",
    "canciller", "primer", "primera", "rey", "reina", "papa", "gobernador", "gobernadora", "alcalde", "doctor",
    "dr", "sr", "sra", "general", "coronel", "lider", "candidato", "candidata", "expresidente",
}
_WORD = re.compile(r"[A-ZÁÉÍÓÚÑÜ][\wÁÉÍÓÚÑÜáéíóúñü'’\-]*|[a-záéíóúñü]+|\d+|[^\w\s]", re.UNICODE)
_ACRONYM = re.compile(r"^[A-ZÁÉÍÓÚÑ]{2,6}$")
_STOP = set("""a al algo ante antes asi aun aunque bajo cada como con contra cual cuando de del desde donde durante e el
ella ellas ellos en entre era es esa ese eso esta estaba estan este esto estos fue fueron ha han hasta hay la las le les lo
los mas me mi mientras muy ni no nos o otra otro para pero por porque que quien se sea segun ser si sin sobre su sus tambien
tras un una uno unos y ya the of and to in for on at by from with is was were be as an that this it its noticia noticias
video imagen imagenes foto fotos ultimas ultima hora""".split())
_MESES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
    "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
}
_FECHA_TEXTO = re.compile(r"\b(\d{1,2})\s+de\s+([A-Za-zÁÉÍÓÚáéíóúñÑ]+)\s+de\s+(\d{4})\b")
_FECHA_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DESCARTAR = re.compile(
    r"\b(logo|logotipo|icon|icono|coat of arms|escudo|signature|autograph|autografo|firma|"
    r"diagram|diagrama|locator map|location map|mapa de localizacion|pictogram|pictograma|"
    r"seal|sello oficial|wordmark|blank map|mapa en blanco|svg|icono)\b",
    re.I,
)
_SIMBOLO = re.compile(r"\b(flag|bandera|map|mapa|coat of arms|escudo)\b", re.I)
_HTML = re.compile(r"<[^>]+>")
_NAME_ONLY = {
    "Q101352", "Q202444", "Q3409032", "Q11879590", "Q12308941", "Q3305213", "Q4167410",
    "Q13406463", "Q16521", "Q4167836", "Q11266439", "Q1114461", "Q110874",
}
_ORG_WORDS = (
    "organization", "organisation", "organizacion", "company", "empresa", "party", "partido",
    "alliance", "alianza", "agency", "agencia", "union", "committee", "comite", "ministry",
    "ministerio", "government", "gobierno", "army", "ejercito", "club", "team", "equipo",
    "federation", "federacion", "association", "asociacion", "institution", "institucion",
    "council", "consejo", "court", "tribunal",
)
_EVENT_WORDS = (
    "war", "guerra", "election", "eleccion", "elecciones", "summit", "cumbre", "earthquake",
    "terremoto", "sismo", "championship", "campeonato", "cup", "copa", "conference",
    "conferencia", "battle", "batalla", "invasion", "invasion", "tournament", "torneo",
    "referendum", "protest", "protesta",
)
_PLACE_WORDS = (
    "country", "pais", "city", "ciudad", "capital", "state", "estado", "province", "provincia",
    "region", "municipality", "municipio", "territory", "territorio", "island", "isla",
    "continent", "continente", "village", "town", "republic", "republica", "sovereign",
)
_CC_URL = {
    "by": "cc-by", "by-sa": "cc-by-sa", "by-nd": "cc-by-nd", "by-nc": "cc-by-nc",
    "by-nc-sa": "cc-by-nc-sa", "by-nc-nd": "cc-by-nc-nd",
}
_PERMITIDAS = {"pd", "cc0", "cc-by", "gov-open"}


def _activo():
    return os.getenv("CONTEXTO_IMAGENES", "1").strip().lower() not in ("0", "false", "no", "off")


def _sharealike():
    return os.getenv("ALLOW_SHAREALIKE", "0").strip().lower() in ("1", "true", "yes", "si", "sí", "on")


def _max_imagenes():
    try:
        return min(8, max(1, int(os.getenv("CONTEXTO_MAX_IMAGENES", "6"))))
    except ValueError:
        return 6


def _presupuesto():
    try:
        return max(8.0, float(os.getenv("CONTEXTO_SEGUNDOS", "40")))
    except ValueError:
        return 40.0


def _sin_acentos(texto):
    return "".join(c for c in unicodedata.normalize("NFKD", texto or "") if not unicodedata.combining(c))


def normalizar(texto):
    texto = unicodedata.normalize("NFKC", texto or "")
    texto = _sin_acentos(texto).lower()
    texto = re.sub(r"[^\w\s\-]", " ", texto, flags=re.UNICODE)
    return re.sub(r"\s+", " ", texto).strip()


def _tokens(texto):
    return [t for t in normalizar(texto).split() if len(t) > 1 and t not in _STOP]


def _limpiar_html(texto):
    texto = _HTML.sub(" ", texto or "")
    texto = html.unescape(texto)
    return re.sub(r"\s+", " ", texto).strip()


def _es_mayuscula(palabra):
    return bool(palabra) and palabra[0].isupper()


def extraer_entidades(texto):
    """Nombres propios en orden, igual que el extractor de TTS-FMPEG-2.0."""
    if not texto:
        return []
    texto = re.sub(r"\bEE\.?\s?UU\.?", "Estados Unidos", texto)
    # Un titular entero en mayúsculas no marca nombres. Lo deja la narración.
    lineas = []
    for linea in texto.splitlines():
        letras = [c for c in linea if c.isalpha()]
        if letras and sum(1 for c in letras if c.isupper()) / float(len(letras)) > 0.8:
            continue
        lineas.append(linea)
    palabras = [w for w in _WORD.findall(" ".join(lineas))]
    salida = []
    i, n = 0, len(palabras)
    inicio = True
    while i < n:
        palabra = palabras[i]
        if palabra in ".!?¿¡:":
            inicio = True
            i += 1
            continue
        if not _es_mayuscula(palabra) or not re.match(r"\w", palabra):
            i += 1
            continue
        j = i
        seq = [palabra]
        j += 1
        while j < n:
            siguiente = palabras[j]
            if _es_mayuscula(siguiente) and re.match(r"\w", siguiente):
                seq.append(siguiente)
                j += 1
            elif siguiente.lower() in _CONNECT and j + 1 < n and _es_mayuscula(palabras[j + 1]) and re.match(r"\w", palabras[j + 1]):
                seq.append(siguiente)
                j += 1
            else:
                break
        while seq and (_sin_acentos(seq[0].lower()) in _SKIP_START or seq[0].lower() in _TITLES) and (inicio or len(seq) > 1):
            seq.pop(0)
        while seq and seq[-1].lower() in _CONNECT:
            seq.pop()
        inicio = False
        if seq:
            candidato = " ".join(seq).strip(" .-")
            if len(seq) == 1 and (_sin_acentos(candidato.lower()) in _SKIP_START or len(candidato) < 3):
                pass
            elif candidato not in salida:
                salida.append(candidato)
        i = j
    return salida


def tipo_por_sigla(texto):
    if _ACRONYM.match(texto or ""):
        return "org"
    return None


def fecha_explicita(texto):
    for match in _FECHA_ISO.finditer(texto or ""):
        return "%s-%s-%s" % (match.group(1), match.group(2), match.group(3))
    for match in _FECHA_TEXTO.finditer(texto or ""):
        mes = _MESES.get(_sin_acentos(match.group(2)).lower())
        if not mes:
            continue
        try:
            return "%04d-%02d-%02d" % (int(match.group(3)), mes, int(match.group(1)))
        except ValueError:
            continue
    return None


def licencia_de(nombre="", url=""):
    """Identificador de licencia. Lo que no se reconoce queda en unknown."""
    limpio = (nombre or "").strip()
    bajo = limpio.lower().replace("_", "-")
    enlace = (url or "").lower()
    match = re.search(r"creativecommons\.org/licenses/([a-z\-]+)/([0-9.]+)", enlace)
    if match and match.group(1) in _CC_URL:
        return _CC_URL[match.group(1)]
    if "creativecommons.org/publicdomain/zero" in enlace or "cc0" in bajo or bajo.startswith("cc-zero"):
        return "cc0"
    if "creativecommons.org/publicdomain/mark" in enlace or "public domain mark" in bajo:
        return "pd"
    match = re.match(r"^cc[\s\-]*by([\s\-]*(nc|nd|sa))*[\s\-]*([0-9.]+)?", bajo)
    if match:
        partes = set(re.findall(r"\b(nc|nd|sa)\b", bajo.replace("-", " ")))
        clave = "by" + "".join("-" + parte for parte in ("nc", "nd", "sa") if parte in partes)
        return _CC_URL.get(clave, "unknown")
    if "attribution" in bajo and "creative" in bajo:
        return "cc-by"
    if bajo in ("public domain", "pd", "pd-self", "pd-usgov", "pd-us", "pd-old", "no restrictions", "pdm") \
            or bajo.startswith("pd-") or "public domain" in bajo or bajo.startswith("pd "):
        return "pd"
    if "godl" in bajo or "government open data license" in bajo or "open government licence" in bajo:
        return "gov-open"
    return "unknown"


def licencia_sirve(licencia_id, sharealike=None):
    if sharealike is None:
        sharealike = _sharealike()
    if licencia_id in _PERMITIDAS:
        return True
    return licencia_id == "cc-by-sa" and bool(sharealike)


def texto_de_payload(payload):
    partes = []
    if isinstance(payload, dict):
        titulo = payload.get("youtube_title") or payload.get("title") or ""
        if titulo:
            partes.append(str(titulo))
        for escena in payload.get("scenes") or []:
            if not isinstance(escena, dict):
                continue
            if escena.get("text"):
                partes.append(str(escena.get("text")))
            if escena.get("ubicacion"):
                partes.append(str(escena.get("ubicacion")))
    return "\n".join(partes)


def _presente(termino, hay):
    limpio = normalizar(termino)
    if len(limpio) <= 2:
        return False
    return (" " + limpio + " ") in (" " + hay + " ")


def _coincide_nombre(nombre, hay):
    if _presente(nombre, hay):
        return True
    partes = [p for p in normalizar(nombre).split() if len(p) >= 5]
    return bool(partes) and _presente(partes[-1], hay)


def puntuar_candidato(candidato, personas, lugares, organizaciones):
    hay = normalizar(" ".join([
        candidato.get("titulo") or "",
        candidato.get("descripcion") or "",
        " ".join(candidato.get("categorias") or []),
    ]))
    texto = 0.0
    rol = candidato.get("rol") or "contexto"
    consulta = candidato.get("consulta") or ""
    if any(_coincide_nombre(p, hay) for p in personas):
        texto += 0.55
        rol = "persona"
    if any(_presente(p, hay) or _coincide_nombre(p, hay) for p in lugares):
        texto += 0.25
        if rol != "persona":
            rol = "lugar"
    if any(_presente(p, hay) for p in organizaciones):
        texto += 0.15
    if consulta and (
        _presente(consulta, hay) or _coincide_nombre(consulta, hay)
        or any(_presente(token, hay) for token in _tokens(consulta) if len(token) >= 5)
    ):
        texto += 0.4
        if candidato.get("rol") == "persona":
            rol = "persona"
    if "portrait" in hay or "retrato" in hay:
        texto += 0.15
        if any(_coincide_nombre(p, hay) for p in personas) or candidato.get("rol") == "persona":
            rol = "persona"
    texto = min(1.0, texto)
    if _SIMBOLO.search(candidato.get("titulo") or ""):
        texto *= 0.45
        if rol != "persona":
            rol = "contexto"
    alto = candidato.get("alto") or 0
    calidad = 1.0 if alto >= 720 else 0.7 if alto >= 480 else 0.45
    puntaje = 0.8 * texto + 0.2 * calidad
    if texto <= 0:
        puntaje = 0.0
    copia = dict(candidato)
    copia["rol"] = rol
    copia["puntaje"] = round(puntaje, 3)
    return copia


def _es_util(path):
    if not path or not os.path.isfile(path):
        return False
    try:
        from PIL import Image
        with Image.open(path) as imagen:
            ancho, alto = imagen.size
        if ancho < 480 or alto < 320:
            return False
        if ancho > alto * 3.6 or alto > ancho * 3.6:
            return False
        return True
    except Exception:
        try:
            return os.path.getsize(path) > 20000
        except OSError:
            return False


def fotos_para_escena(imagenes, indice, original):
    """La foto de la nota primero y después otras del mismo hecho, rotando por escena."""
    contexto = []
    for imagen in imagenes or []:
        ruta = imagen.get("path") if isinstance(imagen, dict) else imagen
        rol = imagen.get("rol") if isinstance(imagen, dict) else "contexto"
        if ruta and os.path.isfile(ruta) and _es_util(ruta):
            contexto.append((rol or "contexto", ruta))
    personas = [ruta for rol, ruta in contexto if rol == "persona"]
    otras = [ruta for rol, ruta in contexto if rol != "persona"]
    cola = personas + otras
    if cola:
        inicio = (max(0, int(indice or 0)) * 2) % len(cola)
        cola = cola[inicio:] + cola[:inicio]
    elegidas = []
    if original and os.path.isfile(original) and _es_util(original):
        elegidas.append(original)
    for ruta in cola:
        if ruta not in elegidas:
            elegidas.append(ruta)
        if len(elegidas) >= 4:
            break
    if not elegidas and original and os.path.isfile(original):
        return [original]
    return elegidas


def _duracion_audio(audio_path):
    if not audio_path or not os.path.isfile(audio_path):
        return 8.0
    try:
        resultado = process_guard.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", audio_path],
            timeout=20, capture_output=True, log_label="Contexto",
        )
        if resultado.returncode != 0 or not (resultado.stdout or "").strip():
            return 8.0
        return max(2.0, float(resultado.stdout.strip()) + 0.4)
    except Exception:
        return 8.0


def _plan_tiempos(cantidad, duracion):
    duracion = max(2.0, float(duracion or 8))
    cantidad = max(1, int(cantidad))
    while cantidad > 1 and (duracion / cantidad) < 2.0:
        cantidad -= 1
    return cantidad, duracion / float(cantidad)


def armar_secuencia(rutas, audio_path, salida):
    """Une varias fotos en un fondo, sin texto ni crédito, del largo de la voz."""
    rutas = [ruta for ruta in (rutas or []) if ruta and os.path.isfile(ruta)]
    if len(rutas) < 2:
        return False
    cantidad, segundos = _plan_tiempos(len(rutas), _duracion_audio(audio_path))
    rutas = rutas[:cantidad]
    if len(rutas) < 2:
        return False
    comando = ["ffmpeg", "-y"]
    for ruta in rutas:
        comando.extend(["-loop", "1", "-t", "%.2f" % segundos, "-i", ruta])
    partes = []
    for indice in range(len(rutas)):
        partes.append(
            "[%d:v]scale=1280:720:force_original_aspect_ratio=increase,"
            "crop=1280:720,fps=15,format=yuv420p,setsar=1[v%d]" % (indice, indice)
        )
    union = "".join("[v%d]" % indice for indice in range(len(rutas)))
    filtro = ";".join(partes) + ";%sconcat=n=%d:v=1:a=0[outv]" % (union, len(rutas))
    comando.extend([
        "-filter_complex", filtro,
        "-map", "[outv]",
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-pix_fmt", "yuv420p",
        "-r", "15",
        "-an",
        salida,
    ])
    try:
        proceso = process_guard.run(comando, timeout=120, log_label="Contexto secuencia")
    except Exception as exc:
        logger.warning("  [Contexto] No se armó la secuencia de fotos: %s", exc)
        return False
    if proceso.returncode == 0 and os.path.isfile(salida) and os.path.getsize(salida) > 1024:
        logger.info("  [Contexto] Fondo con %s fotos (%.1fs cada una).", len(rutas), segundos)
        return True
    if os.path.isfile(salida):
        try:
            os.remove(salida)
        except OSError:
            pass
    return False


def _sesion():
    sesion = requests.Session()
    sesion.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "application/json,image/avif,image/webp,image/*,*/*;q=0.8",
    })
    return sesion


def _json(sesion, url, params):
    try:
        respuesta = sesion.get(url, params=params, timeout=(5, 12))
        if respuesta.status_code != 200:
            return {}
        return respuesta.json()
    except Exception as exc:
        logger.info("  [Contexto] Sin respuesta de %s: %s", url.split("/")[2], exc)
        return {}


def _claim_ids(entidad, prop):
    ids = []
    for claim in (entidad.get("claims") or {}).get(prop) or []:
        valor = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if isinstance(valor, dict) and valor.get("id"):
            ids.append(valor["id"])
    return ids


def _coords(entidad):
    for claim in (entidad.get("claims") or {}).get("P625") or []:
        valor = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if isinstance(valor, dict) and "latitude" in valor:
            return True
    return False


def _clasificar(entidad, descripcion):
    if "Q5" in _claim_ids(entidad, "P31"):
        return "person"
    descripcion = normalizar(descripcion)
    if any(palabra in descripcion for palabra in _EVENT_WORDS):
        return "event"
    if any(palabra in descripcion for palabra in _ORG_WORDS):
        return "org"
    if _coords(entidad) or any(palabra in descripcion for palabra in _PLACE_WORDS):
        return "place"
    return "other"


def _wd_buscar(sesion, texto, lang, limite):
    data = _json(sesion, WIKIDATA_API, {
        "action": "wbsearchentities", "search": texto, "language": lang,
        "uselang": lang, "format": "json", "limit": limite, "type": "item",
    })
    return data.get("search") or []


def _wp_buscar(sesion, texto, lang):
    data = _json(sesion, "https://%s.wikipedia.org/w/api.php" % lang, {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": texto, "gsrlimit": 4, "prop": "pageprops", "ppprop": "wikibase_item",
    })
    paginas = ((data.get("query") or {}).get("pages") or {}).values()
    ordenadas = sorted(paginas, key=lambda pagina: pagina.get("index", 99))
    return [{"id": (pagina.get("pageprops") or {}).get("wikibase_item")}
            for pagina in ordenadas if (pagina.get("pageprops") or {}).get("wikibase_item")]


def _wd_entidades(sesion, qids):
    if not qids:
        return {}
    data = _json(sesion, WIKIDATA_API, {
        "action": "wbgetentities", "ids": "|".join(qids[:40]), "format": "json",
        "props": "labels|descriptions|aliases|claims|sitelinks",
        "languages": "es|en",
    })
    return data.get("entities") or {}


def _etiqueta(entidad, lang):
    return ((entidad.get("labels") or {}).get(lang) or {}).get("value") or ""


def resolver_entidad(sesion, texto, contexto, lang="es"):
    hits = _wd_buscar(sesion, texto, lang, 6)
    puesto = {}
    for indice, hit in enumerate(hits):
        if hit.get("id"):
            puesto[hit["id"]] = indice
    if lang != "en":
        for indice, hit in enumerate(_wd_buscar(sesion, texto, "en", 5)):
            if not hit.get("id"):
                continue
            if hit["id"] not in puesto:
                hits.append(hit)
            puesto[hit["id"]] = min(puesto.get(hit["id"], 99), indice)
    for indice, hit in enumerate(_wp_buscar(sesion, texto, lang)):
        if hit["id"] not in puesto:
            hits.append(hit)
        puesto[hit["id"]] = min(puesto.get(hit["id"], 99), indice)
    ids = []
    for hit in hits:
        if hit.get("id") and hit["id"] not in ids:
            ids.append(hit["id"])
    if not ids:
        return None
    entidades = _wd_entidades(sesion, ids[:8])
    contexto_tokens = set(_tokens(contexto))
    buscado = normalizar(texto)
    esperado = tipo_por_sigla(texto)
    puntajes = []
    for qid in ids[:8]:
        entidad = entidades.get(qid)
        if not entidad or "missing" in entidad:
            continue
        etiqueta = _etiqueta(entidad, lang) or _etiqueta(entidad, "en")
        descripcion = (((entidad.get("descriptions") or {}).get(lang) or {}).get("value")
                       or ((entidad.get("descriptions") or {}).get("en") or {}).get("value") or "")
        tipo = _clasificar(entidad, descripcion)
        puntaje = 0.0
        if normalizar(etiqueta) == buscado:
            puntaje += 2.0
        elif buscado and (buscado in normalizar(etiqueta) or normalizar(etiqueta) in buscado):
            puntaje += 0.8
        alias = [normalizar(a.get("value") or "") for a in (entidad.get("aliases") or {}).get(lang) or []]
        if buscado in alias:
            puntaje += 1.2
        puntaje += 0.5 * len(contexto_tokens & set(_tokens(descripcion + " " + etiqueta)))
        puntaje += min(3.0, len(entidad.get("sitelinks") or {}) / 60.0)
        puntaje += 1.5 / (1 + puesto.get(qid, 8))
        if set(_claim_ids(entidad, "P31")) & _NAME_ONLY:
            puntaje -= 2.5
        if esperado and tipo == esperado:
            puntaje += 0.8
        if "disambiguation" in normalizar(descripcion) or "desambiguacion" in normalizar(descripcion):
            puntaje -= 5
        puntajes.append((puntaje, entidad, etiqueta, descripcion, tipo, qid))
    if not puntajes:
        return None
    puntajes.sort(key=lambda item: -item[0])
    mejor = puntajes[0]
    if mejor[0] < 1.0:
        return None
    segundo = puntajes[1][0] if len(puntajes) > 1 else 0
    etiquetas = {}
    for idioma in ("es", "en"):
        valor = _etiqueta(mejor[1], idioma)
        if valor:
            etiquetas[idioma] = valor
    return {
        "texto": texto,
        "qid": mejor[5],
        "tipo": mejor[4],
        "etiqueta": mejor[2] or texto,
        "etiquetas": etiquetas,
        "descripcion": mejor[3],
        "ambigua": (mejor[0] - segundo) < 0.5 and segundo >= 0.8 * mejor[0],
    }


def _agregar_consulta(consultas, vistas, texto, rol, fecha=None):
    texto = " ".join((texto or "").split())
    if fecha:
        texto = texto.strip()
    elif len(texto) < 3:
        return
    clave = (texto.lower(), rol, fecha or "")
    if clave in vistas:
        return
    vistas.add(clave)
    consultas.append({"texto": texto, "rol": rol, "fecha": fecha})


def armar_consultas(personas, lugares, organizaciones, eventos, fecha):
    consultas = []
    vistas = set()
    for persona in personas[:3]:
        if persona.get("ambigua"):
            continue
        _agregar_consulta(consultas, vistas, persona.get("etiqueta") or persona.get("texto"), "persona")
        ingles = (persona.get("etiquetas") or {}).get("en")
        if ingles:
            _agregar_consulta(consultas, vistas, ingles, "persona")
    for lugar in lugares[:2]:
        _agregar_consulta(consultas, vistas, lugar.get("etiqueta") or lugar.get("texto"), "lugar")
        if fecha and len(consultas) < 8:
            _agregar_consulta(consultas, vistas, lugar.get("etiqueta") or lugar.get("texto"), "lugar", fecha)
    for org in organizaciones[:1]:
        _agregar_consulta(consultas, vistas, org.get("etiqueta") or org.get("texto"), "organizacion")
    for evento in eventos[:1]:
        _agregar_consulta(consultas, vistas, evento.get("etiqueta") or evento.get("texto"), "evento")
    if personas and lugares and not personas[0].get("ambigua"):
        _agregar_consulta(
            consultas, vistas,
            "%s %s" % (personas[0].get("etiqueta") or personas[0].get("texto"),
                       lugares[0].get("etiqueta") or lugares[0].get("texto")),
            "contexto",
        )
    return consultas[:8]


def consultas_de_respaldo(texto):
    vistos = []
    for token in _tokens(texto):
        if len(token) < 6 or token in vistos:
            continue
        vistos.append(token)
        if len(vistos) >= 4:
            break
    return [{"texto": token, "rol": "contexto", "fecha": None} for token in vistos]


def _candidato_commons(pagina, rol, consulta):
    info = ((pagina.get("imageinfo") or [None])[0]) or None
    if not info:
        return None
    mime = info.get("mime") or ""
    if not mime.startswith("image/") or "svg" in mime:
        return None
    meta = info.get("extmetadata") or {}

    def valor(clave):
        return _limpiar_html(((meta.get(clave) or {}).get("value") or ""))

    licencia = licencia_de(valor("LicenseShortName") or valor("UsageTerms"), (meta.get("LicenseUrl") or {}).get("value") or "")
    if not (valor("LicenseShortName") or valor("UsageTerms")):
        return None
    titulo = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", (pagina.get("title") or "").replace("File:", "")).replace("_", " ")
    if _DESCARTAR.search(titulo):
        return None
    url = info.get("thumburl") or ""
    if not url and (info.get("size") or 0) <= 8 * 1024 * 1024:
        url = info.get("url") or ""
    if not url:
        return None
    categorias = [c.get("title", "").replace("Category:", "") for c in pagina.get("categories") or []]
    return {
        "id": "commons:%s" % pagina.get("pageid"),
        "titulo": titulo,
        "descripcion": valor("ImageDescription")[:400],
        "categorias": categorias[:40],
        "url": url,
        "ancho": info.get("width") or 0,
        "alto": info.get("height") or 0,
        "licencia": licencia,
        "rol": rol,
        "consulta": consulta,
    }


def buscar_commons(sesion, consulta):
    texto = consulta.get("texto") or ""
    if consulta.get("fecha"):
        texto = ('incategory:"Photographs taken on %s" %s' % (consulta["fecha"], texto)).strip()
    data = _json(sesion, COMMONS_API, {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": "filetype:bitmap %s" % texto, "gsrnamespace": 6, "gsrlimit": 8,
        "prop": "imageinfo|categories", "cllimit": 20,
        "iiprop": "url|mime|size|extmetadata|dimensions", "iiurlwidth": 1280,
    })
    paginas = ((data.get("query") or {}).get("pages") or {}).values()
    paginas = sorted(paginas, key=lambda pagina: pagina.get("index", 0))
    salida = []
    for pagina in paginas:
        candidato = _candidato_commons(pagina, consulta.get("rol"), consulta.get("texto"))
        if candidato:
            salida.append(candidato)
    return salida


def buscar_openverse(sesion, consulta):
    if consulta.get("fecha") and not consulta.get("texto"):
        return []
    data = _json(sesion, OPENVERSE_API, {
        "q": consulta.get("texto") or "",
        "page_size": 8,
        "license_type": "commercial,modification",
        "mature": "false",
    })
    salida = []
    for resultado in data.get("results") or []:
        url_licencia = resultado.get("license_url") or ""
        crudo = (resultado.get("license") or "").lower()
        version = resultado.get("license_version") or ""
        if crudo == "cc0":
            nombre = "CC0"
        elif crudo == "pdm":
            nombre = "Public Domain Mark"
        elif crudo == "by":
            nombre = ("CC BY %s" % version).strip()
        elif crudo.startswith("by"):
            nombre = ("CC %s %s" % (crudo.upper(), version)).strip()
        else:
            nombre = crudo
        licencia = licencia_de(nombre, url_licencia)
        if not url_licencia and licencia == "unknown":
            continue
        titulo = (resultado.get("title") or "")[:200]
        if _DESCARTAR.search(titulo):
            continue
        url = resultado.get("url") or resultado.get("thumbnail") or ""
        if not url:
            continue
        tags = " ".join(tag.get("name") or "" for tag in (resultado.get("tags") or [])[:12])
        salida.append({
            "id": "openverse:%s" % resultado.get("id"),
            "titulo": titulo,
            "descripcion": tags,
            "categorias": [],
            "url": url,
            "ancho": resultado.get("width") or 0,
            "alto": resultado.get("height") or 0,
            "licencia": licencia,
            "rol": consulta.get("rol"),
            "consulta": consulta.get("texto"),
        })
    return salida


def _descargar(sesion, url, destino):
    try:
        respuesta = sesion.get(url, timeout=(5, 15), stream=True)
        try:
            if respuesta.status_code != 200:
                return False
            return background_fetcher._guardar_respuesta(
                respuesta, destino, min(background_fetcher._max_image_bytes(), 8 * 1024 * 1024)
            )
        finally:
            respuesta.close()
    except Exception:
        if os.path.isfile(destino):
            try:
                os.remove(destino)
            except OSError:
                pass
        return False


def _bajar_foto(sesion, candidato, destino):
    if not _descargar(sesion, candidato.get("url") or "", destino):
        return None
    if not background_fetcher.sanitizar_imagen(destino):
        return None
    if not _es_util(destino):
        if os.path.isfile(destino):
            try:
                os.remove(destino)
            except OSError:
                pass
        return None
    return {
        "path": destino,
        "rol": candidato.get("rol") or "contexto",
        "consulta": candidato.get("consulta") or "",
    }


def preparar(payload, carpeta):
    """Descarga fotos del hecho y de quienes se nombran. Si falla, devuelve []."""
    if not _activo():
        return []
    texto = texto_de_payload(payload)
    if not texto.strip():
        return []
    os.makedirs(carpeta, exist_ok=True)
    limite = time.monotonic() + _presupuesto()
    sharealike = _sharealike()
    try:
        return _preparar(texto, carpeta, limite, sharealike)
    except Exception as exc:
        logger.warning("  [Contexto] La búsqueda de imágenes no siguió: %s", exc)
        return []


def _alias(entidades):
    salida = []
    for entidad in entidades or []:
        valores = [entidad.get("etiqueta"), entidad.get("texto")]
        valores.extend((entidad.get("etiquetas") or {}).values())
        for valor in valores:
            if valor and valor not in salida:
                salida.append(valor)
    return salida


def _queda(limite):
    return time.monotonic() < limite


def _preparar(texto, carpeta, limite, sharealike):
    nombres = extraer_entidades(texto)[:8]
    sesion = _sesion()
    personas, lugares, organizaciones, eventos = [], [], [], []
    vistos_qid = set()
    for nombre in nombres:
        if not _queda(limite):
            break
        try:
            entidad = resolver_entidad(sesion, nombre, texto)
        except Exception as exc:
            logger.info("  [Contexto] Wikidata no resolvió «%s»: %s", nombre, exc)
            continue
        if not entidad or entidad.get("qid") in vistos_qid:
            continue
        vistos_qid.add(entidad.get("qid"))
        destino = {"person": personas, "place": lugares, "org": organizaciones, "event": eventos}.get(entidad["tipo"])
        if destino is not None and len(destino) < 4:
            destino.append(entidad)
            logger.info("  [Contexto] «%s» → %s (%s).", nombre, entidad["etiqueta"], entidad["tipo"])
    fecha = fecha_explicita(texto)
    consultas = armar_consultas(personas, lugares, organizaciones, eventos, fecha)
    if not consultas:
        consultas = consultas_de_respaldo(texto)
    if not consultas:
        logger.info("  [Contexto] Sin nombres claros para buscar fotos.")
        return []

    encontrados = {}
    nombres_persona = _alias(personas)
    nombres_lugar = _alias(lugares)
    nombres_org = _alias(organizaciones)

    def correr(consulta):
        if not _queda(limite):
            return []
        local = _sesion()
        fotos = []
        try:
            fotos.extend(buscar_commons(local, consulta))
        except Exception as exc:
            logger.info("  [Contexto] Commons «%s»: %s", consulta.get("texto"), exc)
        try:
            fotos.extend(buscar_openverse(local, consulta))
        except Exception as exc:
            logger.info("  [Contexto] Openverse «%s»: %s", consulta.get("texto"), exc)
        return fotos

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for lote in pool.map(correr, consultas):
            for candidato in lote:
                if not licencia_sirve(candidato.get("licencia"), sharealike):
                    continue
                puntuado = puntuar_candidato(candidato, nombres_persona, nombres_lugar, nombres_org)
                if puntuado["puntaje"] <= 0:
                    continue
                previo = encontrados.get(puntuado["id"])
                if not previo or puntuado["puntaje"] > previo["puntaje"]:
                    if previo and previo.get("rol") == "persona":
                        puntuado["rol"] = "persona"
                    encontrados[puntuado["id"]] = puntuado
                elif puntuado.get("rol") == "persona" and previo:
                    previo["rol"] = "persona"

    orden = sorted(encontrados.values(), key=lambda item: -item["puntaje"])
    simbolos = [item for item in orden if _SIMBOLO.search(item.get("titulo") or "")]
    fotos = [item for item in orden if item not in simbolos]
    if len(fotos) < 4 and simbolos:
        fotos.append(simbolos[0])
    fotos = fotos[:_max_imagenes()]
    if not fotos:
        logger.info("  [Contexto] Las consultas no dejaron fotos utilizables.")
        return []

    descargadas = []
    for indice, candidato in enumerate(fotos):
        if not _queda(limite) and descargadas:
            break
        destino = os.path.join(carpeta, "ctx_%s_%s.jpg" % (int(time.time()), indice))
        guardada = _bajar_foto(sesion, candidato, destino)
        if not guardada:
            continue
        guardada["rol"] = candidato.get("rol") or "contexto"
        descargadas.append(guardada)
        if len(descargadas) >= _max_imagenes():
            break
    logger.info("  [Contexto] %s fotos de contexto listas (de %s candidatas).", len(descargadas), len(orden))
    return descargadas
