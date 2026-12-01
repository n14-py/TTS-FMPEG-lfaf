# -*- coding: utf-8 -*-
"""
==============================================================================
MAIN ORCHESTRATOR (NÚCLEO BLINDADO ANTI-CORRUPCIÓN)
==============================================================================
"""

import os
import shutil
import uuid
import time
import logging
import gc
import urllib.parse
import requests
import subprocess
from config import *

import media_manager
import background_fetcher
import tts_engine
import process_guard
import scene_templates.ffmpeg_intro as ffmpeg_intro
import scene_templates.ffmpeg_01_mapa as ffmpeg_mapa
import scene_templates.ffmpeg_02_pexels as ffmpeg_pexels
import scene_templates.ffmpeg_universal as ffmpeg_universal
import scene_templates.ffmpeg_ads as ffmpeg_ads

logger = logging.getLogger(__name__)

# ==============================================================================
# FUNCIÓN AUXILIAR: CONCATENACIÓN NUCLEAR (A PRUEBA DE BALAS)
# ==============================================================================
def concatenar_escenas(lista_escenas, output_path, unique_id):
    """
    Toma todas las escenas y las pasa por un filtro complejo que FUERZA 
    la resolución, el formato de píxeles, los FPS y el audio (Stereo 48kHz).
    Es imposible que el video final se corrompa con este método.
    """
    if not lista_escenas:
        return False
        
    try:
        logger.info(f"  [Orchestrator] Ensamblando y normalizando {len(lista_escenas)} escenas (Modo Tanque)...")
        
        cmd = ["ffmpeg", "-y"]
        filter_complex = ""
        concat_inputs = ""
        
        # 1. Cargamos todos los inputs y construimos la normalización
        for i, escena in enumerate(lista_escenas):
            cmd.extend(["-i", escena])
            
            # Normalizar Video: Lo obligamos a tener el tamaño, FPS, ratio y pixeles exactos.
            filter_complex += f"[{i}:v]scale={RESOLUTION_W}:{RESOLUTION_H},setsar=1,fps={FPS},format=yuv420p[v{i}];"
            
            # Normalizar Audio: Lo obligamos a ser Estéreo y a 48000Hz pase lo que pase.
            filter_complex += f"[{i}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[a{i}];"
            
            # Preparamos la cadena del concat final
            concat_inputs += f"[v{i}][a{i}]"
            
        # 2. El comando concat que une todo lo normalizado
        filter_complex += f"{concat_inputs}concat=n={len(lista_escenas)}:v=1:a=1[outv][outa]"
        
        cmd.extend([
            "-filter_complex", filter_complex,
            "-map", "[outv]",
            "-map", "[outa]",
            "-c:v", "libx264",
            "-preset", "superfast", # Compensamos velocidad aquí
            "-threads", "4",
            "-r", str(FPS),
            "-c:a", "aac",
            "-ar", "48000",
            "-ac", "2",
            "-b:a", "128k",
            output_path
        ])
        
        # Le damos tiempo suficiente porque está renderizando el master final.
        # Los argumentos de codificación no cambian; solo se controla el proceso.
        process_guard.run(cmd, timeout=600, check=True, log_label="Orchestrator concat")
        
        return os.path.exists(output_path) and os.path.getsize(output_path) > 1024
        
    except subprocess.CalledProcessError as e:
        logger.error(f"  [Orchestrator] Error de FFmpeg al concatenar: {e}")
        return False
    except Exception as e:
        logger.error(f"  [Orchestrator] Error crítico al concatenar: {e}")
        return False

# ==============================================================================
# FUNCIÓN AUXILIAR: DESCARGAR MULTIMEDIA DE ANUNCIOS
# ==============================================================================
def _max_ad_bytes():
    try:
        return max(1, int(os.getenv("MAX_AD_DOWNLOAD_BYTES", str(200 * 1024 * 1024))))
    except ValueError:
        return 200 * 1024 * 1024


def descargar_recurso_ad(url, save_path, max_bytes=None, timeout=15, etiqueta="recurso publicitario"):
    if max_bytes is None:
        max_bytes = _max_ad_bytes()
    for attempt in range(3):
        try:
            logger.info("  [Orchestrator] Descargando %s: %s", etiqueta, url)
            r = requests.get(url, stream=True, timeout=timeout)
            try:
                saved = _guardar_anuncio(r, save_path, max_bytes)
            finally:
                r.close()
            if saved == "retry":
                pass
            elif saved:
                return save_path
            else:
                return None
        except Exception as e:
            logger.error(f"  [Orchestrator] Error descargando anuncio: {e}")
        if attempt < 2:
            time.sleep(1 + attempt)
    return None


def _guardar_anuncio(response, save_path, max_bytes):
    if response.status_code != 200:
        if response.status_code in (429, 500, 502, 503, 504):
            return "retry"
        logger.error(f"  [Orchestrator] Anuncio respondió HTTP {response.status_code}.")
        return None
    total = 0
    with open(save_path, 'wb') as handle:
        for chunk in response.iter_content(8192):
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                logger.error("  [Orchestrator] El anuncio supera el tamaño máximo admitido.")
                break
            handle.write(chunk)
    if total > max_bytes:
        if os.path.exists(save_path):
            os.remove(save_path)
        return None
    if os.path.exists(save_path) and os.path.getsize(save_path) > 0:
        return save_path
    return None


# Un enlace de YouTube, TikTok o Facebook llega como referencia. No es un archivo.
_HOSTS_SOLO_REFERENCIA = (
    "youtube.com",
    "youtu.be",
    "tiktok.com",
    "facebook.com",
    "fb.watch",
    "instagram.com",
    "twitter.com",
    "x.com",
)
_EXT_NO_VIDEO = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp")


def _max_material_bytes():
    try:
        return max(1, int(os.getenv("MAX_MATERIAL_DOWNLOAD_BYTES", str(512 * 1024 * 1024))))
    except ValueError:
        return 512 * 1024 * 1024


def _es_archivo_descargable(url):
    if not isinstance(url, str):
        return False
    limpio = url.strip()
    if not limpio or len(limpio) > 2000:
        return False
    partes = urllib.parse.urlparse(limpio)
    if partes.scheme not in ("http", "https") or not partes.netloc:
        return False
    host = partes.netloc.lower().split("@")[-1].split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    for bloqueado in _HOSTS_SOLO_REFERENCIA:
        if host == bloqueado or host.endswith("." + bloqueado):
            return False
    return True


def _extension_de_url(url):
    ruta = urllib.parse.urlparse(url).path.lower()
    return os.path.splitext(ruta)[1]


def _extension_video(url):
    ext = _extension_de_url(url)
    if ext in (".mp4", ".mov", ".avi"):
        return ext
    # webm, mkv y m4v se guardan como .mp4 para que la plantilla los trate como video.
    return ".mp4"


def _extension_audio(url):
    ext = _extension_de_url(url)
    if ext in (".mp3", ".m4a", ".wav", ".aac", ".ogg", ".flac"):
        return ext
    return ".mp3"


def _video_de_escena(scene):
    """
    Video que cargó la redacción en una noticia manual.
    La noticia de siempre no trae video_url y esta función devuelve None.
    """
    if not isinstance(scene, dict):
        return None
    tipo = scene.get("type") or "body"
    if tipo not in ("body", "pexels"):
        return None
    url = scene.get("video_url")
    if not _es_archivo_descargable(url) and scene.get("material_tipo") == "video":
        url = scene.get("material_url")
    if not _es_archivo_descargable(url):
        return None
    url = url.strip()
    if _extension_de_url(url) in _EXT_NO_VIDEO:
        return None
    uso = str(scene.get("material_uso") or "").strip().lower()
    return {
        "url": url,
        "uso": "completo" if uso == "completo" else "fragmento",
        "sin_sonido": scene.get("sin_sonido") in (True, "true", "si", "sí", "1", 1),
    }


def _audio_de_escena(scene):
    if not isinstance(scene, dict) or scene.get("type") == "ad_video":
        return None
    url = scene.get("audio_url")
    if not _es_archivo_descargable(url) and scene.get("material_tipo") == "audio":
        url = scene.get("material_url")
    if not _es_archivo_descargable(url):
        return None
    return url.strip()


def _archivo_util(path, minimo=1024):
    try:
        return bool(path and os.path.exists(path) and os.path.getsize(path) > minimo)
    except OSError:
        return False


def _duracion_segundos(path):
    try:
        resultado = process_guard.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                path,
            ],
            timeout=20,
            capture_output=True,
            check=True,
            log_label="ffprobe material",
        )
        valor = float((resultado.stdout or "").strip())
    except Exception:
        return None
    if valor > 0:
        return valor
    return None


def _silenciar_video(src, dest):
    """Quita el audio del archivo original. El plano queda igual."""
    try:
        process_guard.run(
            ["ffmpeg", "-y", "-i", src, "-c:v", "copy", "-an", dest],
            timeout=180,
            check=True,
            log_label="Orchestrator silenciar material",
        )
    except Exception:
        logger.warning("  [Orchestrator] No se pudo copiar el video mudo. Se reencodifica.")
        try:
            process_guard.run(
                [
                    "ffmpeg", "-y", "-i", src, "-an",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    dest,
                ],
                timeout=600,
                check=True,
                log_label="Orchestrator silenciar material",
            )
        except Exception as exc:
            logger.warning("  [Orchestrator] El video original sigue con su audio: %s", exc)
            return None
    if _archivo_util(dest, minimo=1):
        return dest
    return None


def _locucion_sobre_video(video_path, audio_path, output_path):
    """
    Mantiene el video completo, con el mismo encuadre del anuncio,
    y pone la locución al principio. El resto sigue en silencio.
    """
    duracion = _duracion_segundos(video_path)
    if not duracion:
        return False
    filtro = (
        "[1:a]apad=whole_dur=%.3f,aresample=48000,"
        "aformat=sample_fmts=fltp:channel_layouts=stereo[a]"
    ) % duracion
    cmd = [
        "ffmpeg", "-y",
        "-i", video_path,
        "-i", audio_path,
        "-filter_complex", filtro,
        "-map", "0:v",
        "-map", "[a]",
        "-c:v", "copy",
        "-c:a", "aac",
        "-ar", "48000",
        "-ac", "2",
        "-b:a", "128k",
        "-t", "%.3f" % duracion,
        output_path,
    ]
    try:
        process_guard.run(cmd, timeout=600, check=True, log_label="Orchestrator locucion material")
    except Exception as exc:
        logger.error("  [Orchestrator] No pude poner la locución sobre el video original: %s", exc)
        return False
    return _archivo_util(output_path)


def _encadenar_audio_original(voz_path, original_path, output_path):
    """Primero habla el locutor. Después se escucha el audio original, entero."""
    cmd = [
        "ffmpeg", "-y",
        "-i", voz_path,
        "-i", original_path,
        "-filter_complex",
        "[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[voz];"
        "[1:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[orig];"
        "[voz][orig]concat=n=2:v=0:a=1[a]",
        "-map", "[a]",
        "-c:a", "libmp3lame",
        "-q:a", "4",
        output_path,
    ]
    try:
        process_guard.run(cmd, timeout=180, check=True, log_label="Orchestrator audio original")
    except Exception as exc:
        logger.warning("  [Orchestrator] El audio original no se encadenó y sigue la locución sola: %s", exc)
        return None
    if _archivo_util(output_path, minimo=1):
        return output_path
    return None


def _copiar_medio(src, dest):
    try:
        shutil.copyfile(src, dest)
    except OSError as exc:
        logger.warning("  [Orchestrator] No pude copiar el material: %s", exc)
        return False
    return _archivo_util(dest, minimo=1)


def _entregar_video_con_audio(scene, unique_id, idx, video_path, audio_path, bgm_path, sfx_path, texto, banner, output_path, temporales):
    """
    El locutor entrega el registro en la plantilla, con la foto de esa escena.
    Después el video se ve completo y se escucha su audio, como un anuncio de video.
    """
    partes = []
    if audio_path:
        fondo = None
        img_url = scene.get("image_url") or ""
        if _es_archivo_descargable(img_url):
            fondo_destino = os.path.join(TEMP_IMG_DIR, "entrega_img_%s_%s.jpg" % (unique_id, idx))
            fondo = background_fetcher.obtener_imagen_noticia(img_url, fondo_destino)
            if fondo:
                temporales.append(fondo)
        overlay = media_manager.get_random_template(scene.get("layout_category", "sin_presentador"))
        entrega = os.path.join(TEMP_VIDEO_DIR, "entrega_%s_%s.mp4" % (unique_id, idx))
        if fondo and overlay and ffmpeg_universal.ensamblar_escena(
            fondo, overlay, audio_path, bgm_path, sfx_path, texto, entrega, banner
        ) and _archivo_util(entrega, minimo=1):
            temporales.append(entrega)
            partes.append(entrega)
        else:
            logger.warning("  [Orchestrator] La entrega en plantilla no salió. El video completo se reproduce igual.")

    solo = os.path.join(TEMP_VIDEO_DIR, "solo_%s_%s.mp4" % (unique_id, idx))
    if not ffmpeg_ads.renderizar_ad_video(video_path, solo) or not _archivo_util(solo, minimo=1):
        return False
    temporales.append(solo)
    partes.append(solo)
    if len(partes) == 1:
        return _copiar_medio(solo, output_path)
    if concatenar_escenas(partes, output_path, "%s_%s" % (unique_id, idx)) and _archivo_util(output_path, minimo=1):
        return True
    logger.warning("  [Orchestrator] No pude unir la entrega con el video. Queda el video completo.")
    return _copiar_medio(solo, output_path)


def _min_scenes_required(total):
    """
    Cantidad mínima de escenas renderizadas para dar el video por válido.
    MIN_SCENES_RATIO (0 a 1, por defecto 0.5). Con 0 se desactiva el control.
    """
    try:
        ratio = float(os.getenv("MIN_SCENES_RATIO", "0.5"))
    except ValueError:
        ratio = 0.5
    ratio = min(1.0, max(0.0, ratio))
    if ratio <= 0 or total <= 0:
        return 1
    return max(1, int(-(-total * ratio // 1)))


# ==============================================================================
# EL CEREBRO PRINCIPAL
# ==============================================================================
def process_video_payload(payload):
    article_id = payload.get("article_id", "NO_ID")
    scenes = payload.get("scenes", [])
    
    if not scenes:
        return None

    material_original = payload.get("material_original")
    if isinstance(material_original, list) and material_original:
        logger.info(
            "  [Orchestrator] Noticia manual con %s archivos de la redacción.",
            len(material_original),
        )

    unique_id = uuid.uuid4().hex[:8]
    final_output_path = os.path.join(OUTPUT_DIR, f"{article_id}.mp4")
    thumbnail_output_path = os.path.join(OUTPUT_DIR, f"{article_id}.jpg") 
    
    archivos_temporales = []
    escenas_renderizadas = []
    miniatura_creada = False
    
    logger.info(f"========== INICIANDO PRODUCCIÓN MATRICIAL: NOTICIA {article_id} ==========")
    
    try:
        for idx, scene in enumerate(scenes):
            if process_guard.cancellation_requested():
                logger.error("  [Orchestrator] Producción cancelada por el supervisor de estabilidad.")
                return None
            logger.info(f"  --- Procesando Escena {idx + 1}/{len(scenes)} ---")
            
            scene_type = scene.get("type", "body") 
            texto_guion = scene.get("text", "")
            if scene_type == "body" and not scene.get("image_url"):
                if scene.get("material_tipo") == "imagen" and _es_archivo_descargable(scene.get("material_url")):
                    scene["image_url"] = scene.get("material_url").strip()
            
            ad_media_url = scene.get("ad_media_url")
            ad_banner_url = scene.get("ad_banner_url")

            # Noticia manual: video_url es el archivo de la redacción.
            # Si no viene, la escena sigue por intro, body, pexels, mapa o anuncio.
            video_manual = _video_de_escena(scene)
            local_video_manual = None
            if video_manual:
                temp_video = os.path.join(
                    TEMP_VIDEO_DIR,
                    "material_%s_%s%s" % (unique_id, idx, _extension_video(video_manual["url"])),
                )
                local_video_manual = descargar_recurso_ad(
                    video_manual["url"],
                    temp_video,
                    max_bytes=_max_material_bytes(),
                    timeout=120,
                    etiqueta="video original",
                )
                if not _archivo_util(local_video_manual):
                    local_video_manual = None
                    logger.warning(
                        "  [Orchestrator] No se pudo bajar el video de la noticia manual. "
                        "La escena sigue por su plantilla."
                    )
                else:
                    archivos_temporales.append(local_video_manual)
                    # El fragmento es apoyo visual: el locutor sigue y el archivo no se escucha.
                    # El completo se calla solo si la redacción lo marcó sin sonido.
                    if video_manual["sin_sonido"] or video_manual["uso"] != "completo":
                        mudo = os.path.join(
                            TEMP_VIDEO_DIR,
                            "material_mudo_%s_%s%s" % (unique_id, idx, _extension_video(video_manual["url"])),
                        )
                        silenciado = _silenciar_video(local_video_manual, mudo)
                        if silenciado:
                            archivos_temporales.append(silenciado)
                            local_video_manual = silenciado
                        else:
                            logger.warning(
                                "  [Orchestrator] No pude quitar el audio del video original. Se usa el archivo tal cual."
                            )

            es_completo = bool(video_manual and local_video_manual and video_manual["uso"] == "completo")
            es_fragmento = bool(video_manual and local_video_manual and not es_completo)
            con_audio_original = bool(es_completo and video_manual and not video_manual["sin_sonido"])

            audio_path = None
            if scene_type != "ad_video":
                if not texto_guion:
                    logger.warning(f"  [Orchestrator] Escena {idx} sin texto. Poniendo un silencio para no romper nada.")
                    audio_filename = f"audio_{unique_id}_{idx}.mp3"
                    audio_path = os.path.join(TEMP_VIDEO_DIR, audio_filename)
                    # Generar un mp3 de silencio de 3 segundos por seguridad
                    process_guard.run(
                        ["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "3", "-q:a", "9", "-acodec", "libmp3lame", audio_path],
                        timeout=30,
                        log_label="Orchestrator silencio",
                    )
                    archivos_temporales.append(audio_path)
                else:
                    audio_filename = f"audio_{unique_id}_{idx}.mp3"
                    voz_elegida = scene.get("voice", "hombre_1")
                    audio_path = tts_engine.generate_audio_clip(texto_guion, voz_elegida, audio_filename)
                    if audio_path:
                        archivos_temporales.append(audio_path)
                    elif not es_completo:
                        continue
                    else:
                        logger.warning("  [Orchestrator] Sin locución. El video completo se reproduce igual.")

            bgm_mood = scene.get("bgm_mood")
            bgm_path = media_manager.get_random_bgm(bgm_mood) if bgm_mood else None
            sfx_type = scene.get("sfx_type")
            sfx_path = media_manager.get_random_sfx(sfx_type) if sfx_type else None
            
            local_ad_media = None
            if ad_media_url:
                ext = ".mp4" if ".mp4" in ad_media_url.lower() else ".jpg"
                temp_ad_path = os.path.join(TEMP_VIDEO_DIR, f"ad_media_{unique_id}_{idx}{ext}")
                local_ad_media = descargar_recurso_ad(ad_media_url, temp_ad_path)
                if local_ad_media: archivos_temporales.append(local_ad_media)

            local_ad_banner = None
            if ad_banner_url:
                ext_b = ".png" if ".png" in ad_banner_url.lower() else ".jpg"
                temp_banner_path = os.path.join(TEMP_IMG_DIR, f"ad_banner_{unique_id}_{idx}{ext_b}")
                local_ad_banner = descargar_recurso_ad(ad_banner_url, temp_banner_path)
                if local_ad_banner: archivos_temporales.append(local_ad_banner)

            audio_original_url = None if es_completo else _audio_de_escena(scene)
            if audio_original_url and audio_path:
                temp_audio = os.path.join(
                    TEMP_VIDEO_DIR,
                    "audio_original_%s_%s%s" % (unique_id, idx, _extension_audio(audio_original_url)),
                )
                local_audio = descargar_recurso_ad(
                    audio_original_url,
                    temp_audio,
                    max_bytes=_max_material_bytes(),
                    timeout=120,
                    etiqueta="audio original",
                )
                if _archivo_util(local_audio, minimo=1):
                    archivos_temporales.append(local_audio)
                    mezclado = os.path.join(TEMP_VIDEO_DIR, "voz_material_%s_%s.mp3" % (unique_id, idx))
                    cama = _encadenar_audio_original(audio_path, local_audio, mezclado)
                    if cama:
                        archivos_temporales.append(cama)
                        audio_path = cama
                        bgm_path = None
                        sfx_path = None
                else:
                    logger.warning("  [Orchestrator] No se pudo bajar el audio original. Sigue la locución.")

            escena_output = os.path.join(TEMP_VIDEO_DIR, f"escena_{unique_id}_{idx}.mp4")
            exito = False
            manual_resuelta = False

            if es_completo and con_audio_original:
                logger.info("  [Orchestrator] Video completo con audio. El locutor lo entrega y después se reproduce entero.")
                exito = _entregar_video_con_audio(
                    scene, unique_id, idx, local_video_manual, audio_path, bgm_path, sfx_path,
                    texto_guion, local_ad_banner, escena_output, archivos_temporales
                )
                manual_resuelta = bool(exito and os.path.exists(escena_output))
                if not manual_resuelta:
                    exito = False
                    logger.warning("  [Orchestrator] El video completo no pudo armarse. La escena sigue por su plantilla.")

            elif es_completo:
                logger.info("  [Orchestrator] Video original completo, sin su audio. Entra como el anuncio de video.")
                if audio_path:
                    temp_solo = os.path.join(TEMP_VIDEO_DIR, "solo_%s_%s.mp4" % (unique_id, idx))
                    if ffmpeg_ads.renderizar_ad_video(local_video_manual, temp_solo):
                        archivos_temporales.append(temp_solo)
                        exito = _locucion_sobre_video(temp_solo, audio_path, escena_output)
                        if not exito and _archivo_util(temp_solo, minimo=1):
                            try:
                                os.replace(temp_solo, escena_output)
                                exito = _archivo_util(escena_output, minimo=1)
                            except OSError:
                                exito = False
                else:
                    exito = ffmpeg_ads.renderizar_ad_video(local_video_manual, escena_output)
                manual_resuelta = bool(exito and os.path.exists(escena_output))
                if not manual_resuelta:
                    exito = False
                    logger.warning("  [Orchestrator] El video completo no pudo armarse. La escena sigue por su plantilla.")

            elif es_fragmento and audio_path:
                logger.info("  [Orchestrator] Video original dentro de la plantilla. Esta escena no busca en Pexels.")
                overlay_path = media_manager.get_random_template(scene.get("layout_category", "sin_presentador"))
                if overlay_path:
                    exito = ffmpeg_universal.ensamblar_escena(
                        local_video_manual, overlay_path, audio_path, bgm_path, sfx_path,
                        texto_guion, escena_output, local_ad_banner
                    )
                manual_resuelta = bool(exito and os.path.exists(escena_output))
                if not manual_resuelta:
                    exito = False
                    logger.warning("  [Orchestrator] El video no entró en la plantilla. La escena sigue por su camino de siempre.")

            if manual_resuelta:
                pass
            elif scene_type == "intro":
                intro_path = media_manager.get_random_template("intros")
                if intro_path:
                    exito = ffmpeg_intro.ensamblar_intro(
                        intro_path, audio_path, bgm_path, sfx_path, texto_guion, escena_output
                    )
            
            elif scene_type == "mapa":
                ubicacion = scene.get("ubicacion", "Paraguay")
                overlay_path = media_manager.get_random_template("sin_presentador")
                if overlay_path:
                    exito = ffmpeg_mapa.renderizar_escena_mapa(
                        ubicacion, overlay_path, audio_path, bgm_path, sfx_path, texto_guion, escena_output, unique_id
                    )
                    
            elif scene_type == "pexels":
                termino = scene.get("termino_busqueda") or "news"
                overlay_path = media_manager.get_random_template(scene.get("layout_category", "sin_presentador"))
                if overlay_path:
                    exito = ffmpeg_pexels.renderizar_escena_pexels(
                        termino, overlay_path, audio_path, bgm_path, sfx_path, texto_guion, escena_output, unique_id, local_ad_banner
                    )
                    
            elif scene_type == "body":
                img_url = scene.get("image_url", "")
                fondo_path = os.path.join(TEMP_IMG_DIR, f"bg_img_{unique_id}_{idx}.jpg")
                fondo_path = background_fetcher.obtener_imagen_noticia(img_url, fondo_path)
                
                if fondo_path:
                    archivos_temporales.append(fondo_path)
                    overlay_path = media_manager.get_random_template(scene.get("layout_category", "hombre"))
                    if overlay_path:
                        exito = ffmpeg_universal.ensamblar_escena(
                            fondo_path, overlay_path, audio_path, bgm_path, sfx_path, texto_guion, escena_output, local_ad_banner
                        )

            elif scene_type == "ad_video":
                if local_ad_media:
                    exito = ffmpeg_ads.renderizar_ad_video(local_ad_media, escena_output)
                else:
                    logger.error("  [Orchestrator] Falló la descarga del video publicitario.")

            elif scene_type == "ad_mencion":
                if local_ad_media and audio_path:
                    overlay_path = media_manager.get_random_template("sin_presentador")
                    exito = ffmpeg_ads.renderizar_mencion(
                        local_ad_media, overlay_path, audio_path, bgm_path, sfx_path, texto_guion, escena_output, unique_id
                    )

            if exito and os.path.exists(escena_output):
                escenas_renderizadas.append(escena_output)
                archivos_temporales.append(escena_output)
                
                if scene_type == "body" and not miniatura_creada:
                    try:
                        cmd_thumb = ["ffmpeg", "-y", "-ss", "00:00:02", "-i", escena_output, "-vframes", "1", "-q:v", "2", thumbnail_output_path]
                        process_guard.run(cmd_thumb, timeout=60, check=True, log_label="Orchestrator miniatura")
                        if os.path.exists(thumbnail_output_path):
                            miniatura_creada = True 
                    except Exception:
                        pass
            else:
                logger.error(f"  [Orchestrator] Falló el ensamblaje de la escena {idx} ({scene_type}).")

        # CONCATENACIÓN FINAL CON EL MOTOR BLINDADO
        if len(escenas_renderizadas) > 0:
            minimo = _min_scenes_required(len(scenes))
            if len(escenas_renderizadas) < minimo:
                logger.error(
                    f"  [Orchestrator] Solo se renderizaron {len(escenas_renderizadas)} de {len(scenes)} escenas "
                    f"(mínimo {minimo}). Se descarta el video incompleto para no publicarlo."
                )
                return None
            exito_final = concatenar_escenas(escenas_renderizadas, final_output_path, unique_id)
            if exito_final:
                logger.info(f"========== ¡SISTEMA COMPLETADO EXITOSAMENTE! Video: {final_output_path} ==========")
                return final_output_path
            else:
                logger.error("  [Orchestrator] Error en la concatenación de las escenas.")
                return None
        else:
            return None

    except Exception as e:
        logger.error(f"  [Orchestrator] ERROR FATAL EN EL PROCESO: {e}")
        return None
        
    finally:
        logger.info("  [Orchestrator] Activando recolección de basura...")
        for archivo in archivos_temporales:
            try:
                if archivo and os.path.exists(archivo):
                    os.remove(archivo)
            except Exception:
                pass
        gc.collect()