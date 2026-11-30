# -*- coding: utf-8 -*-
"""
==============================================================================
MAIN ORCHESTRATOR (NÚCLEO BLINDADO ANTI-CORRUPCIÓN)
==============================================================================
"""

import os
import uuid
import time
import logging
import gc
import requests
import subprocess
from config import *

import media_manager
import background_fetcher
import contexto_imagenes
import miniatura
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


def descargar_recurso_ad(url, save_path):
    max_bytes = _max_ad_bytes()
    for attempt in range(3):
        try:
            logger.info(f"  [Orchestrator] Descargando recurso publicitario: {url}")
            r = requests.get(url, stream=True, timeout=15)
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

def _titular_payload(payload):
    titulo = payload.get("youtube_title") or payload.get("title") or ""
    if isinstance(titulo, str) and titulo.strip():
        return titulo.strip()
    for escena in payload.get("scenes") or []:
        if isinstance(escena, dict) and escena.get("text"):
            return str(escena.get("text")).strip()
    return "Noticias"


def _aplicar_miniatura(payload, ruta_jpg, imagenes_ctx, fotos_nota):
    try:
        if miniatura.crear(ruta_jpg, _titular_payload(payload), imagenes_ctx, fotos_nota):
            return True
    except Exception as exc:
        logger.warning("  [Miniatura] No se pudo componer: %s", exc)
    return False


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

    unique_id = uuid.uuid4().hex[:8]
    final_output_path = os.path.join(OUTPUT_DIR, f"{article_id}.mp4")
    thumbnail_output_path = os.path.join(OUTPUT_DIR, f"{article_id}.jpg") 
    
    archivos_temporales = []
    escenas_renderizadas = []
    miniatura_creada = False
    fotos_nota = []
    cuerpos = 0
    imagenes_ctx = []
    
    logger.info(f"========== INICIANDO PRODUCCIÓN MATRICIAL: NOTICIA {article_id} ==========")
    
    try:
        try:
            imagenes_ctx = contexto_imagenes.preparar(payload, TEMP_IMG_DIR) or []
        except Exception as exc:
            logger.warning("  [Contexto] No se buscaron fotos extra: %s", exc)
            imagenes_ctx = []
        for imagen in imagenes_ctx:
            ruta = imagen.get("path") if isinstance(imagen, dict) else None
            if ruta:
                archivos_temporales.append(ruta)

        for idx, scene in enumerate(scenes):
            if process_guard.cancellation_requested():
                logger.error("  [Orchestrator] Producción cancelada por el supervisor de estabilidad.")
                return None
            logger.info(f"  --- Procesando Escena {idx + 1}/{len(scenes)} ---")
            
            scene_type = scene.get("type", "body") 
            texto_guion = scene.get("text", "")
            
            ad_media_url = scene.get("ad_media_url")
            ad_banner_url = scene.get("ad_banner_url")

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
                    else:
                        continue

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

            escena_output = os.path.join(TEMP_VIDEO_DIR, f"escena_{unique_id}_{idx}.mp4")
            exito = False

            if scene_type == "intro":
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
                    if fondo_path not in fotos_nota:
                        fotos_nota.append(fondo_path)
                fotos = contexto_imagenes.fotos_para_escena(imagenes_ctx, cuerpos, fondo_path)
                cuerpos += 1
                fondo_final = None
                if len(fotos) >= 2 and audio_path:
                    seq_path = os.path.join(TEMP_VIDEO_DIR, f"seq_{unique_id}_{idx}.mp4")
                    if contexto_imagenes.armar_secuencia(fotos, audio_path, seq_path):
                        archivos_temporales.append(seq_path)
                        fondo_final = seq_path
                if fondo_final is None:
                    fondo_final = fotos[0] if fotos else fondo_path
                if fondo_final:
                    overlay_path = media_manager.get_random_template(scene.get("layout_category", "hombre"))
                    if overlay_path:
                        exito = ffmpeg_universal.ensamblar_escena(
                            fondo_final, overlay_path, audio_path, bgm_path, sfx_path, texto_guion, escena_output, local_ad_banner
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
                if not _aplicar_miniatura(payload, thumbnail_output_path, imagenes_ctx, fotos_nota) and miniatura_creada:
                    logger.info("  [Miniatura] Se mantiene el cuadro tomado de la escena.")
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