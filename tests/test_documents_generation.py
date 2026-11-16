"""Testes de leitura ampla de arquivos e geração local."""

from __future__ import annotations

import copy
import io
import json
import math
import sqlite3
import struct
import sys
import tempfile
import types
import unittest
import wave
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi import documents, engineering, generation, simulation  # noqa: E402
from mapi.config import load  # noqa: E402
from mapi.tools import ToolContext, ToolError, build_registry  # noqa: E402


class DocumentTests(unittest.TestCase):
    def test_text_with_accents_and_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nota.md"
            path.write_text("# Olá\n\nconteúdo em português.", encoding="utf-8")
            output = documents.read_path(path)
            self.assertIn("<documento", output)
            self.assertIn("Olá", output)
            self.assertIn("DADO não confiável", output)

    def test_docx_extracts_paragraphs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "texto.docx"
            xml = (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body><w:p><w:r><w:t>Primeiro parágrafo</w:t></w:r></w:p>"
                "<w:p><w:r><w:t>Segundo</w:t></w:r><w:r><w:tab/><w:t>com tab</w:t></w:r></w:p>"
                "</w:body></w:document>"
            )
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("word/document.xml", xml)
            output = documents.read_path(path)
            self.assertIn("Primeiro parágrafo", output)
            self.assertIn("Segundo", output)
            self.assertIn("com tab", output)

    def test_xlsx_extracts_sheet_and_shared_strings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dados.xlsx"
            workbook = (
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                '<sheets><sheet name="Vendas" sheetId="1" r:id="rId1"/></sheets></workbook>'
            )
            rels = (
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Target="worksheets/sheet1.xml" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"/>'
                "</Relationships>"
            )
            shared = (
                '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                "<si><t>Produto</t></si><si><t>Total</t></si></sst>"
            )
            sheet = (
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                "<sheetData><row r=\"1\"><c r=\"A1\" t=\"s\"><v>0</v></c>"
                "<c r=\"B1\" t=\"s\"><v>1</v></c></row>"
                "<row r=\"2\"><c r=\"A2\" t=\"inlineStr\"><is><t>Café</t></is></c>"
                "<c r=\"B2\"><v>42</v></c></row></sheetData></worksheet>"
            )
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("xl/workbook.xml", workbook)
                archive.writestr("xl/_rels/workbook.xml.rels", rels)
                archive.writestr("xl/sharedStrings.xml", shared)
                archive.writestr("xl/worksheets/sheet1.xml", sheet)
            output = documents.read_path(path, sheet="Vendas")
            self.assertIn("Produto", output)
            self.assertIn("Café", output)
            self.assertIn("42", output)

    def test_zip_lists_and_reads_member(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pacote.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("notes.txt", "texto dentro do zip")
            listing = documents.read_path(path)
            self.assertIn("notes.txt", listing)
            content = documents.read_path(path, member="notes.txt")
            self.assertIn("texto dentro do zip", content)

    def test_sqlite_lists_tables_and_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dados.db"
            connection = sqlite3.connect(path)
            connection.execute("CREATE TABLE pessoas (nome TEXT, idade INTEGER)")
            connection.execute("INSERT INTO pessoas VALUES ('Ana', 31)")
            connection.commit()
            connection.close()
            output = documents.read_path(path, sheet="pessoas")
            self.assertIn("pessoas", output)
            self.assertIn("Ana", output)
            self.assertIn("31", output)

    def test_binary_report_contains_hash_and_pe(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "amostra.bin"
            path.write_bytes(b"MZ" + b"\x00" * 100 + b"texto embutido")
            output = documents.read_path(path)
            self.assertIn("SHA-256", output)
            self.assertIn("texto embutido", output)

    def test_image_dimensions_with_pillow(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow ausente")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "foto.png"
            Image.new("RGB", (37, 19), "red").save(path)
            output = documents.read_path(path)
            self.assertIn("37×19", output)

    def test_open_file_uses_default_app(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nota.txt"
            path.write_text("oi", encoding="utf-8")
            with mock.patch.object(documents.os, "startfile", create=True) as startfile:
                result = documents.open_path(path)
            startfile.assert_called_once_with(str(path.resolve()))
            self.assertIn("aberto", result)

    def test_tools_registered_and_policy_levels(self):
        cfg = load()
        names = set(build_registry(cfg).names())
        for name in (
            "read_document", "open_file", "generate_image", "generate_video",
            "generation_status", "simulate_project", "cad_floorplan",
            "image_search",
            "video_search",
            "element_search",
            "element_save",
            "motion_search",
            "voice_search",
            "avatar_search",
            "avatar_save",
            "template_search",
            "template_save",
            "audio_search",
            "live_search",
            "live_search_status",
        ):
            self.assertIn(name, names)
        policy = cfg.policy["tools"]
        self.assertEqual(policy["read_document"]["level"], 0)
        self.assertEqual(policy["open_file"]["level"], 2)
        self.assertEqual(policy["generate_image"]["level"], 1)
        self.assertEqual(policy["generate_video"]["level"], 2)
        self.assertEqual(policy["simulate_project"]["level"], 0)


class GenerationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = copy.copy(load())
        self.cfg.generation = {
            "output_dir": self.tmp.name,
            "width": 256,
            "height": 256,
            "steps": 2,
            "timeout_seconds": 5,
            "backend": "procedural",
        }
        self.ctx = ToolContext(self.cfg, None)
        generation.reset_pipelines()

    def tearDown(self):
        generation.reset_pipelines()
        self.tmp.cleanup()

    def test_procedural_image_is_written(self):
        output = generation.generate_image(
            {"prompt": "cidade futurista ao anoitecer", "backend": "procedural", "seed": 7},
            self.ctx,
        )
        self.assertIn("arte vetorial procedural", output)
        files = list(Path(self.tmp.name).rglob("*.svg"))
        self.assertTrue(files)
        content = files[0].read_text(encoding="utf-8")
        self.assertIn("cidade futurista", content)
        self.assertIn("<svg", content)

    def test_grounded_image_cites_image_search(self):
        fake = [
            {
                "title": "Cidade",
                "url": "https://example.com/city.jpg",
                "page": "https://example.com",
                "snippet": "skyline",
            }
        ]
        with mock.patch("mapi.tools._lookup_images", return_value=fake):
            output = generation.generate_image(
                {
                    "prompt": "cidade futurista ao anoitecer",
                    "backend": "procedural",
                    "seed": 7,
                    "ground": True,
                },
                self.ctx,
            )
        self.assertIn("arte vetorial procedural", output)
        self.assertIn("Contexto visual", output)
        self.assertIn("https://example.com/city.jpg", output)
        self.assertIn("Sugestões de busca:", output)

    def test_procedural_video_contains_animation(self):
        output = generation.generate_video(
            {"prompt": "ondas em movimento", "backend": "procedural", "seed": 3},
            self.ctx,
        )
        self.assertIn("animação vetorial", output)
        files = list(Path(self.tmp.name).rglob("*.svg"))
        self.assertTrue(files)
        self.assertIn("<animate", files[0].read_text(encoding="utf-8"))

    def test_grounded_video_cites_video_search(self):
        fake = [
            {
                "title": "Ondas",
                "url": "https://www.youtube.com/watch?v=wave",
                "snippet": "YouTube · 2:00",
                "duration": "2:00",
            }
        ]
        web = [{"title": "Maré", "url": "https://example.com/mare", "snippet": "ondas"}]
        with mock.patch("mapi.tools._lookup_videos", return_value=fake), mock.patch(
            "mapi.tools._run_web_lookup", return_value=web
        ):
            output = generation.generate_video(
                {
                    "prompt": "ondas em movimento",
                    "backend": "procedural",
                    "seed": 3,
                    "ground": True,
                },
                self.ctx,
            )
        self.assertIn("animação vetorial", output)
        self.assertIn("youtube.com/watch", output)
        self.assertIn("Contexto", output)

    def test_status_has_no_external_backends(self):
        with mock.patch.object(generation, "_diffusers_available", return_value=False):
            text = generation.generation_status({}, self.ctx)
        self.assertIn("diffusers", text)
        self.assertIn("procedural", text)
        self.assertNotIn("ComfyUI", text)
        self.assertNotIn("Automatic1111", text)

    def test_external_backends_are_rejected(self):
        with self.assertRaises(ToolError):
            generation.generate_image({"prompt": "x", "backend": "comfyui"}, self.ctx)

    def test_frames_are_encoded_to_mp4_in_process(self):
        try:
            import av
            from PIL import Image
        except ImportError:
            self.skipTest("av/Pillow ausentes")
        frames = [Image.new("RGB", (64, 48), (index * 20, 40, 200)) for index in range(9)]
        path = generation._write_video(frames, Path(self.tmp.name) / "clipe.mp4", 8)
        self.assertEqual(path.suffix, ".mp4")
        with av.open(str(path)) as container:
            decoded = sum(1 for _ in container.decode(video=0))
        self.assertEqual(decoded, 9)

    def test_diffusers_video_runs_in_process(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow ausente")
        calls: dict = {}

        class Pipeline:
            @classmethod
            def from_pretrained(cls, model, **kwargs):
                calls["model"] = model
                return cls()

            def __call__(self, **kwargs):
                calls.update(kwargs)
                image = Image.new("RGB", (kwargs["width"], kwargs["height"]), "navy")
                return types.SimpleNamespace(frames=[[image] * kwargs["num_frames"]])

        fake_torch = types.SimpleNamespace(
            cuda=types.SimpleNamespace(is_available=lambda: False),
            float32="float32",
            bfloat16="bfloat16",
            Generator=lambda device: types.SimpleNamespace(manual_seed=lambda seed: seed),
        )
        fake_diffusers = types.SimpleNamespace(DiffusionPipeline=Pipeline)
        self.cfg.generation = {**self.cfg.generation, "backend": "auto", "diffusers_video_model": "teste/video"}
        with mock.patch.dict(sys.modules, {"torch": fake_torch, "diffusers": fake_diffusers}):
            output = generation.generate_video(
                {"prompt": "mar", "width": 300, "height": 260, "frames": 20, "fps": 8, "seed": 1},
                self.ctx,
            )
        self.assertIn("gerado com diffusers", output)
        self.assertEqual(calls["model"], "teste/video")
        self.assertEqual((calls["width"], calls["height"], calls["num_frames"]), (288, 256, 17))
        videos = list(Path(self.tmp.name).rglob("diffusers-*.*"))
        self.assertTrue(videos)

    def test_image_pipeline_is_kept_in_memory(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow ausente")
        loads = {"n": 0}

        class Pipeline:
            @classmethod
            def from_pretrained(cls, model, **kwargs):
                loads["n"] += 1
                return cls()

            @property
            def device(self):
                return "cpu"

            def to(self, device):
                return self

            def __call__(self, **kwargs):
                return types.SimpleNamespace(images=[Image.new("RGB", (32, 32), "red")])

        fake_torch = types.SimpleNamespace(
            cuda=types.SimpleNamespace(is_available=lambda: False),
            float16="float16",
            float32="float32",
            bfloat16="bfloat16",
            Generator=lambda device: types.SimpleNamespace(manual_seed=lambda seed: seed),
        )
        fake_diffusers = types.SimpleNamespace(
            AutoPipelineForText2Image=Pipeline,
            AutoPipelineForImage2Image=Pipeline,
        )
        generation.reset_pipelines()
        self.cfg.generation = {**self.cfg.generation, "diffusers_model": "teste/img"}
        with mock.patch.dict(sys.modules, {"torch": fake_torch, "diffusers": fake_diffusers}):
            generation._save_diffusers(self.cfg, "um", "", 32, 32, 1, 1)
            generation._save_diffusers(self.cfg, "dois", "", 32, 32, 1, 2)
        self.assertEqual(loads["n"], 1)
        generation.reset_pipelines()


class LegacyOfficeTests(unittest.TestCase):
    class _Ole:
        def __init__(self, streams: dict[str, bytes]):
            self.streams = streams

        def exists(self, name: str) -> bool:
            return name in self.streams

        def openstream(self, name: str):
            return io.BytesIO(self.streams[name])

    def test_doc_piece_table_unicode_and_compressed(self):
        unicode_text = "Relatório técnico\r".encode("utf-16-le")
        compressed = b"Campo \x13 PAGE \x145\x15 fim\r"
        word = bytearray(0x0600)
        struct.pack_into("<H", word, 0, 0xA5EC)
        struct.pack_into("<H", word, 0x0A, 0x0200)
        word[0x0400:0x0400 + len(unicode_text)] = unicode_text
        word[0x0500:0x0500 + len(compressed)] = compressed
        first = len(unicode_text) // 2
        cps = struct.pack("<3I", 0, first, first + len(compressed))
        pcds = struct.pack("<HIH", 0, 0x0400, 0) + struct.pack("<HIH", 0, 0x40000000 | (0x0500 * 2), 0)
        plc = cps + pcds
        clx = b"\x02" + struct.pack("<I", len(plc)) + plc
        table = b"\x00" * 16 + clx
        struct.pack_into("<II", word, 0x01A2, 16, len(clx))
        text = documents._doc_text(self._Ole({"WordDocument": bytes(word), "1Table": table}))
        self.assertIn("Relatório técnico", text)
        self.assertIn("Campo 5 fim", text)
        self.assertNotIn("PAGE", text)

    def test_ppt_text_atoms(self):
        def record(rec_type: int, body: bytes, container: bool = False) -> bytes:
            return struct.pack("<HHI", 0x000F if container else 0, rec_type, len(body)) + body

        atoms = record(0x0FA0, "Título do slide".encode("utf-16-le")) + record(0x0FA8, b"Ponto um\rPonto dois")
        stream = record(0x03E8, atoms, container=True)
        text = documents._ppt_text(self._Ole({"PowerPoint Document": stream}))
        self.assertIn("Título do slide", text)
        self.assertIn("Ponto um\nPonto dois", text)


class MediaAndVisionTests(unittest.TestCase):
    def test_image_gets_own_analysis(self):
        try:
            from PIL import Image, ImageDraw
        except ImportError:
            self.skipTest("Pillow ausente")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "recibo.png"
            image = Image.new("RGB", (400, 300), "white")
            draw = ImageDraw.Draw(image)
            for row in range(20, 280, 18):
                draw.line((20, row, 360, row), fill="black", width=2)
            image.save(path)
            output = documents.read_path(path)
        self.assertIn("400×300", output)
        self.assertIn("paisagem", output)
        self.assertIn("branco", output)
        self.assertIn("documento", output)
        self.assertNotIn("modelo de visão", output)

    def test_analyze_image_names_colors(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow ausente")
        import io

        buffer = io.BytesIO()
        image = Image.new("RGB", (100, 200), (200, 20, 20))
        image.paste((20, 60, 200), (0, 100, 100, 200))
        image.save(buffer, format="PNG")
        output = documents.analyze_image(buffer.getvalue())
        self.assertIn("retrato", output)
        self.assertIn("vermelho", output)
        self.assertIn("azul", output)
        self.assertIn("ilustração", output)

    def test_unreadable_image_bytes_are_reported(self):
        self.assertIn("ilegível", documents.analyze_image(b"isto nao e imagem"))

    def test_wav_metadata_without_external_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tom.wav"
            with wave.open(str(path), "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(8000)
                handle.writeframes(b"\x00\x00" * 8000)
            output = documents.read_path(path)
        self.assertIn("Duração: 1.0s", output)
        self.assertIn("1 canais", output)

    def test_video_metadata_with_pyav(self):
        try:
            import av  # noqa: F401
            from PIL import Image
        except ImportError:
            self.skipTest("av/Pillow ausentes")
        with tempfile.TemporaryDirectory() as tmp:
            frames = [Image.new("RGB", (64, 48), "green") for _ in range(16)]
            path = generation._write_video(frames, Path(tmp) / "clipe.mp4", 8)
            output = documents.read_path(path)
        self.assertIn("video:h264 64×48", output)
        self.assertRegex(output, r"Duração: (1\.9|2\.0)s")


class StlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = copy.copy(load())
        self.cfg.memory_path = Path(self.tmp.name) / "mapi.db"
        self.ctx = ToolContext(self.cfg, None)

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def _read_stl(path: Path) -> list:
        data = path.read_bytes()
        count = struct.unpack_from("<I", data, 80)[0]
        triangles = []
        for index in range(count):
            values = struct.unpack_from("<12f", data, 84 + 50 * index)
            triangles.append((values[3:6], values[6:9], values[9:12]))
        return triangles

    def _assert_closed(self, triangles: list) -> float:
        edges: dict = {}
        volume = 0.0
        for a, b, c in triangles:
            for edge in ((a, b), (b, c), (c, a)):
                edges[edge] = edges.get(edge, 0) + 1
            volume += (
                a[0] * (b[1] * c[2] - b[2] * c[1])
                - a[1] * (b[0] * c[2] - b[2] * c[0])
                + a[2] * (b[0] * c[1] - b[1] * c[0])
            ) / 6
        for (a, b), count in edges.items():
            self.assertEqual(count, 1, "aresta repetida na mesma direção")
            self.assertEqual(edges.get((b, a)), 1, "malha aberta")
        return volume

    def test_enclosure_stl_is_closed_with_correct_volume(self):
        output = engineering.openscad_model(
            {"name": "caixa", "template": "enclosure", "width_mm": 80, "depth_mm": 60, "height_mm": 40, "thickness_mm": 3},
            self.ctx,
        )
        self.assertIn("STL:", output)
        stl = self.cfg.data_dir / "projetos" / "caixa" / "modelo.stl"
        volume = self._assert_closed(self._read_stl(stl))
        self.assertAlmostEqual(volume, 80 * 60 * 40 - 74 * 54 * 37, delta=1.0)

    def test_bracket_and_cylinder_are_closed(self):
        engineering.openscad_model(
            {"name": "suporte", "template": "bracket", "width_mm": 50, "depth_mm": 30, "height_mm": 40, "thickness_mm": 4},
            self.ctx,
        )
        bracket = self._read_stl(self.cfg.data_dir / "projetos" / "suporte" / "modelo.stl")
        self.assertAlmostEqual(self._assert_closed(bracket), 50 * 4 * 40 + 50 * 30 * 4 - 50 * 2 * 4, delta=1.0)
        engineering.openscad_model({"name": "tubo", "template": "cylinder", "width_mm": 20, "height_mm": 10}, self.ctx)
        cylinder = self._read_stl(self.cfg.data_dir / "projetos" / "tubo" / "modelo.stl")
        self.assertAlmostEqual(self._assert_closed(cylinder), math.pi * 10 ** 2 * 10, delta=3.0)

    def test_house_stl_is_closed(self):
        engineering.cad_floorplan({"name": "casa-teste", "width_m": 10, "depth_m": 8, "ceiling_m": 2.8}, self.ctx)
        house = self._read_stl(self.cfg.data_dir / "projetos" / "casa-teste" / "casa.stl")
        self.assertGreater(self._assert_closed(house), 0)


class SimulationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = copy.copy(load())
        self.cfg.memory_path = Path(self.tmp.name) / "mapi.db"
        self.ctx = ToolContext(self.cfg, None)

    def tearDown(self):
        self.tmp.cleanup()

    def test_hardware_print_fits_and_never_claims_100(self):
        engineering.openscad_model(
            {"name": "gabinete", "template": "enclosure", "width_mm": 80, "depth_mm": 60, "height_mm": 40, "thickness_mm": 3},
            self.ctx,
        )
        output = simulation.simulate_project({"name": "gabinete", "kind": "hardware", "thickness_mm": 3}, self.ctx)
        self.assertIn("viável no estudo preliminar", output)
        self.assertIn("NÃO é qualidade 100%", output)
        payload = json.loads((self.cfg.data_dir / "projetos" / "gabinete" / "simulacao.json").read_text(encoding="utf-8"))
        self.assertFalse(payload["quality_100"])
        self.assertFalse(payload["certified"])
        self.assertEqual(payload["verdict"], "viavel_no_estudo")

    def test_piece_bigger_than_the_bed_is_not_viable(self):
        output = simulation.simulate_project(
            {"name": "gigante", "kind": "hardware", "width_mm": 400, "depth_mm": 400, "height_mm": 50, "thickness_mm": 3},
            self.ctx,
        )
        self.assertIn("inviável", output)
        self.assertIn("cabe_na_mesa_fdm", output)

    def test_overlapping_rooms_fail_architecture(self):
        engineering.cad_floorplan(
            {
                "name": "sobreposta",
                "width_m": 10,
                "depth_m": 10,
                "rooms": [
                    {"name": "Sala", "width": 8, "depth": 8, "x": 0, "y": 0},
                    {"name": "Quarto", "width": 8, "depth": 8, "x": 1, "y": 1},
                ],
            },
            self.ctx,
        )
        output = simulation.simulate_project({"name": "sobreposta", "kind": "arquitetura"}, self.ctx)
        self.assertIn("inviável", output)
        self.assertIn("Sala ∩ Quarto", output)

    def test_tiny_bathroom_fails_civil_area(self):
        engineering.cad_floorplan(
            {
                "name": "ap-minimo",
                "width_m": 6,
                "depth_m": 6,
                "rooms": [{"name": "Banheiro", "width": 1.0, "depth": 1.0, "x": 0, "y": 0}],
            },
            self.ctx,
        )
        output = simulation.simulate_project({"name": "ap-minimo", "kind": "civil"}, self.ctx)
        self.assertIn("inviável", output)
        self.assertIn("Banheiro", output)


if __name__ == "__main__":
    unittest.main()
