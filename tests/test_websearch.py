from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi import websearch
from mapi.tools import ToolContext, ToolError, web_search
from mapi.websearch import SearchFailure, cited_text, rank_passages, run_search


def _item(name: str, host: str = "a.example", snippet: str = "trecho") -> dict[str, str]:
    return {"title": name, "url": f"https://{host}/{name}", "snippet": snippet}


class RunSearchTests(unittest.TestCase):
    def test_merges_queries_and_counts_requests(self):
        calls: list[str] = []

        def lookup(query):
            calls.append(query)
            return [_item("um"), _item(f"de-{len(calls)}")]

        found = run_search("q", ["q", "q 2026"], lookup, max_results=3)
        self.assertEqual(calls, ["q", "q 2026"])
        self.assertEqual(found.requests, 2)
        self.assertEqual([item.title for item in found.results], ["um", "de-1", "de-2"])
        self.assertEqual(found.error_code, "")

    def test_max_uses_caps_and_reports_skipped(self):
        found = run_search(
            "q", ["a", "b", "c"], lambda query: [_item(query)], max_results=5, max_uses=2
        )
        self.assertEqual(found.requests, 2)
        self.assertEqual(found.skipped, ["c"])
        self.assertEqual(found.error_code, "max_uses_exceeded")
        self.assertIn("max_uses=2", websearch.format_response(found))

    def test_failed_search_counts_against_budget(self):
        def lookup(query):
            if query == "a":
                raise SearchFailure("too_many_requests")
            return [_item(query)]

        found = run_search("q", ["a", "b", "c"], lookup, max_uses=2)
        self.assertEqual(found.requests, 2)
        self.assertEqual([item.title for item in found.results], ["b"])

    def test_all_failures_return_error_code_without_raising(self):
        def lookup(query):
            raise SearchFailure("too_many_requests")

        found = run_search("q", ["q"], lookup)
        self.assertEqual(found.error_code, "too_many_requests")
        self.assertEqual(found.results, [])

    def test_empty_result_is_not_an_error(self):
        found = run_search("q", ["q"], lambda query: [])
        self.assertEqual(found.error_code, "")
        self.assertIn("Nenhum resultado", websearch.format_response(found))

    def test_input_errors(self):
        self.assertEqual(run_search("  ", [], lambda q: []).error_code, "invalid_tool_input")
        long = "x" * (websearch.MAX_QUERY_CHARS + 1)
        self.assertEqual(run_search(long, [long], lambda q: []).error_code, "query_too_long")
        both = run_search("q", ["q"], lambda q: [], allowed=["a.example"], blocked=["b.example"])
        self.assertEqual(both.error_code, "invalid_tool_input")

    def test_domain_filter_runs_before_the_cut(self):
        items = [_item("x1", "bad.example"), _item("x2", "bad.example"), _item("ok", "docs.good.example")]
        found = run_search("q", ["q"], lambda q: items, max_results=1, allowed=["good.example"])
        self.assertEqual([item.title for item in found.results], ["ok"])
        blocked = run_search("q", ["q"], lambda q: items, blocked=["https://www.bad.example"])
        self.assertEqual([item.title for item in blocked.results], ["ok"])

    def test_domain_rule_with_path(self):
        items = [
            {"title": "blog", "url": "https://a.example/blog/post", "snippet": ""},
            {"title": "loja", "url": "https://a.example/shop", "snippet": ""},
        ]
        found = run_search("q", ["q"], lambda q: items, allowed=["a.example/blog"])
        self.assertEqual([item.title for item in found.results], ["blog"])

    def test_dynamic_filtering_keeps_only_relevant_passages(self):
        page = (
            "Assine a newsletter e receba promoções exclusivas toda semana no seu e-mail. "
            "O telescópio James Webb registrou a atmosfera de um exoplaneta rochoso em 2026. "
            "Veja também as dez melhores receitas de bolo de cenoura para o fim de semana."
        )
        found = run_search(
            "telescópio James Webb exoplaneta",
            ["telescópio James Webb exoplaneta"],
            lambda q: [_item("nasa")],
            fetch=lambda urls: {urls[0]: page},
        )
        self.assertEqual(found.pages_read, 1)
        passages = found.results[0].passages
        self.assertEqual(len(passages), 1)
        self.assertIn("James Webb", passages[0])
        text = websearch.format_response(found, today=date(2026, 11, 15))
        self.assertIn("Filtragem: li 1 página", text)
        self.assertNotIn("newsletter", text)
        self.assertNotIn("bolo de cenoura", text)

    def test_falls_back_to_snippet_when_page_is_unreadable(self):
        found = run_search(
            "q", ["q"], lambda q: [_item("a", snippet="trecho do provedor")], fetch=lambda urls: {}
        )
        self.assertEqual(found.pages_read, 0)
        self.assertEqual(found.results[0].citations(), ["trecho do provedor"])

    def test_cited_text_is_at_most_150_chars(self):
        self.assertEqual(len(cited_text("palavra " * 80)), websearch.CITED_TEXT_CHARS)
        self.assertEqual(cited_text("curto"), "curto")

    def test_rank_ignores_accents_and_irrelevant_pages(self):
        ranked = rank_passages(
            "previsao economica",
            ["A previsão econômica para o ano que vem melhorou segundo o relatório.", "Nada a ver com o assunto pedido aqui nesta frase."],
        )
        self.assertEqual(len(ranked[0]), 1)
        self.assertEqual(ranked[1], [])

    def test_user_location(self):
        location = websearch.user_location({"user_location": {"city": "Curitiba", "country": "br"}})
        self.assertEqual(location, {"city": "Curitiba", "country": "BR"})
        with self.assertRaises(SearchFailure):
            websearch.user_location({"user_location": {"country": "Brasil"}})


class WebSearchToolTests(unittest.TestCase):
    def _ctx(self, **search):
        return ToolContext(SimpleNamespace(search={"max_results": 5, **search}), None)

    def test_tool_cites_sources_and_page_age(self):
        web = [{"title": "INMET", "url": "https://inmet.example/clima", "snippet": "sol", "page_age": "2026-11-14"}]
        with patch("mapi.tools._run_web_lookup", return_value=web) as lookup:
            text = web_search({"query": "clima em curitiba"}, self._ctx())
        self.assertEqual(lookup.call_count, 1)
        self.assertIn("[1] INMET", text)
        self.assertIn("página de: 2026-11-14", text)
        self.assertIn('"sol" → [1]', text)
        self.assertIn("(1 busca de 5)", text)

    def test_tool_filters_pages_when_enabled(self):
        web = [{"title": "W", "url": "https://w.example/p", "snippet": "resumo"}]
        page = "Propaganda de cursos online com desconto imperdível hoje. O clima em Curitiba amanhã será de chuva forte à tarde."
        with patch("mapi.tools._run_web_lookup", return_value=web), patch(
            "mapi.tools._page_text", return_value=page
        ):
            text = web_search({"query": "clima em curitiba"}, self._ctx(dynamic_filtering=True))
        self.assertIn("chuva forte", text)
        self.assertNotIn("Propaganda", text)

    def test_tool_without_filtering_never_fetches_pages(self):
        web = [{"title": "W", "url": "https://w.example/p", "snippet": "resumo"}]
        with patch("mapi.tools._run_web_lookup", return_value=web), patch(
            "mapi.tools._page_text"
        ) as page:
            web_search({"query": "clima"}, self._ctx())
        page.assert_not_called()

    def test_tool_reports_error_code(self):
        import httpx

        with patch("mapi.tools._run_web_lookup", side_effect=httpx.ConnectError("sem rede")):
            with self.assertRaises(ToolError) as caught:
                web_search({"query": "clima"}, self._ctx())
        self.assertIn("[unavailable]", str(caught.exception))

    def test_tool_rejects_both_domain_lists_in_config(self):
        ctx = self._ctx(allowed_domains=["a.example"], blocked_domains=["b.example"])
        with patch("mapi.tools._run_web_lookup", return_value=[]):
            with self.assertRaises(ToolError) as caught:
                web_search({"query": "clima"}, ctx)
        self.assertIn("invalid_tool_input", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
