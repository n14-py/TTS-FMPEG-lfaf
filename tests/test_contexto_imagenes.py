# -*- coding: utf-8 -*-
"""Fotos de contexto y miniatura. No llama a la red."""

import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

import contexto_imagenes
import miniatura
import main_orchestrator


def _foto(path, color, size=(1280, 720), marca=None):
    imagen = Image.new("RGB", size, color)
    if marca:
        draw = ImageDraw.Draw(imagen)
        draw.ellipse(marca, fill=(230, 200, 170))
    imagen.save(path, "JPEG", quality=90)


class BusquedaTests(unittest.TestCase):
    def test_extrae_personas_y_lugares_del_texto(self):
        texto = "El presidente António Guterres exigió reconocer a Palestina en la ONU."
        nombres = contexto_imagenes.extraer_entidades(texto)
        self.assertIn("António Guterres", nombres)
        self.assertIn("Palestina", nombres)
        self.assertIn("ONU", nombres)
        self.assertNotIn("El", nombres)

    def test_un_titular_en_mayusculas_no_se_vuelve_un_solo_nombre(self):
        self.assertEqual(contexto_imagenes.extraer_entidades("GUTERRES EXIGE RECONOCER A PALESTINA"), [])

    def test_licencias_que_se_pueden_usar(self):
        self.assertEqual(contexto_imagenes.licencia_de("CC BY 4.0"), "cc-by")
        self.assertEqual(contexto_imagenes.licencia_de("", "https://creativecommons.org/licenses/by-sa/4.0/"), "cc-by-sa")
        self.assertEqual(contexto_imagenes.licencia_de("CC BY-NC 4.0"), "cc-by-nc")
        self.assertEqual(contexto_imagenes.licencia_de("Public domain"), "pd")
        self.assertEqual(contexto_imagenes.licencia_de("CC0 1.0"), "cc0")
        self.assertTrue(contexto_imagenes.licencia_sirve("cc-by", False))
        self.assertTrue(contexto_imagenes.licencia_sirve("pd", False))
        self.assertFalse(contexto_imagenes.licencia_sirve("cc-by-nc", False))
        self.assertFalse(contexto_imagenes.licencia_sirve("cc-by-sa", False))
        self.assertTrue(contexto_imagenes.licencia_sirve("cc-by-sa", True))
        self.assertFalse(contexto_imagenes.licencia_sirve("unknown", False))

    def test_la_foto_de_la_persona_puntua_mas_que_un_simbolo(self):
        persona = {
            "titulo": "Antonio Guterres 2019",
            "descripcion": "portrait",
            "categorias": ["Portrait photographs of António Guterres"],
            "alto": 1280, "rol": "persona", "consulta": "António Guterres",
        }
        bandera = {
            "titulo": "Flag of Palestine",
            "descripcion": "",
            "categorias": [],
            "alto": 800, "rol": "lugar", "consulta": "Palestina",
        }
        personas = ["António Guterres"]
        lugares = ["Palestina", "Palestine"]
        alta = contexto_imagenes.puntuar_candidato(persona, personas, lugares, [])
        baja = contexto_imagenes.puntuar_candidato(bandera, personas, lugares, [])
        self.assertEqual(alta["rol"], "persona")
        self.assertGreater(alta["puntaje"], baja["puntaje"])
        self.assertGreater(baja["puntaje"], 0)

    def test_arma_consultas_cortas_de_persona_y_lugar(self):
        consultas = contexto_imagenes.armar_consultas(
            [{"etiqueta": "António Guterres", "etiquetas": {"en": "Antonio Guterres"}, "ambigua": False}],
            [{"etiqueta": "Palestina", "etiquetas": {"en": "Palestine"}}],
            [], [], "2026-03-26",
        )
        textos = [c["texto"] for c in consultas]
        self.assertIn("António Guterres", textos)
        self.assertIn("Antonio Guterres", textos)
        self.assertIn("Palestina", textos)
        self.assertTrue(all(len(c["texto"].split()) <= 4 for c in consultas))
        self.assertTrue(any(c.get("fecha") == "2026-03-26" for c in consultas))

    def test_no_busca_a_una_persona_ambigua(self):
        consultas = contexto_imagenes.armar_consultas(
            [{"etiqueta": "Cruz", "etiquetas": {}, "ambigua": True, "texto": "Cruz"}],
            [], [], [], None,
        )
        self.assertEqual(consultas, [])

    def test_commons_descarta_logo_y_licencia_opaca(self):
        pagina = {
            "pageid": 9,
            "title": "File:Logo_de_prueba.jpg",
            "imageinfo": [{
                "thumburl": "https://upload.wikimedia.org/logo.jpg",
                "mime": "image/jpeg",
                "width": 1000, "height": 800, "size": 1000,
                "extmetadata": {"LicenseShortName": {"value": "CC BY 4.0"}},
            }],
        }
        self.assertIsNone(contexto_imagenes._candidato_commons(pagina, "contexto", "logo"))
        pagina["title"] = "File:Antonio_Guterres.jpg"
        pagina["imageinfo"][0]["extmetadata"] = {"ImageDescription": {"value": "foto"}}
        self.assertIsNone(contexto_imagenes._candidato_commons(pagina, "persona", "Guterres"))

    def test_reparte_fotos_distintas_entre_escenas(self):
        carpeta = tempfile.mkdtemp()
        try:
            original = os.path.join(carpeta, "nota.jpg")
            extras = []
            _foto(original, (20, 40, 80))
            for indice, color in enumerate(((180, 40, 40), (40, 140, 60), (40, 80, 180))):
                ruta = os.path.join(carpeta, "c%s.jpg" % indice)
                _foto(ruta, color, (900, 1200) if indice == 0 else (1280, 720))
                extras.append({"path": ruta, "rol": "persona" if indice == 0 else "contexto"})
            primera = contexto_imagenes.fotos_para_escena(extras, 0, original)
            segunda = contexto_imagenes.fotos_para_escena(extras, 1, original)
            self.assertEqual(primera[0], original)
            self.assertGreaterEqual(len(primera), 2)
            self.assertNotEqual(primera[1:], segunda[1:])
        finally:
            shutil.rmtree(carpeta)


class MiniaturaTests(unittest.TestCase):
    def _cerca(self, pixel, color, margen=18):
        return all(abs(int(pixel[i]) - color[i]) <= margen for i in range(3))

    def test_sin_la_foto_original_no_arma_otra_miniatura(self):
        carpeta = tempfile.mkdtemp()
        try:
            extra = os.path.join(carpeta, "extra.jpg")
            _foto(extra, (180, 40, 40), (1000, 1400))
            salida = os.path.join(carpeta, "mini.jpg")
            self.assertFalse(miniatura.crear(
                salida, "Guterres exige reconocer a Palestina",
                [{"path": extra, "rol": "persona"}], [],
            ))
            self.assertFalse(os.path.exists(salida))
        finally:
            shutil.rmtree(carpeta)

    def test_la_base_es_la_foto_original_y_la_extra_queda_chica(self):
        carpeta = tempfile.mkdtemp()
        try:
            original = os.path.join(carpeta, "original.jpg")
            extra = os.path.join(carpeta, "extra.jpg")
            _foto(original, (20, 70, 170))
            _foto(extra, (210, 40, 40), (1000, 1400))
            salida = os.path.join(carpeta, "mini.jpg")
            self.assertTrue(miniatura.crear(
                salida, "Guterres exige reconocer a Palestina",
                [{"path": extra, "rol": "persona"}], [original],
            ))
            with Image.open(salida) as imagen:
                self.assertEqual(imagen.size, (1280, 720))
                self.assertTrue(self._cerca(imagen.getpixel((640, 280)), (20, 70, 170)))
                self.assertTrue(self._cerca(imagen.getpixel((1110, 560)), (210, 40, 40)))
                self.assertTrue(self._cerca(imagen.getpixel((200, 280)), (20, 70, 170)))
        finally:
            shutil.rmtree(carpeta)

    def test_la_miniatura_lleva_el_logo_y_no_un_credito(self):
        carpeta = tempfile.mkdtemp()
        try:
            persona = os.path.join(carpeta, "persona.jpg")
            contexto = os.path.join(carpeta, "contexto.jpg")
            _foto(persona, (18, 46, 92), (1000, 1400), (300, 80, 700, 620))
            _foto(contexto, (0, 110, 50), (1400, 900))
            salida = os.path.join(carpeta, "mini.jpg")
            self.assertTrue(miniatura.crear(
                salida, "Guterres exige reconocer a Palestina",
                [{"path": contexto, "rol": "lugar"}], [persona],
            ))
            with Image.open(salida) as imagen:
                self.assertEqual(imagen.size, (1280, 720))
                logo = imagen.getpixel((70, 55))
            self.assertLess(os.path.getsize(salida), 2 * 1024 * 1024)
            self.assertGreater(logo[2], 120)
            self.assertGreater(logo[2], logo[0])
            with open(salida, "rb") as handle:
                crudo = handle.read().lower()
            self.assertNotIn(b"commons", crudo)
            self.assertNotIn(b"credito", crudo)
        finally:
            shutil.rmtree(carpeta)


class IntegracionTests(unittest.TestCase):
    def test_el_cuerpo_suma_fotos_y_pexels_y_el_mapa_siguen(self):
        carpeta = tempfile.mkdtemp()
        try:
            original = os.path.join(carpeta, "original.jpg")
            extra = os.path.join(carpeta, "extra.jpg")
            _foto(original, (30, 50, 90))
            _foto(extra, (150, 30, 30), (900, 1200), (250, 60, 650, 560))
            fondos = []
            mapas = []
            pexels = []

            def ensamblar(fondo, overlay, audio, bgm, sfx, texto, salida, banner=None):
                fondos.append(fondo)
                with open(salida, "wb") as handle:
                    handle.write(b"escena")
                return True

            def mapa(ubicacion, *args):
                mapas.append(ubicacion)
                with open(args[-2], "wb") as handle:
                    handle.write(b"mapa")
                return True

            def video(termino, overlay, audio, bgm, sfx, texto, salida, unique_id, banner=None):
                pexels.append(termino)
                with open(salida, "wb") as handle:
                    handle.write(b"pexels")
                return True

            def imagen(_url, destino):
                shutil.copy(original, destino)
                return destino

            payload = {
                "article_id": "ctxthumb1",
                "youtube_title": "Guterres exige reconocer a Palestina",
                "scenes": [
                    {"type": "body", "text": "António Guterres pidió reconocer a Palestina.", "image_url": "https://ejemplo/foto.jpg"},
                    {"type": "pexels", "text": "Imágenes del lugar.", "termino_busqueda": "united nations"},
                    {"type": "mapa", "text": "El hecho fue en Palestina.", "ubicacion": "Palestina"},
                ],
            }
            salida_jpg = os.path.join(main_orchestrator.OUTPUT_DIR, "ctxthumb1.jpg")
            with patch("main_orchestrator.contexto_imagenes.preparar", return_value=[{"path": extra, "rol": "persona"}]), \
                    patch("main_orchestrator.background_fetcher.obtener_imagen_noticia", side_effect=imagen), \
                    patch("main_orchestrator.tts_engine.generate_audio_clip", return_value=os.path.join(carpeta, "voz.mp3")), \
                    patch("main_orchestrator.ffmpeg_universal.ensamblar_escena", side_effect=ensamblar), \
                    patch("main_orchestrator.ffmpeg_pexels.renderizar_escena_pexels", side_effect=video), \
                    patch("main_orchestrator.ffmpeg_mapa.renderizar_escena_mapa", side_effect=mapa), \
                    patch("main_orchestrator.concatenar_escenas", return_value=True), \
                    patch("main_orchestrator.media_manager.get_random_bgm", return_value=None), \
                    patch("main_orchestrator.media_manager.get_random_sfx", return_value=None):
                ruta = main_orchestrator.process_video_payload(payload)

            self.assertTrue(ruta)
            self.assertEqual(pexels, ["united nations"])
            self.assertEqual(mapas, ["Palestina"])
            self.assertEqual(len(fondos), 1)
            self.assertTrue(fondos[0].endswith(".mp4"))
            self.assertFalse(os.path.exists(fondos[0]))
            self.assertTrue(os.path.isfile(salida_jpg))
            with Image.open(salida_jpg) as miniatura_jpg:
                self.assertEqual(miniatura_jpg.size, (1280, 720))
        finally:
            shutil.rmtree(carpeta)
            jpg = os.path.join(main_orchestrator.OUTPUT_DIR, "ctxthumb1.jpg")
            if os.path.exists(jpg):
                os.remove(jpg)

    def test_la_secuencia_no_escribe_creditos(self):
        carpeta = tempfile.mkdtemp()
        try:
            a = os.path.join(carpeta, "a.jpg")
            b = os.path.join(carpeta, "b.jpg")
            _foto(a, (200, 20, 20))
            _foto(b, (20, 20, 200))
            salida = os.path.join(carpeta, "seq.mp4")
            self.assertTrue(contexto_imagenes.armar_secuencia([a, b], None, salida))
            self.assertGreater(os.path.getsize(salida), 1024)
        finally:
            shutil.rmtree(carpeta)
