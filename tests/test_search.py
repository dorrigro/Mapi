from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi.memory import Memory
from mapi.retrieve import gather
from datetime import date

from mapi.library import search_library
from unittest.mock import patch

from mapi.search import (
    PEOPLE_IMAGE_REFUSAL,
    blocks_people_image_search,
    find_in_text,
    format_grounding,
    format_image_results,
    format_video_results,
    format_web_results,
    grounding_from_web,
    parse_search_types,
    past_chats_enabled,
    recent_chats,
    render_hits,
    rewrite_web_queries,
    search,
    search_tools,
    select_tools,
)
from mapi.tools import (
    Registry,
    Tool,
    ToolContext,
    conversation_search,
    file_search,
    image_search,
    recent_chats_list,
    video_search,
    tool_search,
    web_search,
)


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.memory = Memory(self.root / "mapi.db")
        self.journal = self.root / "diario"
        self.journal.mkdir()
        self.memory.add_turn("user", "Vamos falar do Coritiba no Brasileirão")
        self.memory.add_turn("assistant", "Anotei o Coritiba como time que você acompanha.")
        self.memory.add_fact("Rodrigo torce pelo Coritiba")
        (self.journal / "2026-10-28.md").write_text(
            "# Diário\n\nFalamos do Coritiba e do treino de NLU.\n", encoding="utf-8"
        )
        self.cfg = SimpleNamespace(
            search={"past_chats": True, "max_results": 5},
            journal_dir=self.journal,
        )
        self.ctx = ToolContext(self.cfg, self.memory)

    def tearDown(self):
        self.memory.close()
        self.tmp.cleanup()

    def test_finds_turns_facts_and_journal(self):
        hits = search("Coritiba", self.memory, self.journal, limit=8)
        kinds = {hit.kind for hit in hits}
        self.assertIn("conversation", kinds)
        self.assertIn("memory", kinds)
        self.assertIn("journal", kinds)
        text = render_hits("Coritiba", hits)
        self.assertIn("[1]", text)
        self.assertIn("fonte:", text)
        self.assertIn("Citação:", text)

    def test_empty_query_is_recent_chats(self):
        hits = recent_chats(self.memory, self.journal, 5)
        self.assertTrue(hits)
        self.assertTrue(any(hit.kind == "conversation" for hit in hits))

    def test_tool_respects_past_chats_toggle(self):
        self.cfg.search["past_chats"] = False
        self.assertFalse(past_chats_enabled(self.cfg))
        blocked = conversation_search({"query": "Coritiba"}, self.ctx)
        self.assertIn("desligada", blocked)
        self.assertIn("desligada", recent_chats_list({"n": 3}, self.ctx))

    def test_conversation_search_cites_local_excerpt(self):
        result = conversation_search({"query": "Coritiba", "max_results": 5}, self.ctx)
        self.assertIn("[1]", result)
        self.assertIn("Coritiba", result)
        self.assertIn("fonte:", result)
        self.assertIn("conversas anteriores", result.lower())

    def test_web_results_are_numbered_citations(self):
        text = format_web_results(
            "clima",
            [{"title": "INMET", "url": "https://example.com/clima", "snippet": "sol"}],
        )
        self.assertIn("[1] INMET", text)
        self.assertIn("https://example.com/clima", text)
        self.assertIn('"sol"', text)
        self.assertIn("Citação:", text)
        self.assertIn("Data de hoje:", text)
        rewritten = format_web_results(
            "melhor notebook",
            [{"title": "INMET", "url": "https://example.com/clima", "snippet": "sol"}],
            queries=["melhor notebook", "melhor notebook 2026"],
        )
        self.assertIn("Consultas:", rewritten)
        self.assertIn("Sugestões de busca:", rewritten)
        self.assertIn("2026", rewritten)

    def test_parse_search_types_like_nano_banana(self):
        self.assertEqual(parse_search_types(None), ["web_search"])
        self.assertEqual(parse_search_types(["web_search", "image_search"]), ["web_search", "image_search"])
        self.assertEqual(parse_search_types("image"), ["image_search"])
        self.assertEqual(parse_search_types("video"), ["video_search"])
        self.assertEqual(parse_search_types("", query="fotos de aurora"), ["image_search"])
        self.assertEqual(parse_search_types("", query="videos de aurora"), ["video_search"])

    def test_image_search_refuses_people(self):
        self.assertTrue(blocks_people_image_search("selfie da celebridade"))
        self.assertTrue(blocks_people_image_search("retrato de João Silva"))
        self.assertFalse(blocks_people_image_search("aurora boreal"))
        text = image_search({"query": "selfie da celebridade"}, self.ctx)
        self.assertIn("pessoas", text.lower())
        self.assertIn("Nano Banana", PEOPLE_IMAGE_REFUSAL)

    def test_image_search_cites_urls_as_visual_context(self):
        fake = [
            {
                "title": "Aurora",
                "url": "https://example.com/a.jpg",
                "page": "https://example.com/aurora",
                "snippet": "luz no céu",
            }
        ]
        formatted = format_image_results("aurora boreal", fake, queries=["aurora boreal"])
        self.assertIn("Sugestões de busca:", formatted)
        self.assertIn("(imagem)", formatted)
        self.assertIn("https://example.com/a.jpg", formatted)
        self.assertIn("Apoios", formatted)
        with patch("mapi.tools._lookup_images", return_value=fake):
            text = image_search({"query": "aurora boreal"}, self.ctx)
        self.assertIn("https://example.com/a.jpg", text)
        self.assertIn("Sugestões de busca:", text)

    def test_web_search_search_types_mixes_web_and_images(self):
        web = [{"title": "W", "url": "https://w.example/page", "snippet": "artigo"}]
        images = [
            {
                "title": "I",
                "url": "https://i.example/x.jpg",
                "page": "https://i.example",
                "snippet": "foto",
            }
        ]
        with patch("mapi.tools._run_web_lookup", return_value=web), patch(
            "mapi.tools._lookup_images", return_value=images
        ):
            text = web_search(
                {"query": "aurora", "search_types": ["web_search", "image_search"]},
                self.ctx,
            )
        self.assertIn("(internet)", text)
        self.assertIn("(imagem)", text)
        self.assertIn("https://i.example/x.jpg", text)
        self.assertIn("Sugestões de busca:", text)

    def test_video_search_cites_public_urls(self):
        fake = [
            {
                "title": "Aurora time-lapse",
                "url": "https://www.youtube.com/watch?v=abc",
                "snippet": "YouTube · 3:21",
                "duration": "3:21",
            }
        ]
        formatted = format_video_results("aurora boreal", fake, queries=["aurora boreal"])
        self.assertIn("Sugestões de busca:", formatted)
        self.assertIn("(vídeo)", formatted)
        self.assertIn("youtube.com/watch", formatted)
        self.assertIn("Apoios", formatted)
        with patch("mapi.tools._lookup_videos", return_value=fake):
            text = video_search({"query": "aurora boreal"}, self.ctx)
        self.assertIn("youtube.com/watch", text)
        self.assertIn("Find videos", text)

    def test_web_search_search_types_includes_videos(self):
        web = [{"title": "W", "url": "https://w.example/page", "snippet": "artigo"}]
        videos = [
            {
                "title": "Clip",
                "url": "https://www.youtube.com/watch?v=xyz",
                "snippet": "YouTube",
                "duration": "1:00",
            }
        ]
        with patch("mapi.tools._run_web_lookup", return_value=web), patch(
            "mapi.tools._lookup_videos", return_value=videos
        ):
            text = web_search(
                {"query": "aurora", "search_types": ["web_search", "video_search"]},
                self.ctx,
            )
        self.assertIn("(internet)", text)
        self.assertIn("(vídeo)", text)
        self.assertIn("youtube.com/watch", text)

    def test_rewrites_time_sensitive_web_queries(self):
        queries = rewrite_web_queries("qual o melhor notebook", today=date(2026, 10, 29))
        self.assertEqual(queries[0], "qual o melhor notebook")
        self.assertTrue(any("2026" in item for item in queries))
        local = rewrite_web_queries("restaurantes perto de mim", today=date(2026, 10, 29), place="Curitiba")
        self.assertTrue(any("Curitiba" in item for item in local))

    def test_find_in_text_cites_line(self):
        hits = find_in_text("alpha\nhello world\nomega", "hello", source="https://example.com")
        self.assertTrue(hits)
        self.assertEqual(hits[0].kind, "page")
        self.assertIn("hello", hits[0].excerpt)
        self.assertIn("example.com", hits[0].source)

    def test_file_search_library_cites_local_file(self):
        library = self.root / "biblioteca"
        library.mkdir()
        (library / "contrato.md").write_text("Cláusula de rescisão do contrato Infinite.\n", encoding="utf-8")
        (self.root / "geracoes").mkdir()
        (self.root / "geracoes" / "logo.png").write_bytes(b"not-a-real-png")
        (self.root / "geracoes" / "ondas.mp4").write_bytes(b"not-a-real-mp4")
        self.cfg.data_dir = self.root
        self.cfg.root = self.root
        self.cfg.generation = {"output_dir": str(self.root / "geracoes")}
        hits = search_library(self.cfg, "rescisão", limit=5, type_name="document")
        self.assertTrue(hits)
        self.assertEqual(hits[0].kind, "document")
        self.assertIn("contrato.md", hits[0].title)
        images = search_library(self.cfg, "logo", limit=5, type_name="image")
        self.assertTrue(any(hit.kind == "image" and "logo.png" in hit.title for hit in images))
        videos = search_library(self.cfg, "ondas", limit=5, type_name="video")
        self.assertTrue(any(hit.kind == "video" and "ondas.mp4" in hit.title for hit in videos))
        result = file_search({"query": "rescisão", "max_num_results": 3}, self.ctx)
        self.assertIn("contrato.md", result)
        self.assertIn("Apoios", result)

    def test_grounding_links_snippet_to_chunk(self):
        grounding = grounding_from_web(
            [{"title": "UEFA", "url": "https://example.com/euro", "snippet": "Spain won Euro 2024"}],
            queries=["UEFA Euro 2024 winner", "who won euro 2024"],
        )
        text = format_grounding("quem ganhou", grounding)
        self.assertIn("webSearchQueries:", text)
        self.assertIn("UEFA Euro 2024 winner", text)
        self.assertIn("[1]", text)
        self.assertIn("https://example.com/euro", text)
        self.assertIn("Apoios", text)
        self.assertIn("→ [1]", text)

    def test_tool_search_ranks_catalog_like_haiku_bm25(self):
        catalog = [
            {"name": "web_search", "description": "Pesquisa na internet", "args": "query"},
            {"name": "calc", "description": "Calcula expressões matemáticas", "args": "expression"},
            {"name": "fs_read", "description": "Lê um arquivo", "args": "path"},
        ]
        hits = search_tools(catalog, "matemática calcular", limit=3)
        self.assertTrue(hits)
        self.assertEqual(hits[0].kind, "tool")
        self.assertEqual(hits[0].title, "calc")
        regex_hits = search_tools(catalog, r"web_.*", limit=3, mode="regex")
        self.assertEqual(regex_hits[0].title, "web_search")

    def test_tool_search_tool_uses_registry(self):
        registry = Registry(
            [
                Tool("calc", "Calcula expressões matemáticas", {"type": "object", "properties": {"expression": {}}}, lambda a, c: "ok"),
                Tool("web_search", "Pesquisa na internet", {"type": "object", "properties": {"query": {}}}, lambda a, c: "ok"),
            ]
        )
        self.ctx.agent = SimpleNamespace(registry=registry)
        result = tool_search({"query": "matemática", "limit": 3}, self.ctx)
        self.assertIn("calc", result)
        self.assertIn('"name"', result)
        self.assertIn("parameters", result)

    def test_tool_search_select_and_require_token(self):
        catalog = [
            {"name": "fs_grep", "description": "Busca no código", "args": "query"},
            {"name": "fs_glob", "description": "Acha arquivos", "args": "pattern"},
            {"name": "web_search", "description": "Pesquisa na internet", "args": "query"},
        ]
        selected = select_tools(catalog, "select:Grep,Glob", limit=5)
        self.assertEqual([item["name"] for item in selected], ["fs_grep", "fs_glob"])
        required = select_tools(catalog, "+fs grep", limit=5)
        self.assertTrue(required)
        self.assertTrue(all("fs" in item["name"] for item in required))
        self.assertEqual(required[0]["name"], "fs_grep")

    def test_tool_search_dumps_schema_like_2_1_312(self):
        registry = Registry(
            [
                Tool(
                    "fs_grep",
                    "Grep local",
                    {"type": "object", "properties": {"query": {"type": "string"}}},
                    lambda a, c: "ok",
                ),
                Tool(
                    "fs_glob",
                    "Glob local",
                    {"type": "object", "properties": {"pattern": {"type": "string"}}},
                    lambda a, c: "ok",
                ),
            ]
        )
        self.ctx.agent = SimpleNamespace(registry=registry)
        result = tool_search({"query": "select:Grep,Glob", "max_results": 5}, self.ctx)
        self.assertIn('"name": "fs_grep"', result)
        self.assertIn('"name": "fs_glob"', result)
        self.assertIn("parameters", result)
        self.assertIsNotNone(registry.get("Grep"))
        self.assertEqual(registry.get("Grep").name, "fs_grep")

    def test_retrieve_includes_past_turns(self):
        hits = gather("Brasileirão", self.memory, self.root)
        self.assertTrue(any(source == "conversa" and "Coritiba" in text for source, text in hits))


class SearchNluTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from mapi.nlu import NLU

        cls.nlu = NLU({"name": "Infinite", "user": "Rodrigo"}, root=Path(__file__).resolve().parents[1], seed=1)

    def parse(self, text: str):
        return self.nlu.parse(text)

    def test_past_chat_prompts_are_conversation_search(self):
        self.assertEqual(self.parse("o que a gente discutiu sobre o Coritiba").intent, "conversation_search")
        self.assertEqual(self.parse("busque nas conversas NLU").intent, "conversation_search")
        self.assertEqual(self.parse("continue de onde paramos com o projeto").intent, "conversation_search")
        self.assertEqual(self.parse("conversas recentes").intent, "recent_chats")
        self.assertEqual(self.parse("quais ferramentas você tem para matemática").intent, "tool_search")
        self.assertEqual(self.parse("busque a ferramenta calc").intent, "tool_search")
        self.assertEqual(self.parse("busque na biblioteca contrato").intent, "file_search")
        self.assertEqual(self.parse("ache a imagem logo").intent, "file_search")
        self.assertEqual(self.parse("qual o melhor notebook").intent, "web_search")
        self.assertEqual(self.parse("quem ganhou o jogo").intent, "web_search")
        self.assertEqual(self.parse("procure nesta página citations").intent, "find_in_page")
        self.assertEqual(self.parse("leia esta url https://example.com").intent, "url_context")
        self.assertEqual(self.parse("cafeterias perto de mim").intent, "maps_search")
        self.assertEqual(self.parse("busque vídeos de aurora boreal").intent, "video_search")
        self.assertEqual(self.parse("encontre vídeos sobre saturno").intent, "video_search")
        self.assertEqual(self.parse("ache o video logo").intent, "file_search")
        self.assertEqual(self.parse("gere um vídeo de ondas").intent, "generate_video")
        grounded_video = self.parse("gere um vídeo com busca de aurora boreal")
        self.assertEqual(grounded_video.intent, "generate_video")
        self.assertTrue(grounded_video.args.get("ground"))
        self.assertEqual(self.parse("busque o elemento gato banana").intent, "element_search")
        self.assertEqual(self.parse("liste os elementos").intent, "element_search")
        self.assertEqual(self.parse("salve o elemento Gato Banana").intent, "element_save")
        self.assertEqual(self.parse("busque um movimento de órbita").intent, "motion_search")
        self.assertEqual(self.parse("liste as vozes").intent, "voice_search")
        portuguese = self.parse("busque a voz portuguesa")
        self.assertEqual(portuguese.intent, "voice_search")
        self.assertEqual(portuguese.args.get("language"), "Portuguese")
        self.assertEqual(self.parse("liste os apresentadores").intent, "avatar_search")
        self.assertEqual(self.parse("busque o avatar narrador").intent, "avatar_search")
        self.assertEqual(self.parse("busque o template explicador").intent, "template_search")
        self.assertEqual(self.parse("liste os templates").intent, "template_search")
        self.assertEqual(self.parse("busque o áudio sino").intent, "audio_search")
        live = self.parse("busca ao vivo o placar")
        self.assertEqual(live.intent, "live_search")
        self.assertIn("placar", str(live.args.get("query") or "").lower())
        self.assertEqual(self.parse("olhe na internet enquanto fala o clima em curitiba").intent, "live_search")
        self.assertEqual(self.parse("como está a busca ao vivo").intent, "live_search_status")
        self.assertEqual(self.parse("resultado da busca ao vivo").intent, "live_search_status")
        self.assertEqual(self.parse("busque imagens de aurora boreal").intent, "image_search")
        self.assertEqual(self.parse("pesquise fotos de saturno").intent, "image_search")
        self.assertEqual(self.parse("ache a imagem logo").intent, "file_search")
        grounded = self.parse("gere uma imagem com busca de aurora boreal")
        self.assertEqual(grounded.intent, "generate_image")
        self.assertTrue(grounded.args.get("ground"))
        self.assertEqual(self.parse("select:Grep,Glob").intent, "tool_search")
        loaded = self.parse("carregue o schema da ferramenta grep")
        self.assertEqual(loaded.intent, "tool_search")
        self.assertTrue(str(loaded.args.get("query") or "").lower().startswith("select:"))

    def test_memory_search_stays_facts_only(self):
        self.assertEqual(self.parse("você lembra do projeto?").intent, "memory_search")
        self.assertEqual(self.parse("busque na memória Coritiba").intent, "memory_search")


class ElementLibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.ref = root / "frente.png"
        self.ref.write_bytes(b"not-a-real-png")
        self.cfg = SimpleNamespace(data_dir=str(root), root=root)
        self.ctx = ToolContext(self.cfg, None)

    def tearDown(self):
        self.tmp.cleanup()

    def test_save_search_and_at_mention(self):
        from mapi.elements import element_save, element_search, expand_at_mentions, motion_search

        saved = element_save(
            {
                "name": "Gato Banana",
                "description": "gato amarelo com casca de banana",
                "type": "animal",
                "images": str(self.ref),
            },
            self.ctx,
        )
        self.assertIn("@gato-banana", saved)
        listed = element_search({"query": "banana"}, self.ctx)
        self.assertIn("Gato Banana", listed)
        self.assertIn("(elemento)", listed)
        expanded, bound, notes = expand_at_mentions("[@Gato Banana] na rua de Tóquio", self.cfg)
        self.assertIn("gato amarelo", expanded)
        self.assertEqual(bound, [str(self.ref)])
        self.assertFalse(notes)
        motions = motion_search({"query": "orbita"}, self.ctx)
        self.assertIn("órbita", motions)
        self.assertIn("(movimento)", motions)

    def test_generate_image_expands_element(self):
        from mapi import generation
        from mapi.elements import element_save

        element_save(
            {
                "name": "Gato Banana",
                "description": "gato amarelo com casca de banana",
                "type": "animal",
                "images": str(self.ref),
            },
            self.ctx,
        )
        self.cfg.generation = {
            "output_dir": self.tmp.name,
            "width": 256,
            "height": 256,
            "backend": "procedural",
        }
        output = generation.generate_image(
            {"prompt": "[@Gato Banana] na rua", "backend": "procedural", "seed": 1},
            self.ctx,
        )
        self.assertIn("gato amarelo", output)
        self.assertIn("Elementos (@)", output)
        self.assertIn("frente.png", output)


class StudioLibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.cfg = SimpleNamespace(data_dir=str(root), root=root, voice={})
        self.ctx = ToolContext(self.cfg, None)

    def tearDown(self):
        self.tmp.cleanup()

    def test_voices_presenters_templates_and_audio(self):
        from mapi.studio import (
            audio_search,
            avatar_save,
            avatar_search,
            template_save,
            template_search,
            voice_search,
        )

        voices = voice_search({}, self.ctx)
        self.assertIn("Infinite", voices)
        self.assertIn("(voz)", voices)
        self.assertIn("Sem clone", voices)
        avatars = avatar_search({"query": "narrador"}, self.ctx)
        self.assertIn("Narrador técnico", avatars)
        self.assertIn("(apresentador)", avatars)
        saved = avatar_save(
            {"name": "Guia de treino", "description": "explica passo a passo"},
            self.ctx,
        )
        self.assertIn("Guia de treino", saved)
        listed = avatar_search({"query": "guia"}, self.ctx)
        self.assertIn("Guia de treino", listed)
        templates = template_search({"query": "explicador"}, self.ctx)
        self.assertIn("explicador", templates)
        self.assertIn("{{tema}}", templates)
        template_save({"name": "briefing", "script": "Hoje falamos de {{assunto}}."}, self.ctx)
        found = template_search({"query": "briefing"}, self.ctx)
        self.assertIn("briefing", found)
        self.assertIn("{{assunto}}", found)
        lib = Path(self.tmp.name) / "biblioteca"
        lib.mkdir()
        (lib / "sino.wav").write_bytes(b"RIFF")
        audios = audio_search({"query": "sino"}, self.ctx)
        self.assertIn("sino.wav", audios)
        self.assertIn("(áudio)", audios)


class LiveSearchTests(unittest.TestCase):
    def setUp(self):
        self.ctx = ToolContext(SimpleNamespace(search={}, identity={}), None)

    def test_ack_then_result_without_guessing(self):
        from mapi.live import live_search, live_search_status, parse_delegation_id, spoken_line

        gate = threading.Event()

        def backend(_args, _ctx):
            gate.wait(2)
            return "[1] (internet) Placar\n    fonte: https://example.com"

        with patch("mapi.tools.web_search", side_effect=backend):
            ack = live_search({"query": "placar do coritiba"}, self.ctx)
            self.assertIn("status: running", ack)
            self.assertIn("SpawnThinking: sim", ack)
            self.assertIn("Não chuto", ack)
            self.assertTrue(spoken_line(ack))
            job_id = parse_delegation_id(ack)
            self.assertTrue(job_id.startswith("live_"))
            gate.set()
            done = live_search_status({"id": job_id, "wait": "true"}, self.ctx)
        self.assertIn("status: done", done)
        self.assertIn("Placar", done)
        self.assertIn("example.com", done)
        self.assertNotIn("status: running", done)

    def test_wait_returns_backend_in_same_turn(self):
        from mapi.live import live_search

        with patch("mapi.tools.web_search", return_value="[1] (internet) Clima\n    fonte: https://example.org"):
            result = live_search({"query": "clima em curitiba", "wait": "true"}, self.ctx)
        self.assertIn("status: done", result)
        self.assertIn("Clima", result)
        self.assertIn("Voltei da busca", result)


if __name__ == "__main__":
    unittest.main()
