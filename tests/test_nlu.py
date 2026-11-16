import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi.config import load  # noqa: E402
from mapi.intents import (  # noqa: E402
    catalog,
    expand_shorthand,
    fill,
    fold,
    number,
    prepare,
    spoken_numbers,
    to_expression,
)
from mapi.nlu import NLU  # noqa: E402
from mapi.tools import build_registry  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nlu = NLU({"name": "Infinite", "user": "Rodrigo"}, root=ROOT, seed=1)

    def test_every_example_parses_to_its_intent(self):
        rng = random.Random(7)
        failures = []
        for intent in self.nlu.intents:
            for template in intent.examples:
                text = fill(template, rng)
                understanding = self.nlu.parse(text)
                if understanding.intent != intent.name:
                    failures.append(f"{intent.name} <- {text!r} => {understanding.intent}")
        self.assertEqual(failures, [])

    def test_catalog_covers_only_registered_tools(self):
        names = set(build_registry(load()).names())
        unknown = [intent.name for intent in catalog() if not intent.is_chat and intent.name not in names]
        self.assertEqual(unknown, [])

    def test_every_registered_tool_has_a_policy(self):
        cfg = load()
        names = set(build_registry(cfg).names())
        self.assertEqual(sorted(names - set(cfg.policy.get("tools", {}))), [])

    def test_fold_keeps_length(self):
        for text in ["Ação rápida: São Paulo", "VOCÊ É ótimo", "ñandú"]:
            self.assertEqual(len(fold(text)), len(text))

    def test_prepare_strips_courtesy(self):
        original, folded = prepare("Infinite, você pode abrir o Chrome por favor?")
        self.assertEqual(folded, "abrir o chrome")
        self.assertEqual(original, "abrir o Chrome")

    def test_brazilian_numbers(self):
        self.assertEqual(number("4.320"), 4320)
        self.assertEqual(number("2,5"), 2.5)
        self.assertEqual(number("1.250,75"), 1250.75)


class FreePhraseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nlu = NLU({"name": "Infinite", "user": "Rodrigo"}, root=ROOT, seed=1)

    def parse(self, text):
        return self.nlu.parse(text)

    def test_percentage(self):
        understanding = self.parse("quanto é 17% de 4.320?")
        self.assertEqual(understanding.intent, "calc")
        self.assertEqual(understanding.args["expression"], "(17/100)*4320")

    def test_conversion(self):
        understanding = self.parse("Infinite, converta 10 km para milhas por favor")
        self.assertEqual(understanding.intent, "convert_units")
        self.assertEqual(understanding.args["value"], 10)
        self.assertEqual(understanding.args["from_unit"], "kilometer")
        self.assertEqual(understanding.args["to_unit"], "mile")

    def test_open_project_in_editor(self):
        understanding = self.parse("você pode abrir o projeto Mapi no Cursor?")
        self.assertEqual(understanding.intent, "editor_open")
        self.assertEqual(Path(understanding.args["path"]), ROOT)

    def test_wiki_person(self):
        understanding = self.parse("me fala quem foi Santos Dumont")
        self.assertEqual(understanding.intent, "wiki")
        self.assertEqual(understanding.args["query"], "Santos Dumont")

    def test_light(self):
        understanding = self.parse("acende a luz do quarto")
        self.assertEqual(understanding.intent, "home_set")
        self.assertEqual(understanding.args.get("entity_id"), "light.quarto")

    def test_missing_slot_asks(self):
        understanding = self.parse("manda um whatsapp")
        self.assertEqual(understanding.intent, "whatsapp_send")
        self.assertTrue(understanding.missing)
        self.assertTrue(understanding.question.endswith("?"))

    def test_fill_answers_the_question(self):
        pending = self.parse("calcule")
        self.assertEqual(pending.intent, "calc")
        self.assertEqual(pending.missing, ["expression"])
        filled = self.nlu.fill(pending, "12 vezes 8")
        self.assertTrue(filled.ready)
        self.assertEqual(filled.args["expression"].replace(" ", ""), "12*8")

    def test_derivative(self):
        understanding = self.parse("deriva x^3 + 2x")
        self.assertEqual(understanding.intent, "math")
        self.assertEqual(understanding.args["action"], "diff")
        self.assertEqual(understanding.args["expression"], "x**3 + 2*x")

    def test_path_with_spaces(self):
        understanding = self.parse("leia o arquivo C:\\Users\\rodri\\Meus Documentos\\contrato final.pdf")
        self.assertEqual(understanding.intent, "read_document")
        self.assertTrue(understanding.args["path"].endswith("contrato final.pdf"))

    def test_question_goes_to_search_not_constant(self):
        self.assertEqual(self.parse("qual é a capital da Austrália").intent, "web_search")

    def test_identity_is_chat(self):
        understanding = self.parse("você é uma IA?")
        self.assertEqual(understanding.intent, "chat.identidade")
        self.assertIn("Infinite", understanding.reply)
        self.assertIn("não minto", understanding.reply.lower())
        self.assertIn("código novo", understanding.reply.lower())
        self.assertIn("só para você", understanding.reply.lower())
        self.assertIn("não sou produto", understanding.reply.lower())

    def test_directives_are_chat(self):
        understanding = self.parse("quais são suas diretrizes")
        self.assertEqual(understanding.intent, "chat.diretrizes")
        self.assertIn("não minto", understanding.reply.lower())
        self.assertIn("consentimento", understanding.reply.lower())
        self.assertIn("não sou produto", understanding.reply.lower())

    def test_strict_intent_without_arguments_asks_instead_of_guessing(self):
        understanding = self.parse("calcula pra mim")
        self.assertEqual(understanding.intent, "calc")
        self.assertEqual(understanding.missing, ["expression"])

    def test_lone_search_verb_asks_for_query(self):
        understanding = self.parse("pesquise")
        self.assertEqual(understanding.intent, "web_search")
        self.assertEqual(understanding.missing, ["query"])

    def test_gibberish_is_not_understood(self):
        understanding = self.parse("blablabla xyz")
        self.assertTrue(understanding.intent is None or understanding.confidence < 0.55)

    def test_render_reports_denial_and_error(self):
        self.assertIn("Não executei", self.nlu.render("shell", {}, "denied", "fora da allowlist"))
        self.assertIn("Não consegui", self.nlu.render("calc", {}, "error", "divisão por zero"))

    def test_restricted_tools(self):
        nlu = NLU(root=ROOT, tools=["calc"])
        self.assertEqual({intent.name for intent in nlu.intents if not intent.is_chat}, {"calc"})

    def test_spoken_numbers_in_math(self):
        self.assertEqual(self.parse("quanto dá dezessete vezes vinte e três").args["expression"], "17 * 23")
        self.assertEqual(self.parse("um mais um").args["expression"], "1 + 1")
        self.assertEqual(to_expression("dez por cento de duzentos"), "(10/100)*200")
        self.assertEqual(spoken_numbers("mil novecentos e oitenta e quatro"), "1984")
        self.assertEqual(spoken_numbers("um milhao e duzentos mil"), "1200000")
        self.assertEqual(spoken_numbers("dois e tres em dezembro"), "2 e 3 em dezembro")

    def test_spoken_math_pattern_does_not_steal_other_requests(self):
        self.assertNotEqual(self.parse("uma vez mais, obrigado").intent, "calc")

    def test_chat_shorthand(self):
        self.assertEqual(expand_shorthand("vc sabe oq eh isso"), "você sabe o que é isso")
        self.assertEqual(expand_shorthand("abre C:\\q\\vc.txt e github.com/q"), "abre C:\\q\\vc.txt e github.com/q")
        understanding = self.parse("vc sabe o q é fotossintese")
        self.assertEqual((understanding.intent, understanding.args.get("query")), ("wiki", "fotossintese"))
        self.assertEqual(self.parse("qnto eh 15 x 32").args.get("expression"), "15*32")

    def test_remind_me_schedules_remember_that_saves_do_you_remember_searches(self):
        reminder = self.parse("me lembra de ligar pro dentista amanhã às 10")
        self.assertEqual(reminder.intent, "reminder_create")
        self.assertEqual(reminder.args, {"text": "Ligar pro dentista", "when": "amanha 10:00"})
        self.assertEqual(self.parse("me lembra de pagar a conta").missing, ["when"])
        self.assertEqual(self.parse("pode me lembrar que a reunião é sexta").intent, "memory_save")
        self.assertEqual(self.parse("você lembra do projeto?").intent, "memory_search")
        self.assertEqual(self.parse("lembra do projeto?").intent, "memory_search")
        self.assertEqual(self.parse("o que a gente discutiu sobre o projeto").intent, "conversation_search")
        self.assertEqual(self.parse("conversas recentes").intent, "recent_chats")
        self.assertEqual(self.parse("quais ferramentas você tem para matemática").intent, "tool_search")
        self.assertEqual(self.parse("procure no código conversation_search").intent, "fs_grep")
        self.assertEqual(self.parse("glob **/*.py").intent, "fs_glob")

    def test_reminder_times(self):
        from datetime import datetime

        from mapi.intents import find_when
        from mapi.scheduler import parse_when

        now = datetime(2026, 10, 28, 10, 0)
        cases = {
            "daqui a meia hora": ("+30m", "none"),
            "as 3": ("15:00", "none"),
            "hoje a noite": ("hoje 20:00", "none"),
            "toda segunda as 9h30": ("segunda 09:30", "weekly"),
            "a cada 2 horas": ("+120m", "every:120"),
            "todo dia as 7": ("07:00", "daily"),
            "depois de amanha": ("2026-10-30 09:00", "none"),
            "ao meio-dia": ("12:00", "none"),
        }
        for text, expected in cases.items():
            when, recurrence, _spans = find_when(text, now)
            self.assertEqual((when, recurrence), expected, text)
            parse_when(when, now.astimezone())
        self.assertEqual(find_when("me acorda as 6", now, wake=True)[0], "06:00")

    def test_numbered_alarm_is_a_reminder_not_the_house_alarm(self):
        self.assertEqual(self.parse("desativa o alarme 5").intent, "reminder_cancel")
        self.assertEqual(self.parse("desativa o alarme").intent, "home_secure")

    def test_reminder_text_drops_the_request_words(self):
        self.assertEqual(self.parse("não esquece de me avisar pra pegar o carro amanhã").args["text"], "Pegar o carro")
        self.assertEqual(self.parse("põe pra me lembrar às 5 de buscar a Ana").args["text"], "Buscar a Ana")
        self.assertEqual(self.parse("toca um alarme daqui a 10 minutos").args, {"text": "Alarme", "when": "+10m"})
        self.assertEqual(self.parse("apaga o lembrete do dentista").args, {"text": "dentista"})
        self.assertEqual(self.parse("cancela o lembrete 3").args, {"id": 3})

    def test_weather_without_a_place_asks_for_it(self):
        understanding = self.parse("vai chover amanhã?")
        self.assertEqual((understanding.intent, understanding.missing), ("geo", ["place"]))
        self.assertEqual(self.nlu.fill(understanding, "Curitiba").args, {"place": "Curitiba"})
        self.assertEqual(self.parse("qual a temperatura em Curitiba").args, {"place": "Curitiba"})

    def test_ip_of_a_domain(self):
        understanding = self.parse("pega o ip do google.com")
        self.assertEqual((understanding.intent, understanding.args.get("domain")), ("dns_lookup", "google.com"))

    def test_pc_requests(self):
        self.assertEqual(self.parse("quanto de ram eu tenho").intent, "system_status")
        self.assertEqual(self.parse("meu pc tá lento?").intent, "system_status")
        self.assertEqual(self.parse("o que tá aberto no computador").intent, "window_list")
        self.assertEqual(self.parse("como está o pc?").intent, "system_status")
        self.assertEqual(self.parse("o que tem na minha tela?").args, {"describe": True})
        self.assertEqual(self.parse("trava o computador").intent, "lock_screen")
        self.assertEqual(self.parse("copia git status para a área de transferência").args, {"text": "git status"})

    def test_check_new_email(self):
        understanding = self.parse("vê se tem email novo")
        self.assertEqual((understanding.intent, understanding.args), ("read_email", {"unread_only": True}))

    def test_joke(self):
        understanding = self.parse("me conta uma piada")
        self.assertEqual(understanding.intent, "chat.piada")
        self.assertTrue(understanding.reply)


if __name__ == "__main__":
    unittest.main()
