# -*- coding: utf-8 -*-
"""
==============================================================================
MEDIA MANAGER (Gestor de Recursos Visuales y Sonoros)
==============================================================================
Este módulo se encarga de escanear los directorios locales para seleccionar
aleatoriamente músicas, efectos, intros y layouts sin causar errores.
También maneja la descarga de imágenes dinámicas enviadas por Node.js.
"""

import os
import random
import logging
import requests
from config import *

logger = logging.getLogger(__name__)

# ==============================================================================
# FUNCIONES DE SELECCIÓN ALEATORIA LOCAL
# ==============================================================================
def get_random_file_from_dir(directory):
    """
    Busca en un directorio dado y devuelve la ruta absoluta de un archivo al azar.
    Si la carpeta está vacía o no existe, devuelve None.
    """
    if not directory or not os.path.exists(directory):
        logger.warning(f"  [MediaManager] Directorio no encontrado: {directory}")
        return None
        
    files = [f for f in os.listdir(directory) if os.path.isfile(os.path.join(directory, f))]
    
    # Ignorar archivos ocultos o de sistema (como .DS_Store)
    files = [f for f in files if not f.startswith('.')]
    
    if not files:
        logger.warning(f"  [MediaManager] Directorio vacío: {directory}")
        return None
        
    chosen_file = random.choice(files)
    return os.path.join(directory, chosen_file)

def _child_directory(parent, name):
    """Acepta solo un subdirectorio directo. Rechaza rutas que salgan de assets."""
    if not isinstance(name, str) or not name or name in (".", ".."):
        return None
    if os.path.basename(name) != name or "/" in name or "\\" in name or "\x00" in name:
        logger.warning("  [MediaManager] Nombre de carpeta rechazado.")
        return None
    candidate = os.path.join(parent, name)
    parent_real = os.path.realpath(parent)
    candidate_real = os.path.realpath(candidate)
    if candidate_real != parent_real and not candidate_real.startswith(parent_real + os.sep):
        logger.warning("  [MediaManager] Ruta fuera de assets rechazada.")
        return None
    return candidate


def get_random_bgm(mood):
    """
    Busca una música de fondo según el mood ('urgencia', 'analisis', 'tension').
    """
    mood_dir = _child_directory(BGM_DIR, mood)
    bgm_path = get_random_file_from_dir(mood_dir)
    
    # Fallback de seguridad si no hay música en esa carpeta
    if not bgm_path:
        logger.warning(f"  [MediaManager] Fallback a primera música disponible.")
        # Intenta buscar en cualquier carpeta de BGM
        for d in os.listdir(BGM_DIR):
            fallback_dir = os.path.join(BGM_DIR, d)
            if os.path.isdir(fallback_dir):
                bgm_path = get_random_file_from_dir(fallback_dir)
                if bgm_path: break
                
    return bgm_path

def get_random_sfx(sfx_type):
    """
    Busca un efecto de sonido ('transiciones', 'impactos', 'alertas', 'tecnologia').
    """
    sfx_dir = _child_directory(SFX_DIR, sfx_type)
    if not sfx_dir:
        return None
    return get_random_file_from_dir(sfx_dir)

_TEMPLATE_CATEGORIES = ("intros", "hombre", "mujer", "sin_presentador")

_TEMPLATE_ALIASES = {
    "intros": "intros",
    "intro": "intros",
    "hombre": "hombre",
    "male": "hombre",
    "man": "hombre",
    "mujer": "mujer",
    "female": "mujer",
    "woman": "mujer",
    "sin_presentador": "sin_presentador",
    "sinpresentador": "sin_presentador",
    "grafico": "sin_presentador",
    "graficos": "sin_presentador",
    "none": "sin_presentador",
}

_TEMPLATE_FALLBACKS = {
    "intros": ("intros",),
    "hombre": ("hombre", "mujer", "sin_presentador"),
    "mujer": ("mujer", "hombre", "sin_presentador"),
    "sin_presentador": ("sin_presentador", "hombre", "mujer"),
}


def normalize_template_category(template_type, default="sin_presentador"):
    """
    Traduce el nombre de categoría recibido a una carpeta real de templates.
    Acepta variantes como 'mujer_1', 'hombre_2' (nombres de voz), 'Hombre',
    'mujer_layout_01.mp4' o 'sin presentador'.
    Si no se reconoce, devuelve `default`.
    """
    if not isinstance(template_type, str):
        return default
    key = template_type.strip().lower().replace("-", "_").replace(" ", "_")
    if key.endswith(".mp4"):
        key = key[:-4]
    if key in _TEMPLATE_ALIASES:
        return _TEMPLATE_ALIASES[key]
    for name in ("layout", ""):
        # 'mujer_layout_01' -> 'mujer'; 'hombre_2' -> 'hombre'
        parts = [p for p in key.split("_") if p and p != name]
        while parts and parts[-1].isdigit():
            parts.pop()
        candidate = "_".join(parts)
        if candidate in _TEMPLATE_ALIASES:
            return _TEMPLATE_ALIASES[candidate]
    return default


def get_random_template(template_type):
    """
    Busca un video base según el tipo ('intros', 'hombre', 'mujer', 'sin_presentador').
    Devuelve la ruta absoluta.

    Tolera nombres equivalentes ('mujer_1', 'Hombre', ...) y, si la carpeta pedida
    no tiene plantillas, usa otra categoría con plantillas para no perder la escena.
    """
    if template_type in _TEMPLATE_CATEGORIES:
        category = template_type
    else:
        category = normalize_template_category(template_type)
        if category != template_type:
            logger.warning(
                f"  [MediaManager] Categoría de plantilla '{str(template_type)[:40]}' "
                f"interpretada como '{category}'."
            )

    for candidate in _TEMPLATE_FALLBACKS.get(category, (category,)):
        template_dir = _child_directory(TEMPLATES_DIR, candidate)
        if not template_dir or not os.path.isdir(template_dir):
            continue
        chosen = get_random_file_from_dir(template_dir)
        if chosen:
            if candidate != category:
                logger.warning(
                    f"  [MediaManager] Sin plantillas en '{category}'. Usando '{candidate}'."
                )
            return chosen
    return None

# ==============================================================================
# FUNCIONES DE DESCARGA (FOTOS Y VIDEOS DINÁMICOS)
# ==============================================================================
def download_media(url, save_path, retries=2):
    """
    Descarga una imagen o video desde una URL y la guarda en save_path.
    Tiene tolerancia a fallos.
    """
    if not url:
        return None
        
    logger.info(f"  [MediaManager] Descargando recurso: {url[:50]}...")
    
    for attempt in range(retries):
        try:
            # Usar un User-Agent realista para evitar bloqueos
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
            }
            response = requests.get(url, headers=headers, stream=True, timeout=15)
            
            if response.status_code == 200:
                with open(save_path, 'wb') as f:
                    for chunk in response.iter_content(chunk_size=8192):
                        if chunk: f.write(chunk)
                        
                # Verificar tamaño mínimo (evitar imágenes corruptas de 1kb)
                if os.path.getsize(save_path) > 1024:
                    return save_path
            
            logger.warning(f"  [MediaManager] Servidor devolvió status {response.status_code}")
            
        except Exception as e:
            logger.warning(f"  [MediaManager] Fallo intento {attempt+1}: {e}")
            
    logger.error("  [MediaManager] Fallo definitivo al descargar medio.")
    return None

def download_flag(country_code, unique_id):
    """
    Descarga la bandera usando FlagCDN según el código ISO de dos letras.
    """
    if not country_code or country_code.lower() == "un":
        return None
        
    flag_url = f"https://flagcdn.com/w320/{country_code.lower()}.png"
    save_path = os.path.join(TEMP_IMG_DIR, f"flag_{unique_id}.png")
    
    return download_media(flag_url, save_path)