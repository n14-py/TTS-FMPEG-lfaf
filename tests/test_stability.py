# -*- coding: utf-8 -*-
"""Pruebas de estabilidad. No fabrican videos ni llaman a la API externa."""

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

import app
import config
import main_orchestrator
import process_guard
import service_guard
import tts_engine
import youtube_uploader

def _fail_tts(message):
    def _run(coro):
        coro.close()
        raise RuntimeError(message)
    return _run


KEY = os.getenv("ADMIN_API_KEY", "secreto123456")
AUTH = {"x-api-key": KEY, "Content-Type": "application/json"}


def _wait_unlock(timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not app.processing_lock.locked():
            return True
        time.sleep(0.05)
    return not app.processing_lock.locked()


class ResourceAndContractTests(unittest.TestCase):
    def test_video_constants_unchanged(self):
        self.assertEqual(config.RESOLUTION_W, 1280)
        self.assertEqual(config.RESOLUTION_H, 720)
        self.assertEqual(config.FPS, 15)
        self.assertEqual(config.VIDEO_PRESET, "ultrafast")
        self.assertEqual(config.CHROMA_COLOR, "0x00FF00")
        self.assertEqual(config.CHROMA_SIMILARITY, "0.30")
        self.assertEqual(config.CHROMA_BLEND, "0.10")
        self.assertEqual(config.VOICES["mujer_1"], "es-MX-DaliaNeural")
        self.assertEqual(config.VOICES["mujer_2"], "es-ES-ElviraNeural")
        self.assertEqual(config.VOICES["hombre_1"], "es-AR-TomasNeural")
        self.assertEqual(config.VOICES["hombre_2"], "es-CO-TomasNeural")
        self.assertEqual(app.LISTEN_VOICE, "es-MX-JorgeNeural")
        self.assertEqual(app.LISTEN_RATE, "+10%")

    def test_scene_templates_keep_encoding_parameters(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        universal = open(os.path.join(root, "scene_templates", "ffmpeg_universal.py"), encoding="utf-8").read()
        intro = open(os.path.join(root, "scene_templates", "ffmpeg_intro.py"), encoding="utf-8").read()
        self.assertIn("chromakey={CHROMA_COLOR}:{CHROMA_SIMILARITY}:{CHROMA_BLEND}", universal)
        self.assertIn('"-preset", "superfast"', universal)
        self.assertIn('"-threads", "2"', universal)
        self.assertIn('"-c:v", "libx264"', universal)
        self.assertIn('"-c:a", "aac"', intro)
        self.assertIn('"-b:a", "128k"', intro)
        self.assertIn('"-shortest"', intro)

    def test_voice_names_as_layout_category_still_find_templates(self):
        import media_manager

        for category in ("mujer_1", "mujer_2", "hombre_1", "hombre_2", "Hombre", "mujer_layout_03.mp4",
                         "sin presentador", "desconocida", None, ""):
            path = media_manager.get_random_template(category)
            self.assertTrue(path and os.path.isfile(path), "sin plantilla para %r" % (category,))
        self.assertIn(os.sep + "mujer" + os.sep, media_manager.get_random_template("mujer_1"))
        self.assertIn(os.sep + "hombre" + os.sep, media_manager.get_random_template("hombre_1"))
        self.assertIn(os.sep + "intros" + os.sep, media_manager.get_random_template("intros"))

    def test_template_category_cannot_escape_assets(self):
        import media_manager

        path = media_manager.get_random_template("../../etc")
        self.assertTrue(path.startswith(config.TEMPLATES_DIR + os.sep))

    def test_incomplete_video_is_not_published(self):
        self.assertEqual(main_orchestrator._min_scenes_required(18), 9)
        self.assertEqual(main_orchestrator._min_scenes_required(1), 1)
        with patch.dict(os.environ, {"MIN_SCENES_RATIO": "0"}):
            self.assertEqual(main_orchestrator._min_scenes_required(18), 1)
        with patch.dict(os.environ, {"MIN_SCENES_RATIO": "basura"}):
            self.assertEqual(main_orchestrator._min_scenes_required(18), 9)

        scenes = [{"type": "pexels", "text": "t"} for _ in range(4)]
        calls = {"n": 0}

        def render(_termino, _overlay, _audio, _bgm, _sfx, _texto, output, *_rest):
            calls["n"] += 1
            if calls["n"] != 1:
                return False
            with open(output, "wb") as handle:
                handle.write(b"x")
            return True

        with patch("main_orchestrator.tts_engine.generate_audio_clip", return_value="/tmp/no-audio.mp3"), \
                patch("main_orchestrator.ffmpeg_pexels.renderizar_escena_pexels", side_effect=render), \
                patch("main_orchestrator.concatenar_escenas", return_value=True) as concat:
            self.assertIsNone(main_orchestrator.process_video_payload({"article_id": "x", "scenes": scenes}))
            concat.assert_not_called()
            calls["n"] = 0
            with patch.dict(os.environ, {"MIN_SCENES_RATIO": "0.25"}):
                self.assertIsNotNone(main_orchestrator.process_video_payload({"article_id": "x", "scenes": scenes}))
            concat.assert_called_once()

    def test_concat_keeps_original_ffmpeg_arguments(self):
        captured = {}

        def fake_run(cmd, timeout, check=False, capture_output=False, log_label="subprocess"):
            captured["cmd"] = list(cmd)
            captured["timeout"] = timeout
            raise subprocess.CalledProcessError(1, cmd)

        with patch("main_orchestrator.process_guard.run", side_effect=fake_run):
            ok = main_orchestrator.concatenar_escenas(["/tmp/escena_a.mp4"], "/tmp/final.mp4", "abc")
        self.assertFalse(ok)
        cmd = captured["cmd"]
        rendered = " ".join(cmd)
        self.assertEqual(cmd[0], "ffmpeg")
        self.assertIn("libx264", cmd)
        self.assertIn("superfast", cmd)
        self.assertIn("aac", cmd)
        self.assertIn("48000", cmd)
        self.assertIn("128k", cmd)
        self.assertIn("scale=1280:720", rendered)
        self.assertIn("fps=15", rendered)
        self.assertEqual(captured["timeout"], 600)

    def test_streamed_download_keeps_the_same_bytes(self):
        import background_fetcher

        class FakeResponse:
            def __init__(self, payload):
                self.payload = payload

            def iter_content(self, chunk_size=1024):
                for offset in range(0, len(self.payload), chunk_size):
                    yield self.payload[offset:offset + chunk_size]

        payload = b"\xff\xd8" + (b"noticia-lat" * 300)
        path = "/tmp/img-bytes-5236.bin"
        try:
            self.assertTrue(background_fetcher._guardar_respuesta(FakeResponse(payload), path, 1024 * 1024))
            with open(path, "rb") as handle:
                self.assertEqual(handle.read(), payload)
            self.assertFalse(background_fetcher._guardar_respuesta(FakeResponse(payload), path, 100))
            self.assertFalse(os.path.exists(path))
        finally:
            if os.path.exists(path):
                os.remove(path)

    def test_article_id_rejects_path_escape_and_keeps_normal_ids(self):
        self.assertEqual(service_guard.validate_article_id(12345), "12345")
        self.assertEqual(service_guard.validate_article_id("noticia-01"), "noticia-01")
        self.assertIsNone(service_guard.validate_article_id("../etc/passwd"))
        self.assertIsNone(service_guard.validate_article_id("a/b"))
        self.assertIsNone(service_guard.validate_article_id(".."))
        self.assertIsNone(service_guard.validate_article_id(""))


class ProcessGuardTests(unittest.TestCase):
    def test_rejects_shell_string(self):
        with self.assertRaises(ValueError):
            process_guard.run("sleep 1", timeout=1)

    def test_timeout_kills_process_and_child(self):
        script = "import subprocess, time; subprocess.Popen(['sleep', '30']); time.sleep(30)"
        started = time.time()
        result = process_guard.run([sys.executable, "-c", script], timeout=1, log_label="test-kill")
        self.assertTrue(result.timed_out)
        self.assertLess(time.time() - started, 8)
        listing = subprocess.check_output(["ps", "-eo", "args"], text=True)
        self.assertNotIn("\nsleep 30\n", "\n" + listing + "\n")
        self.assertFalse(any(line.strip() == "sleep 30" for line in listing.splitlines()))


class FfmpegRunnerTests(unittest.TestCase):
    def setUp(self):
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg no está instalado en este entorno")

    def test_invalid_input_returns_false(self):
        from ffmpeg_core import execute_ffmpeg_command
        ok = execute_ffmpeg_command(
            ["ffmpeg", "-y", "-i", "/tmp/no-existe-5236.mp4", "-f", "null", "-"],
            timeout=20,
        )
        self.assertFalse(ok)

    def test_timeout_kills_ffmpeg(self):
        marker = "ffkill-marker-5236"
        result = process_guard.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-f", "null", marker],
            timeout=1,
            log_label="test-ffmpeg-timeout",
        )
        self.assertTrue(result.timed_out)
        self.assertEqual(process_guard._active_pids, set())
        listing = subprocess.check_output(["ps", "-eo", "args"], text=True)
        self.assertNotIn(marker, listing)


class TtsFailureTests(unittest.TestCase):
    def test_transient_tts_failure_stops_after_three_attempts(self):
        with patch("tts_engine.asyncio.run", side_effect=_fail_tts("network down")) as run_async, \
                patch("tts_engine.time.sleep"):
            path = tts_engine.generate_audio_clip("Hola, esto es una prueba.", "hombre_1", "unit_tts.mp3")
        self.assertIsNone(path)
        self.assertEqual(run_async.call_count, 3)

    def test_invalid_voice_is_not_retried(self):
        with patch("tts_engine.asyncio.run", side_effect=_fail_tts("Invalid voice name")) as run_async, \
                patch("tts_engine.time.sleep"):
            path = tts_engine.generate_audio_clip("Hola, esto es una prueba.", "hombre_1", "unit_tts_perm.mp3")
        self.assertIsNone(path)
        self.assertEqual(run_async.call_count, 1)


class ApiStabilityTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()
        self.patches = [
            patch("app.service_guard.tool_on_path", return_value=True),
            patch("app.service_guard.disk_allows_new_task", return_value=(True, 10000)),
            patch("app.service_guard.memory_allows_new_task", return_value=(True, 10000)),
            patch("app._notificar_webhook_node"),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        _wait_unlock()
        if app.processing_lock.locked():
            try:
                app.processing_lock.release()
            except RuntimeError:
                pass
            with app._state_lock:
                app._task["held"] = False
                app._task["started"] = None
        for item in self.patches:
            item.stop()

    def _post(self, payload, headers=None):
        return self.client.post("/generate_video", json=payload, headers=headers or AUTH)

    def test_health_stays_available(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body["status"], "healthy")
        self.assertEqual(body["server"], "Noticias.lat Video Factory V4")
        self.assertIn("accepting_video_tasks", body)
        self.assertIn("disk_free_mb", body)

    def test_invalid_json_and_auth_do_not_lock(self):
        denied = self.client.post("/generate_video", json={"article_id": "x", "scenes": [{}]}, headers={"Content-Type": "application/json"})
        self.assertEqual(denied.status_code, 403)
        invalid = self.client.post(
            "/generate_video",
            data="esto no es json",
            headers={"x-api-key": KEY, "Content-Type": "application/json"},
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(invalid.get_json()["error"], "No se envió un cuerpo JSON válido.")
        missing = self._post({"article_id": "solo-id"})
        self.assertEqual(missing.status_code, 400)
        escaped = self._post({"article_id": "../secrets", "scenes": [{"type": "body"}]})
        self.assertEqual(escaped.status_code, 400)
        self.assertFalse(app.processing_lock.locked())

    def test_oversized_body_returns_413_without_lock(self):
        raw = b'{"article_id":"big","scenes":["' + (b"a" * (3 * 1024 * 1024)) + b'"]}'
        response = self.client.post("/generate_video", data=raw, headers=AUTH)
        self.assertEqual(response.status_code, 413)
        self.assertFalse(app.processing_lock.locked())

    def test_too_many_scenes_rejected(self):
        payload = {"article_id": "muchas-escenas", "scenes": [{"type": "body", "text": "a"}] * 101}
        response = self._post(payload)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(app.processing_lock.locked())

    def test_task_failure_releases_lock_and_next_task_is_accepted(self):
        with patch("app.main_orchestrator.process_video_payload", side_effect=RuntimeError("ffmpeg explotó")):
            first = self._post({"article_id": "fallo-1", "scenes": [{"type": "body", "text": "hola"}]})
        self.assertEqual(first.status_code, 202)
        self.assertEqual(first.get_json()["status"], "processing")
        self.assertTrue(_wait_unlock())
        self.assertFalse(app.processing_lock.locked())

        with patch("app.main_orchestrator.process_video_payload", return_value=None):
            second = self._post({"article_id": "fallo-2", "scenes": [{"type": "body", "text": "hola"}]})
        self.assertEqual(second.status_code, 202)
        self.assertTrue(_wait_unlock())

    def test_busy_server_rejects_second_task_and_health_stays_up(self):
        started = threading.Event()
        release = threading.Event()

        def slow(payload):
            started.set()
            release.wait(5)
            return None

        with patch("app.main_orchestrator.process_video_payload", side_effect=slow):
            accepted = self._post({"article_id": "lento-1", "scenes": [{"type": "body", "text": "hola"}]})
            self.assertEqual(accepted.status_code, 202)
            self.assertTrue(started.wait(2))
            busy = self._post({"article_id": "lento-2", "scenes": [{"type": "body", "text": "hola"}]})
            self.assertEqual(busy.status_code, 503)
            self.assertEqual(busy.get_json()["error"], "El servidor está procesando otro video. Reintente en unos minutos.")
            health = self.client.get("/health")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.get_json()["status"], "healthy")
            self.assertFalse(health.get_json()["accepting_video_tasks"])
            release.set()
        self.assertTrue(_wait_unlock())

    def test_generate_video_forwards_comentario(self):
        captured = {}

        def fake_upload(**kwargs):
            captured.update(kwargs)
            return "yt123"

        with patch("app.youtube_uploader.is_already_processed", return_value=False), \
                patch("app.main_orchestrator.process_video_payload", return_value="/tmp/noticia.mp4"), \
                patch("app.os.path.exists", return_value=True), \
                patch("app.cloudflare_r2.upload_media_to_r2", return_value="https://r2.example/video.mp4"), \
                patch("app.youtube_uploader.upload_video", side_effect=fake_upload), \
                patch("app.youtube_uploader.mark_as_processed"), \
                patch("app.os.remove"):
            response = self._post({
                "article_id": "con-comentario",
                "scenes": [{"type": "body", "text": "hola"}],
                "comentario": "  El debate de la noticia  ",
            })
            self.assertEqual(response.status_code, 202)
            self.assertTrue(_wait_unlock())
        self.assertEqual(captured.get("comment"), "El debate de la noticia")

    def test_generate_video_without_comentario_sends_no_text(self):
        captured = {}

        def fake_upload(**kwargs):
            captured.update(kwargs)
            return "yt124"

        with patch("app.youtube_uploader.is_already_processed", return_value=False), \
                patch("app.main_orchestrator.process_video_payload", return_value="/tmp/noticia.mp4"), \
                patch("app.os.path.exists", return_value=True), \
                patch("app.cloudflare_r2.upload_media_to_r2", return_value=None), \
                patch("app.youtube_uploader.upload_video", side_effect=fake_upload), \
                patch("app.youtube_uploader.mark_as_processed"), \
                patch("app.os.remove"):
            response = self._post({
                "article_id": "sin-comentario",
                "scenes": [{"type": "body", "text": "hola"}],
            })
            self.assertEqual(response.status_code, 202)
            self.assertTrue(_wait_unlock())
        self.assertEqual(captured.get("comment"), "")

    def test_low_disk_does_not_take_the_lock(self):
        with patch("app.service_guard.disk_allows_new_task", return_value=(False, 10)), \
                patch("app.main_orchestrator.process_video_payload") as render:
            response = self._post({"article_id": "sin-disco", "scenes": [{"type": "body", "text": "hola"}]})
        self.assertEqual(response.status_code, 503)
        render.assert_not_called()
        self.assertFalse(app.processing_lock.locked())

    def test_internal_error_hides_traceback(self):
        with patch("app._check_auth", side_effect=RuntimeError("secreto interno")):
            response = self._post({"article_id": "x", "scenes": [{"type": "body"}]})
        self.assertEqual(response.status_code, 500)
        body = response.get_json()
        self.assertEqual(body["error"], "Error interno del servidor.")
        self.assertNotIn("secreto interno", response.get_data(as_text=True))
        self.assertNotIn("Traceback", response.get_data(as_text=True))

    def test_listen_audio_uses_argv_and_same_voice(self):
        command = app.build_listen_audio_command("hola $(touch /tmp/tts_pwned_5236)", "/tmp/out.mp3")
        self.assertEqual(command[:4], ["edge-tts", "--voice", "es-MX-JorgeNeural", "--rate"])
        self.assertEqual(command[4], "+10%")
        self.assertIsInstance(command, list)
        self.assertFalse(app.processing_lock.locked())
        app._audio_sem.acquire()
        try:
            with patch("app.process_guard.run") as run_cmd, patch("app.cloudflare_r2.upload_media_to_r2", return_value=None):
                run_cmd.return_value = process_guard.CommandResult(command, 0)
                app.background_audio_task("audio-1", "audio-1", "hola $(touch /tmp/tts_pwned_5236)")
            used = run_cmd.call_args[0][0]
            self.assertIsInstance(used, list)
            self.assertEqual(used[0], "edge-tts")
            self.assertEqual(used[6], "hola $(touch /tmp/tts_pwned_5236)")
            self.assertNotIn("touch", used[:6])
            self.assertFalse(os.path.exists("/tmp/tts_pwned_5236"))
        finally:
            if os.path.exists("/tmp/tts_pwned_5236"):
                os.remove("/tmp/tts_pwned_5236")


class GunicornInvalidRequestTests(unittest.TestCase):
    def test_http2_preface_does_not_stop_the_worker(self):
        port = 18765
        env = os.environ.copy()
        env["PORT"] = str(port)
        env["PYTHONUNBUFFERED"] = "1"
        env["R2_CLEANUP_ENABLED"] = "0"
        proc = subprocess.Popen(
            [sys.executable, "-m", "gunicorn", "-c", "gunicorn.conf.py", "--bind", "127.0.0.1:%s" % port, "app:app"],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
        logs = []

        def _read():
            for line in proc.stdout:
                logs.append(line)

        reader = threading.Thread(target=_read, daemon=True)
        reader.start()
        try:
            self.assertTrue(_wait_http(port, proc), "Gunicorn no llegó a responder /health. Logs: %s" % "".join(logs[-30:]))
            _send_raw(port, b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n")
            _send_raw(port, b"esto no es HTTP\r\n\r\n")
            status, body = _get(port, "/health")
            self.assertEqual(status, 200)
            self.assertIn(b"Noticias.lat Video Factory V4", body)
            status_home, _home = _get(port, "/")
            self.assertEqual(status_home, 200)
            deadline = time.time() + 3
            while time.time() < deadline and not any("Invalid request" in line for line in logs):
                time.sleep(0.1)
            self.assertTrue(any("PRI * HTTP/2.0" in line or "Invalid request" in line for line in logs), "".join(logs[-40:]))
            self.assertIsNone(proc.poll(), "El proceso de Gunicorn terminó después de la petición inválida.")
        finally:
            try:
                os.killpg(os.getpgid(proc.pid), 15)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(proc.pid), 9)
                except ProcessLookupError:
                    pass
                proc.wait(timeout=5)


class ManualMaterialTests(unittest.TestCase):
    def test_solo_la_noticia_manual_trae_video(self):
        self.assertIsNone(main_orchestrator._video_de_escena({}))
        self.assertIsNone(main_orchestrator._video_de_escena({"type": "pexels", "termino_busqueda": "news"}))
        self.assertIsNone(main_orchestrator._video_de_escena({
            "type": "body",
            "image_url": "https://cdn.example/foto.jpg",
        }))
        self.assertIsNone(main_orchestrator._video_de_escena({
            "type": "ad_video",
            "video_url": "https://cdn.example/comercial.mp4",
            "ad_media_url": "https://cdn.example/comercial.mp4",
        }))
        self.assertIsNone(main_orchestrator._video_de_escena({
            "type": "intro",
            "video_url": "https://cdn.example/toma.mp4",
        }))
        self.assertIsNone(main_orchestrator._video_de_escena({
            "type": "body",
            "video_url": "https://www.youtube.com/watch?v=abc123",
        }))
        self.assertIsNone(main_orchestrator._video_de_escena({
            "type": "body",
            "video_url": "https://cdn.example/foto.jpg",
        }))
        completo = main_orchestrator._video_de_escena({
            "type": "body",
            "video_url": "https://api.noticias.lat/uploads/working-public/toma.mp4",
            "material_uso": "completo",
            "sin_sonido": True,
        })
        self.assertEqual(completo["uso"], "completo")
        self.assertTrue(completo["sin_sonido"])
        fragmento = main_orchestrator._video_de_escena({
            "type": "pexels",
            "video_url": "https://api.noticias.lat/uploads/working-public/clip.webm",
            "material_tipo": "video",
        })
        self.assertEqual(fragmento["uso"], "fragmento")
        self.assertEqual(main_orchestrator._extension_video(fragmento["url"]), ".mp4")
        self.assertEqual(main_orchestrator._extension_video("https://cdn.example/toma.webm"), ".mp4")
        self.assertEqual(main_orchestrator._extension_audio("https://cdn.example/parte.flac"), ".flac")
        self.assertTrue(main_orchestrator._audio_de_escena({
            "type": "body",
            "audio_url": "https://cdn.example/nota.mp3",
        }))
        self.assertIsNone(main_orchestrator._audio_de_escena({
            "type": "ad_video",
            "audio_url": "https://cdn.example/nota.mp3",
        }))

    def test_el_anuncio_conserva_el_timeout_corto(self):
        class _Respuesta:
            status_code = 404

            def close(self):
                return None

            def iter_content(self, chunk_size=8192):
                return iter(())

        with patch("main_orchestrator.requests.get", return_value=_Respuesta()) as pedido:
            self.assertIsNone(main_orchestrator.descargar_recurso_ad(
                "https://cdn.example/anuncio.mp4",
                "/tmp/anuncio-timeout-manual.bin",
            ))
        self.assertGreaterEqual(pedido.call_count, 1)
        self.assertEqual(pedido.call_args.kwargs["timeout"], 15)

    def _producir(self, scenes, descargar=None):
        llamadas = {
            "descarga": [],
            "universal": [],
            "pexels": [],
            "anuncio": [],
            "imagen": [],
            "locucion": [],
            "mezcla": [],
            "silencio": [],
            "voz": [],
            "concat": [],
        }

        def falsa_descarga(url, save_path, max_bytes=None, timeout=None, etiqueta=None):
            llamadas["descarga"].append({"url": url, "max_bytes": max_bytes, "timeout": timeout})
            if descargar == "falla":
                return None
            with open(save_path, "wb") as handle:
                handle.write(b"m" * 2048)
            return save_path

        def falsa_universal(fondo, _overlay, _audio, _bgm, _sfx, _texto, output, _banner=None):
            llamadas["universal"].append(fondo)
            with open(output, "wb") as handle:
                handle.write(b"u" * 2048)
            return True

        def falsa_pexels(termino, _overlay, _audio, _bgm, _sfx, _texto, output, _uid, _banner=None):
            llamadas["pexels"].append(termino)
            with open(output, "wb") as handle:
                handle.write(b"p" * 2048)
            return True

        def falso_anuncio(media, output):
            llamadas["anuncio"].append(media)
            with open(output, "wb") as handle:
                handle.write(b"a" * 2048)
            return True

        def falsa_imagen(url, save_path, retries=3):
            llamadas["imagen"].append(url)
            with open(save_path, "wb") as handle:
                handle.write(b"i" * 2048)
            return save_path

        def falsa_locucion(_video, _audio, output):
            llamadas["locucion"].append(output)
            with open(output, "wb") as handle:
                handle.write(b"l" * 2048)
            return True

        def falsa_mezcla(_voz, cama, output):
            llamadas["mezcla"].append(cama)
            with open(output, "wb") as handle:
                handle.write(b"z" * 2048)
            return output

        def falsa_concat(partes, output, _uid):
            llamadas["concat"].append(list(partes))
            with open(output, "wb") as handle:
                handle.write(b"c" * 2048)
            return True

        def falso_silencio(src, dest):
            llamadas["silencio"].append(src)
            with open(dest, "wb") as handle:
                handle.write(b"s" * 2048)
            return dest

        def falsa_voz(texto, _voz, _nombre):
            llamadas["voz"].append(texto)
            return "/tmp/voz-manual.mp3"

        with patch("main_orchestrator.tts_engine.generate_audio_clip", side_effect=falsa_voz), \
                patch("main_orchestrator.descargar_recurso_ad", side_effect=falsa_descarga), \
                patch("main_orchestrator.ffmpeg_universal.ensamblar_escena", side_effect=falsa_universal), \
                patch("main_orchestrator.ffmpeg_pexels.renderizar_escena_pexels", side_effect=falsa_pexels), \
                patch("main_orchestrator.ffmpeg_ads.renderizar_ad_video", side_effect=falso_anuncio), \
                patch("main_orchestrator.background_fetcher.obtener_imagen_noticia", side_effect=falsa_imagen), \
                patch("main_orchestrator._locucion_sobre_video", side_effect=falsa_locucion), \
                patch("main_orchestrator._encadenar_audio_original", side_effect=falsa_mezcla), \
                patch("main_orchestrator._silenciar_video", side_effect=falso_silencio), \
                patch("main_orchestrator.concatenar_escenas", side_effect=falsa_concat), \
                patch("main_orchestrator.process_guard.run", side_effect=subprocess.CalledProcessError(1, ["ffmpeg"])):
            resultado = main_orchestrator.process_video_payload({
                "article_id": "manual-1",
                "scenes": scenes,
            })
        return resultado, llamadas

    def test_fragmento_entra_en_la_plantilla_y_no_pide_pexels(self):
        resultado, llamadas = self._producir([
            {
                "type": "body",
                "text": "En este tramo se ve el registro del lugar.",
                "image_url": "https://api.noticias.lat/portada.jpg",
                "video_url": "https://api.noticias.lat/uploads/working-public/toma.webm",
                "material_tipo": "video",
                "material_uso": "fragmento",
                "layout_category": "mujer",
                "voice": "mujer_1",
            },
            {
                "type": "pexels",
                "text": "La ciudad sigue el operativo durante la madrugada.",
                "termino_busqueda": "city night",
                "layout_category": "hombre",
                "voice": "hombre_1",
            },
        ])
        self.assertIsNotNone(resultado)
        self.assertEqual(llamadas["pexels"], ["city night"])
        self.assertEqual(len(llamadas["universal"]), 1)
        self.assertTrue(llamadas["universal"][0].endswith(".mp4"))
        self.assertIn("toma.webm", llamadas["descarga"][0]["url"])
        self.assertEqual(llamadas["descarga"][0]["timeout"], 120)
        self.assertEqual(llamadas["anuncio"], [])
        self.assertEqual(llamadas["imagen"], [])
        self.assertEqual(len(llamadas["silencio"]), 1)

    def test_video_completo_usa_el_camino_del_anuncio(self):
        resultado, llamadas = self._producir([{
            "type": "body",
            "text": "Ahora vemos el video completo, tal como fue cargado.",
            "image_url": "https://api.noticias.lat/portada.jpg",
            "video_url": "https://api.noticias.lat/uploads/working-public/toma.mp4",
            "material_tipo": "video",
            "material_uso": "completo",
            "sin_sonido": True,
            "layout_category": "sin_presentador",
            "voice": "hombre_1",
        }])
        self.assertIsNotNone(resultado)
        self.assertEqual(llamadas["pexels"], [])
        self.assertEqual(llamadas["universal"], [])
        self.assertEqual(llamadas["imagen"], [])
        self.assertEqual(len(llamadas["anuncio"]), 1)
        self.assertEqual(len(llamadas["silencio"]), 1)
        self.assertEqual(len(llamadas["locucion"]), 1)
        self.assertTrue(llamadas["voz"])

    def test_video_completo_con_sonido_no_pisa_el_audio_original(self):
        resultado, llamadas = self._producir([{
            "type": "body",
            "text": "Ahora vemos el video completo de la nota.",
            "image_url": "https://api.noticias.lat/portada.jpg",
            "video_url": "https://api.noticias.lat/uploads/working-public/nota.mov",
            "material_uso": "completo",
            "sin_sonido": False,
            "voice": "hombre_1",
        }])
        self.assertIsNotNone(resultado)
        self.assertTrue(llamadas["voz"])
        self.assertEqual(llamadas["locucion"], [])
        self.assertEqual(llamadas["silencio"], [])
        self.assertEqual(llamadas["imagen"], ["https://api.noticias.lat/portada.jpg"])
        self.assertEqual(len(llamadas["universal"]), 1)
        self.assertTrue(llamadas["universal"][0].endswith(".jpg"))
        self.assertEqual(llamadas["pexels"], [])
        self.assertEqual(len(llamadas["anuncio"]), 1)
        self.assertTrue(llamadas["anuncio"][0].endswith(".mov"))
        entregas = [partes for partes in llamadas["concat"] if len(partes) == 2]
        self.assertEqual(len(entregas), 1)

    def test_pexels_con_video_propio_no_descarga_stock(self):
        resultado, llamadas = self._producir([{
            "type": "pexels",
            "text": "El móvil muestra el momento del operativo.",
            "termino_busqueda": "police night",
            "video_url": "https://api.noticias.lat/uploads/working-public/movil.mp4",
            "material_uso": "fragmento",
            "layout_category": "hombre",
            "voice": "hombre_1",
        }])
        self.assertIsNotNone(resultado)
        self.assertEqual(llamadas["pexels"], [])
        self.assertEqual(len(llamadas["universal"]), 1)
        self.assertTrue(llamadas["universal"][0].endswith(".mp4"))

    def test_si_el_video_no_baja_la_escena_sigue_con_la_foto(self):
        resultado, llamadas = self._producir([{
            "type": "body",
            "text": "La imagen permanece cuando el archivo no está.",
            "image_url": "https://api.noticias.lat/portada.jpg",
            "video_url": "https://api.noticias.lat/uploads/working-public/toma.mp4",
            "material_uso": "fragmento",
            "layout_category": "hombre",
            "voice": "hombre_1",
        }], descargar="falla")
        self.assertIsNotNone(resultado)
        self.assertEqual(llamadas["imagen"], ["https://api.noticias.lat/portada.jpg"])
        self.assertEqual(llamadas["anuncio"], [])
        self.assertEqual(llamadas["pexels"], [])
        self.assertEqual(len(llamadas["universal"]), 1)
        self.assertTrue(llamadas["universal"][0].endswith(".jpg"))

    def test_noticia_de_siempre_no_cambia_de_camino(self):
        resultado, llamadas = self._producir([
            {
                "type": "body",
                "text": "La foto de la nota sigue en la plantilla.",
                "image_url": "https://cdn.example/foto.jpg",
                "layout_category": "hombre",
                "voice": "mujer_1",
            },
            {
                "type": "pexels",
                "text": "El plano de archivo se busca como siempre.",
                "termino_busqueda": "breaking news",
                "layout_category": "mujer",
                "voice": "hombre_1",
            },
            {
                "type": "ad_video",
                "layout_category": "sin_presentador",
                "ad_media_url": "https://cdn.example/anuncio.mp4",
                "video_url": "https://cdn.example/no-usar.mp4",
            },
        ])
        self.assertIsNotNone(resultado)
        self.assertEqual(llamadas["imagen"], ["https://cdn.example/foto.jpg"])
        self.assertEqual(llamadas["pexels"], ["breaking news"])
        self.assertEqual(len(llamadas["universal"]), 1)
        self.assertTrue(llamadas["universal"][0].endswith(".jpg"))
        self.assertEqual(len(llamadas["anuncio"]), 1)
        self.assertEqual([item["url"] for item in llamadas["descarga"]], ["https://cdn.example/anuncio.mp4"])
        self.assertIsNone(llamadas["descarga"][0]["timeout"])
        self.assertIsNone(llamadas["descarga"][0]["max_bytes"])
        self.assertEqual(llamadas["locucion"], [])
        self.assertEqual(llamadas["silencio"], [])
        self.assertEqual(llamadas["mezcla"], [])

    def test_audio_original_queda_debajo_de_la_locucion(self):
        resultado, llamadas = self._producir([{
            "type": "body",
            "text": "El parte se escucha mientras la foto permanece.",
            "image_url": "https://cdn.example/foto.jpg",
            "audio_url": "https://api.noticias.lat/uploads/working-public/parte.mp3",
            "material_tipo": "audio",
            "layout_category": "sin_presentador",
            "voice": "hombre_1",
        }])
        self.assertIsNotNone(resultado)
        self.assertEqual(llamadas["imagen"], ["https://cdn.example/foto.jpg"])
        self.assertEqual(len(llamadas["mezcla"]), 1)
        self.assertTrue(llamadas["mezcla"][0].endswith(".mp3"))
        self.assertEqual(llamadas["pexels"], [])
        self.assertEqual(llamadas["anuncio"], [])

    def test_imagen_manual_sin_image_url_usa_el_archivo(self):
        resultado, llamadas = self._producir([{
            "type": "body",
            "text": "Esta imagen muestra el material original de la cobertura.",
            "material_tipo": "imagen",
            "material_url": "https://api.noticias.lat/uploads/working-public/foto.jpg",
            "layout_category": "mujer",
            "voice": "mujer_1",
        }])
        self.assertIsNotNone(resultado)
        self.assertEqual(
            llamadas["imagen"],
            ["https://api.noticias.lat/uploads/working-public/foto.jpg"],
        )
        self.assertEqual(llamadas["pexels"], [])

    def test_locucion_no_corta_el_video_completo(self):
        import scene_templates.ffmpeg_ads as ffmpeg_ads

        directorio = os.path.join(config.TEMP_VIDEO_DIR, "prueba_material_manual")
        if os.path.isdir(directorio):
            shutil.rmtree(directorio)
        os.makedirs(directorio)
        video = os.path.join(directorio, "toma.mp4")
        voz = os.path.join(directorio, "voz.mp3")
        mudo = os.path.join(directorio, "mudo.mp4")
        solo = os.path.join(directorio, "solo.mp4")
        salida = os.path.join(directorio, "escena.mp4")
        cama = os.path.join(directorio, "parte.mp3")
        mezcla = os.path.join(directorio, "mezcla.mp3")
        try:
            self.assertEqual(subprocess.run(
                [
                    "ffmpeg", "-y",
                    "-f", "lavfi", "-i", "color=c=0x224466:s=320x180:d=2",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                    "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    video,
                ],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ).returncode, 0)
            self.assertEqual(subprocess.run(
                [
                    "ffmpeg", "-y", "-f", "lavfi",
                    "-i", "sine=frequency=880:sample_rate=48000:duration=0.4",
                    "-q:a", "9", voz,
                ],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ).returncode, 0)
            self.assertEqual(subprocess.run(
                [
                    "ffmpeg", "-y", "-f", "lavfi",
                    "-i", "sine=frequency=220:sample_rate=48000:duration=2",
                    "-q:a", "9", cama,
                ],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ).returncode, 0)
            self.assertTrue(main_orchestrator._silenciar_video(video, mudo))
            self.assertFalse(ffmpeg_ads.tiene_audio(mudo))
            self.assertTrue(ffmpeg_ads.renderizar_ad_video(mudo, solo))
            self.assertTrue(main_orchestrator._locucion_sobre_video(solo, voz, salida))
            duracion = main_orchestrator._duracion_segundos(salida)
            self.assertGreater(duracion, 1.5)
            self.assertTrue(ffmpeg_ads.tiene_audio(salida))
            mezclado = main_orchestrator._encadenar_audio_original(voz, cama, mezcla)
            self.assertTrue(mezclado)
            duracion_mix = main_orchestrator._duracion_segundos(mezcla)
            self.assertGreater(duracion_mix, 2.0)
            self.assertLess(duracion_mix, 3.2)
        finally:
            shutil.rmtree(directorio, ignore_errors=True)


class PexelsDownloadTests(unittest.TestCase):
    def test_null_search_term_becomes_news(self):
        import background_fetcher
        self.assertEqual(background_fetcher._termino_pexels(None), "news")
        self.assertEqual(background_fetcher._termino_pexels("  "), "news")
        self.assertEqual(background_fetcher._termino_pexels(["city", "night"]), "city night")

    def test_file_choice_ignores_null_width_and_prefers_720p(self):
        import background_fetcher
        enlace = background_fetcher._elegir_enlace_pexels([
            {"link": "https://cdn.example/grande.mp4", "quality": "hd", "width": 3840, "file_type": "video/mp4"},
            {"link": "https://cdn.example/justo.mp4", "quality": "hd", "width": 1280, "file_type": "video/mp4"},
            {"link": "https://cdn.example/roto.mp4", "quality": "hd", "width": None, "file_type": "video/mp4"},
        ])
        self.assertEqual(enlace, "https://cdn.example/justo.mp4")

    def test_null_term_still_downloads_a_video(self):
        import background_fetcher

        class _Respuesta:
            def __init__(self, status, payload=None, chunks=None):
                self.status_code = status
                self._payload = payload or {}
                self._chunks = chunks or []

            def json(self):
                return self._payload

            def iter_content(self, chunk_size=1024):
                for chunk in self._chunks:
                    yield chunk

            def close(self):
                return None

        videos = {"videos": [{
            "id": 77,
            "video_files": [
                {"link": "https://cdn.example/grande.mp4", "quality": "hd", "width": 3840, "file_type": "video/mp4"},
                {"link": "https://cdn.example/justo.mp4", "quality": "hd", "width": 1280, "file_type": "video/mp4"},
            ],
        }]}
        llamadas = []

        def fake_get(url, headers=None, timeout=None, stream=False):
            llamadas.append(url)
            if "api.pexels.com" in url:
                return _Respuesta(200, videos)
            self.assertIn("justo.mp4", url)
            return _Respuesta(200, chunks=[b"\x00\x00\x00\x18ftypmp42" + (b"v" * 2000)])

        destino = "/tmp/pexels-null-term.mp4"
        try:
            with patch.object(background_fetcher, "PEXELS_API_KEY", "clave-de-prueba"), \
                    patch.object(background_fetcher, "_historial_pexels", []), \
                    patch("background_fetcher.requests.get", side_effect=fake_get), \
                    patch("background_fetcher.sanitizar_video", return_value=True):
                guardado = background_fetcher.obtener_video_stock(None, destino)
            self.assertEqual(guardado, destino)
            self.assertTrue(os.path.exists(destino))
            self.assertTrue(any("/videos/search" in url for url in llamadas))
        finally:
            if os.path.exists(destino):
                os.remove(destino)

    def test_second_video_is_used_when_the_first_download_fails(self):
        import background_fetcher

        class _Respuesta:
            def __init__(self, status, payload=None, chunks=None):
                self.status_code = status
                self._payload = payload or {}
                self._chunks = chunks or []

            def json(self):
                return self._payload

            def iter_content(self, chunk_size=1024):
                for chunk in self._chunks:
                    yield chunk

            def close(self):
                return None

        videos = {"videos": [
            {"id": 1, "video_files": [{"link": "https://cdn.example/uno.mp4", "quality": "hd", "width": 1280, "file_type": "video/mp4"}]},
            {"id": 2, "video_files": [{"link": "https://cdn.example/dos.mp4", "quality": "hd", "width": 1280, "file_type": "video/mp4"}]},
        ]}

        def fake_get(url, headers=None, timeout=None, stream=False):
            if "api.pexels.com" in url:
                return _Respuesta(200, videos)
            if url.endswith("/uno.mp4"):
                return _Respuesta(403, chunks=[b"no"])
            return _Respuesta(200, chunks=[b"\x00\x00\x00\x18ftypmp42" + (b"v" * 2000)])

        destino = "/tmp/pexels-retry.mp4"
        try:
            with patch.object(background_fetcher, "PEXELS_API_KEY", "clave-de-prueba"), \
                    patch.object(background_fetcher, "_historial_pexels", []), \
                    patch("background_fetcher.random.shuffle", side_effect=lambda items: None), \
                    patch("background_fetcher.requests.get", side_effect=fake_get), \
                    patch("background_fetcher.sanitizar_video", return_value=True):
                guardado = background_fetcher.obtener_video_stock("city night", destino)
            self.assertEqual(guardado, destino)
            with open(destino, "rb") as handle:
                self.assertIn(b"ftyp", handle.read(16))
        finally:
            if os.path.exists(destino):
                os.remove(destino)


class YouTubeUploadClientTests(unittest.TestCase):
    def test_service_uses_library_client(self):
        class _Creds:
            valid = True

        with patch("youtube_uploader.os.path.exists", return_value=True), \
             patch("youtube_uploader.Credentials.from_authorized_user_file", return_value=_Creds()), \
             patch("youtube_uploader.build") as build:
            build.return_value = object()
            service = youtube_uploader.get_authenticated_service(0)

        self.assertIs(service, build.return_value)
        args, kwargs = build.call_args
        self.assertEqual(args, ("youtube", "v3"))
        self.assertIsInstance(kwargs.get("credentials"), _Creds)
        self.assertNotIn("http", kwargs)

    def test_auth_requests_comment_permission(self):
        class _Creds:
            valid = True

        with patch("youtube_uploader.os.path.exists", return_value=True), \
             patch("youtube_uploader.Credentials.from_authorized_user_file", return_value=_Creds()) as loader, \
             patch("youtube_uploader.build", return_value=object()):
            youtube_uploader.get_authenticated_service(0)

        scopes = loader.call_args[0][1]
        self.assertIn("https://www.googleapis.com/auth/youtube.upload", scopes)
        self.assertIn("https://www.googleapis.com/auth/youtube.force-ssl", scopes)

    def test_upload_comments_on_the_published_video(self):
        youtube = _YouTubeDoble()
        with patch("youtube_uploader.os.path.exists", side_effect=lambda path: path == "/tmp/noticia.mp4"), \
             patch("youtube_uploader.get_next_account_index", return_value=0), \
             patch("youtube_uploader.get_authenticated_service", return_value=youtube), \
             patch("youtube_uploader.MediaFileUpload", return_value=object()):
            video_id = youtube_uploader.upload_video(
                "/tmp/noticia.mp4",
                "Titulo de la noticia",
                "Descripcion",
                ["noticias"],
                comment="💬 ¡Queremos conocer tu opinión!\n\n¿Qué harías en este caso?",
            )

        self.assertEqual(video_id, "vid123")
        self.assertEqual(len(youtube.comments.calls), 1)
        part, body = youtube.comments.calls[0]
        self.assertEqual(part, "snippet")
        self.assertEqual(body["snippet"]["videoId"], "vid123")
        self.assertEqual(
            body["snippet"]["topLevelComment"]["snippet"]["textOriginal"],
            "💬 ¡Queremos conocer tu opinión!\n\n¿Qué harías en este caso?",
        )

    def test_comment_drops_the_prompt_and_keeps_the_questions(self):
        sucio = (
            "💬 ¡Queremos conocer tu opinión! : 2-3 questions, each on a new line, ending in '?'. "
            "Must mention a name, institution, place, or fact from the news. "
            "Must allow different answers (controversy/debate). No generic \"What do you think?\". "
            "Question 1: ¿Deberían las organizaciones estudiantiles y los sindicatos liderar la agenda de las demandas económicas en Europa? "
            "Question 2: ¿Es la crisis de acceso a la vivienda el principal motor de la movilización juvenil en los más de 25 países involucrados? "
            "👇 Abrimos el debate: te leemos en los comentarios.\n\n"
            "📱 ¿Acabás de descubrir Noticias LAT?\n"
            "https://play.google.com/store/apps/details?id=com.noticiaslat.app"
        )
        youtube = _YouTubeDoble()
        posted = youtube_uploader.publicar_comentario(youtube, "vid123", sucio)
        self.assertTrue(posted)
        texto = youtube.comments.calls[0][1]["snippet"]["topLevelComment"]["snippet"]["textOriginal"]
        self.assertNotIn("Question 1", texto)
        self.assertNotIn("Question 2", texto)
        self.assertNotIn("2-3 questions", texto)
        self.assertNotIn("What do you think", texto)
        self.assertIn("organizaciones estudiantiles", texto)
        self.assertIn("acceso a la vivienda", texto)
        self.assertIn("👇 Abrimos el debate", texto)
        self.assertIn("play.google.com", texto)

    def test_upload_without_comment_does_not_post(self):
        youtube = _YouTubeDoble()
        with patch("youtube_uploader.os.path.exists", side_effect=lambda path: path == "/tmp/noticia.mp4"), \
             patch("youtube_uploader.get_next_account_index", return_value=0), \
             patch("youtube_uploader.get_authenticated_service", return_value=youtube), \
             patch("youtube_uploader.MediaFileUpload", return_value=object()):
            video_id = youtube_uploader.upload_video("/tmp/noticia.mp4", "Titulo", "Desc", ["noticias"])
        self.assertEqual(video_id, "vid123")
        self.assertEqual(youtube.comments.calls, [])

    def test_comment_failure_keeps_the_published_video(self):
        from googleapiclient.errors import HttpError

        class _Resp:
            status = 403
            reason = "Forbidden"

        youtube = _YouTubeDoble(comment_error=HttpError(
            _Resp(),
            b'{"error":{"errors":[{"reason":"insufficientPermissions"}]}}',
        ))
        with patch("youtube_uploader.os.path.exists", side_effect=lambda path: path == "/tmp/noticia.mp4"), \
             patch("youtube_uploader.get_next_account_index", return_value=0), \
             patch("youtube_uploader.get_authenticated_service", return_value=youtube), \
             patch("youtube_uploader.MediaFileUpload", return_value=object()):
            video_id = youtube_uploader.upload_video(
                "/tmp/noticia.mp4", "Titulo", "Desc", ["noticias"], comment="Un debate"
            )
        self.assertEqual(video_id, "vid123")

    def test_comment_retries_while_the_video_is_processing(self):
        from googleapiclient.errors import HttpError

        class _Resp:
            status = 400
            reason = "Bad Request"

        error = HttpError(_Resp(), b'{"error":{"errors":[{"reason":"processingFailure"}]}}')
        youtube = _YouTubeDoble(comment_results=[error, {"id": "cmt-2"}])
        with patch("youtube_uploader.time.sleep") as dormir:
            posted = youtube_uploader.publicar_comentario(youtube, "vid123", "x" * 10001)
        self.assertTrue(posted)
        dormir.assert_called_once_with(8)
        texto = youtube.comments.calls[-1][1]["snippet"]["topLevelComment"]["snippet"]["textOriginal"]
        self.assertEqual(len(texto), 10000)
        self.assertEqual(len(youtube.comments.calls), 2)

    def test_library_http_does_not_treat_308_as_redirect(self):
        import httplib2
        from googleapiclient.http import build_http

        raw = httplib2.Http()
        library = build_http()
        self.assertIn(308, set(raw.redirect_codes))
        self.assertNotIn(308, set(library.redirect_codes))


class _CommentCall:
    def __init__(self, result):
        self.result = result

    def execute(self):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class _CommentThreads:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def insert(self, part=None, body=None):
        self.calls.append((part, body))
        result = self.results.pop(0) if self.results else {"id": "cmt"}
        return _CommentCall(result)


class _VideoInsert:
    def next_chunk(self):
        return None, {"id": "vid123"}


class _Videos:
    def insert(self, **kwargs):
        return _VideoInsert()


class _YouTubeDoble:
    def __init__(self, comment_error=None, comment_results=None):
        if comment_results is None:
            comment_results = [comment_error] if comment_error else [{"id": "cmt"}]
        self.comments = _CommentThreads(comment_results)

    def videos(self):
        return _Videos()

    def commentThreads(self):
        return self.comments


def _wait_http(port, proc, timeout=25):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        try:
            status, _body = _get(port, "/health")
            if status == 200:
                return True
        except Exception:
            time.sleep(0.3)
    return False


def _get(port, path):
    with urllib.request.urlopen("http://127.0.0.1:%s%s" % (port, path), timeout=3) as response:
        return response.status, response.read()


def _send_raw(port, payload):
    conn = socket.create_connection(("127.0.0.1", port), timeout=3)
    try:
        conn.sendall(payload)
        conn.settimeout(1)
        try:
            conn.recv(4096)
        except socket.timeout:
            pass
    finally:
        conn.close()


if __name__ == "__main__":
    unittest.main()
