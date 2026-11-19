"""Núcleo da casa: máquina de estados, barramento, ações, cenas e automações."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi import homecore, learning  # noqa: E402
from mapi.audit import AuditLog  # noqa: E402
from mapi.config import load  # noqa: E402
from mapi.homecore import HomeCore, HomeEngine, HomeError, parse_rule  # noqa: E402
from mapi.memory import Memory  # noqa: E402
from mapi.permissions import Broker, Policy  # noqa: E402
from mapi.tools import build_registry  # noqa: E402


class Clock:
    """Relógio que anda um segundo a cada leitura, para os carimbos serem distintos."""

    def __init__(self):
        self.now = datetime(2026, 11, 16, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self):
        self.now += timedelta(seconds=1)
        return self.now


class CoreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / homecore.DB_NAME
        self.clock = mock.patch("mapi.homecore._now", Clock())
        self.clock.start()
        self.calls: list[str] = []
        self.core = HomeCore(self.path, http_get=self.calls.append)
        self.events: list = []
        self.core.bus.listen("state_changed", self.events.append)

    def tearDown(self):
        self.clock.stop()
        self.tmp.cleanup()


class StateMachineTests(CoreCase):
    def test_timestamps_follow_the_documented_rules(self):
        first = self.core.set_state("light.sala", "off", {"friendly_name": "luz da sala"})
        self.assertEqual(first.last_changed, first.last_updated)
        attr_only = self.core.set_state("light.sala", "off", {"brightness_pct": 40})
        self.assertEqual(attr_only.last_changed, first.last_changed)
        self.assertGreater(attr_only.last_updated, first.last_updated)
        updated, reported = attr_only.last_updated, attr_only.last_reported
        same = self.core.set_state("light.sala", "off")
        self.assertEqual(same.last_updated, updated)
        self.assertGreater(same.last_reported, reported)
        changed = self.core.set_state("light.sala", "on")
        self.assertGreater(changed.last_changed, first.last_changed)

    def test_state_changed_event_carries_old_and_new_and_skips_no_change(self):
        self.core.set_state("light.sala", "off")
        self.core.set_state("light.sala", "off")
        self.core.set_state("light.sala", "on")
        self.assertEqual(len(self.events), 2)
        self.assertIsNone(self.events[0].data["old_state"])
        self.assertEqual(self.events[1].data["old_state"]["state"], "off")
        self.assertEqual(self.events[1].data["new_state"]["state"], "on")

    def test_entity_id_must_be_domain_dot_object(self):
        for bad in ("sala", "Light.Sala", "light.", "light.sala da tv"):
            with self.assertRaises(HomeError):
                self.core.set_state(bad, "on")

    def test_pc_sensors_exist_and_are_read_only(self):
        self.assertEqual(self.core.get("sensor.pc_ram").state, homecore.UNKNOWN)
        self.assertEqual(self.core.find("a ram").entity_id, "sensor.pc_ram")
        with self.assertRaises(HomeError):
            self.core.call("sensor.turn_on", "sensor.pc_ram")


class EntityAndActionTests(CoreCase):
    def test_virtual_entity_from_spoken_name(self):
        state = self.core.add_entity("luz da sala")
        self.assertEqual((state.entity_id, state.state, state.name), ("light.sala", "off", "luz da sala"))
        self.assertEqual(self.core.find("a luz da sala").entity_id, "light.sala")
        self.assertEqual(self.core.find("light.sala").entity_id, "light.sala")
        with self.assertRaises(HomeError):
            self.core.add_entity("luz da sala")

    def test_action_changes_state_and_history_records_it(self):
        self.core.add_entity("luz da sala")
        self.assertEqual(self.core.call("light.turn_on", "light.sala", {"brightness_pct": 60}, "usuário"), "luz da sala: on")
        self.assertEqual(self.core.get("light.sala").attributes["brightness_pct"], 60)
        self.core.call("light.toggle", "light.sala")
        history = self.core.history("light.sala")
        self.assertEqual([row[1] for row in history], ["off", "on", "off"])
        self.assertEqual(history[1][2], "usuário")
        with self.assertRaises(HomeError):
            self.core.call("switch.turn_on", "light.sala")
        with self.assertRaises(HomeError):
            self.core.call("light.turn_on", "light.nao_existe")

    def test_http_device_is_driven_by_its_urls(self):
        self.core.add_entity(
            "tomada do escritório", kind="http",
            config={"on_url": "http://192.168.0.50/on", "off_url": "http://192.168.0.50/off"},
        )
        self.core.call("switch.turn_on", "switch.escritorio")
        self.core.call("switch.turn_off", "switch.escritorio")
        self.assertEqual(self.calls, ["http://192.168.0.50/on", "http://192.168.0.50/off"])
        with self.assertRaises(HomeError):
            self.core.add_entity("tomada da sala", kind="http", config={"on_url": "ftp://x"})

    def test_unreachable_device_becomes_unavailable_and_says_so(self):
        def down(url):
            raise OSError("sem rota")

        core = HomeCore(self.path, http_get=down)
        core.add_entity("tomada da sala", kind="http", config={"on_url": "http://10.0.0.9/on", "off_url": "http://10.0.0.9/off"})
        with self.assertRaises(HomeError) as caught:
            core.call("switch.turn_on", "switch.sala")
        self.assertIn("indisponível", str(caught.exception))
        self.assertEqual(core.get("switch.sala").state, homecore.UNAVAILABLE)

    def test_everything_survives_reopening(self):
        self.core.add_entity("luz da sala")
        self.core.add_entity("luz da cozinha")
        self.core.call("light.turn_on", "light.sala")
        self.core.save_scene("cinema")
        self.core.add_automation("quando a luz da sala ligar, ligue a luz da cozinha", "sala puxa cozinha")
        again = HomeCore(self.path)
        self.assertEqual(again.get("light.sala").state, "on")
        self.assertEqual([item[1] for item in again.scenes()], ["cinema"])
        self.assertEqual(again.get("automation.sala_puxa_cozinha").state, "on")
        again.call("light.turn_off", "light.sala")
        again.call("light.turn_on", "light.sala")
        self.assertEqual(again.get("light.cozinha").state, "on")


class SceneTests(CoreCase):
    def test_scene_stores_states_and_brings_them_back(self):
        self.core.add_entity("luz da sala")
        self.core.add_entity("ventilador da sala")
        self.core.call("light.turn_on", "light.sala", {"brightness_pct": 30})
        slug, states = self.core.save_scene("Cinema")
        self.assertEqual(slug, "cinema")
        self.assertEqual(states["light.sala"], {"state": "on", "brightness_pct": 30})
        self.core.call("light.turn_off", "light.sala")
        self.core.call("fan.turn_on", "fan.sala")
        self.assertIn("2 aparelho(s)", self.core.activate_scene("cinema"))
        self.assertEqual((self.core.get("light.sala").state, self.core.get("fan.sala").state), ("on", "off"))
        with self.assertRaises(HomeError):
            self.core.activate_scene("nao existe")

    def test_locks_never_enter_a_scene(self):
        self.core.add_entity("porta da frente", domain="lock")
        self.core.add_entity("luz da sala")
        _slug, states = self.core.save_scene("sair")
        self.assertEqual(list(states), ["light.sala"])


class AutomationTests(CoreCase):
    def setUp(self):
        super().setUp()
        for name in ("luz da sala", "luz da cozinha", "tomada do escritório"):
            self.core.add_entity(name)

    def test_rules_in_portuguese_become_trigger_condition_action(self):
        spec = parse_rule("Quando a luz da sala ligar, desligue a luz da cozinha e a tomada do escritório.", self.core)
        self.assertEqual(spec["trigger"], {"platform": "state", "entity_id": "light.sala", "to": "on"})
        self.assertEqual(
            spec["actions"],
            [{"action": "light.turn_off", "entity_id": "light.cozinha"},
             {"action": "switch.turn_off", "entity_id": "switch.escritorio"}],
        )
        spec = parse_rule("quando a ram passar de 90%, me avise que a memória e a cpu estão no limite", self.core)
        self.assertEqual(spec["trigger"], {"platform": "numeric_state", "entity_id": "sensor.pc_ram", "above": 90.0})
        self.assertEqual(spec["actions"][0]["data"]["message"], "a memoria e a cpu estao no limite")
        spec = parse_rule("todo dia às 22:30, ative a cena boa noite", self.core)
        self.assertEqual(spec["trigger"], {"platform": "time", "at": "22:30"})
        self.assertEqual(spec["actions"], [{"action": "scene.turn_on", "entity_id": "boa_noite"}])
        spec = parse_rule("quando a luz da sala apagar só se a luz da cozinha estiver ligada, alterne a tomada do escritório", self.core)
        self.assertEqual(spec["conditions"], [{"entity_id": "light.cozinha", "state": "on"}])
        for bad in ("quando a luz da varanda ligar, me avise", "quando a luz da sala ligar", "ligue a luz da sala, agora"):
            with self.assertRaises(HomeError):
                parse_rule(bad, self.core)

    def test_state_trigger_fires_on_the_change_not_while_true(self):
        self.core.add_automation("quando a luz da sala ligar, ligue a luz da cozinha", "puxa")
        self.core.call("light.turn_on", "light.sala")
        self.assertEqual(self.core.get("light.cozinha").state, "on")
        self.core.call("light.turn_off", "light.cozinha")
        self.core.set_state("light.sala", "on", {"brightness_pct": 10})   # só atributo: não dispara
        self.core.set_state("light.sala", "on")                            # já estava ligada: não dispara
        self.assertEqual(self.core.get("light.cozinha").state, "off")
        self.assertIsNotNone(self.core.get("automation.puxa").attributes["last_triggered"])

    def test_numeric_trigger_only_fires_when_crossing(self):
        heard = []
        self.core.on_notify = heard.append
        self.core.add_automation("quando a ram passar de 90, me avise memória alta", "ram")
        for value in ("50", "95", "97", "80", "91"):
            self.core.set_state("sensor.pc_ram", value)
        self.assertEqual(heard, ["memoria alta", "memoria alta"])

    def test_condition_blocks_and_disabled_automation_stays_quiet(self):
        self.core.add_automation(
            "quando a luz da sala ligar só se a luz da cozinha estiver ligada, ligue a tomada do escritório", "cond"
        )
        self.core.call("light.turn_on", "light.sala")
        self.assertEqual(self.core.get("switch.escritorio").state, "off")
        self.core.call("light.turn_on", "light.cozinha")
        self.core.call("light.turn_off", "light.sala")
        self.core.enable_automation("cond", False)
        self.core.call("light.turn_on", "light.sala")
        self.assertEqual(self.core.get("switch.escritorio").state, "off")
        self.core.enable_automation("cond", True)
        self.core.call("light.turn_off", "light.sala")
        self.core.call("light.turn_on", "light.sala")
        self.assertEqual(self.core.get("switch.escritorio").state, "on")

    def test_time_trigger_fires_once_in_its_minute(self):
        self.core.add_automation("todo dia às 22:00, desligue a luz da sala", "noite")
        self.core.call("light.turn_on", "light.sala")
        self.assertEqual(self.core.tick(datetime(2026, 11, 16, 21, 59)), [])
        self.assertEqual(self.core.tick(datetime(2026, 11, 16, 22, 0, 5)), ["noite"])
        self.core.call("light.turn_on", "light.sala")
        self.assertEqual(self.core.tick(datetime(2026, 11, 16, 22, 0, 40)), [])
        self.assertEqual(self.core.get("light.sala").state, "on")
        self.assertEqual(self.core.tick(datetime(2026, 11, 17, 22, 0)), ["noite"])

    def test_two_automations_that_feed_each_other_stop(self):
        self.core.add_automation("quando a luz da sala ligar, desligue a luz da sala", "a")
        self.core.add_automation("quando a luz da sala desligar, ligue a luz da sala", "b")
        self.core.call("light.turn_on", "light.sala")
        self.assertIn(self.core.get("light.sala").state, {"on", "off"})
        self.assertLess(len(self.core.history("light.sala", 100)), 12)

    def test_locks_and_alarms_cannot_be_automated(self):
        self.core.add_entity("porta da frente", domain="lock")
        with self.assertRaises(HomeError) as caught:
            self.core.add_automation("quando a luz da sala ligar, abra a porta da frente")
        self.assertIn("não entram em automação", str(caught.exception))

    def test_engine_step_reads_pc_sensors_and_checks_the_clock(self):
        with mock.patch("mapi.hud._cpu_and_battery", return_value=(37.0, "80% ⚡")), \
                mock.patch("mapi.hud._memory_used", return_value=61.4):
            HomeEngine(self.core).step()
        self.assertEqual(self.core.get("sensor.pc_cpu").state, "37")
        self.assertEqual(self.core.get("sensor.pc_ram").state, "61")
        self.assertEqual(self.core.get("sensor.pc_bateria").state, "80")


class AllowAll:
    def __init__(self):
        self.asked = []

    def ask(self, tool, args, level):
        self.asked.append((tool, level))
        return True


class NoEngine:
    def available(self):
        return False


class AgentHomeTests(unittest.TestCase):
    def setUp(self):
        from mapi.agent import Agent
        from mapi.llm import Brain

        self.cfg = load()
        self.cfg.identity = {**self.cfg.identity, "humor": 0}
        self.cfg.integrations = {**self.cfg.integrations, "home_assistant": {"url": "", "token": ""}}
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.memory = Memory(base / "mapi.db")
        audit = AuditLog(base / "audit.jsonl")
        registry = build_registry(self.cfg)
        self.approver = AllowAll()
        brain = Brain(self.cfg, tools=registry.names(), engine=NoEngine())
        self.agent = Agent(self.cfg, brain, registry, Broker(Policy(self.cfg.policy), audit, self.approver), self.memory, audit)
        self.core = HomeCore.for_dir(base)

    def tearDown(self):
        self.core.close()
        learner = learning.Learner.for_dir(Path(self.tmp.name))
        if learner is not None:
            learner.close()
        self.memory.close()
        self.tmp.cleanup()

    def test_house_runs_from_plain_requests_without_home_assistant(self):
        run = self.agent.run
        self.assertIn("light.sala", run("adicione o aparelho luz da sala"))
        self.assertIn("light.cozinha", run("crie o aparelho luz da cozinha"))
        self.assertIn("luz da sala: on", run("acenda a luz da sala"))
        listing = run("liste os dispositivos da casa")
        self.assertIn("Casa deste PC", listing)
        self.assertIn("light.sala · luz da sala · on", listing)
        self.assertIn("Cena «cinema» salva", run("salve a cena cinema"))
        created = run("crie a automação: quando a luz da sala apagar, ligue a luz da cozinha")
        self.assertIn("Automação criada", created)
        self.assertIn("Modo single", created)
        run("apague a luz da sala")
        self.assertEqual(self.core.get("light.cozinha").state, "on")
        self.assertIn("2 aparelho(s)", run("ative a cena cinema"))
        self.assertEqual(self.core.get("light.sala").state, "on")
        self.assertIn("último disparo", run("quais automações eu tenho"))
        self.assertIn("Mudanças", run("histórico da luz da sala"))
        self.assertIn("desligada", run("desative a automação quando a luz da sala apagar"))

    def test_levels_ask_before_what_acts_alone_or_touches_devices(self):
        self.agent.run("adicione o aparelho luz da sala")
        self.assertEqual(self.approver.asked, [])
        self.agent.run("quando a luz da sala ligar, me avise")
        self.agent.run("acenda a luz da sala")
        self.assertEqual(self.approver.asked, [("automation_create", 2), ("home_set", 2)])

    def test_unknown_device_explains_instead_of_pretending(self):
        answer = self.agent.run("acenda a luz da varanda")
        self.assertIn("não existe light.varanda", answer)
        self.assertIn("adicione o aparelho", answer)
        answer = self.agent.run("crie a automação: quando a luz da varanda ligar, me avise")
        self.assertIn("não conheço", answer)

    def test_other_phrases_keep_their_meaning(self):
        nlu = self.agent.brain.nlu
        self.assertEqual(nlu.parse("todo dia às 8 me lembre de tomar água").intent, "reminder_create")
        self.assertNotEqual(nlu.parse("quando foi a revolução francesa, afinal").intent, "automation_create")
        self.assertEqual(nlu.parse("acenda a luz da sala").intent, "home_set")
        self.assertEqual(nlu.parse("crie o elemento gato banana").intent, "element_save")
        self.assertEqual(nlu.parse("quando a ram passar de 90, me avise").intent, "automation_create")
        self.assertIn("Aprendi", self.agent.run("quando eu disser boa noite casa, faça quais automações eu tenho"))


if __name__ == "__main__":
    unittest.main()
