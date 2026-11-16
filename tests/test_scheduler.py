import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi.scheduler import ReminderStore, Scheduler, parse_when  # noqa: E402


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ReminderStore(Path(self.tmp.name) / "scheduler.db")
        self.now = datetime(2026, 10, 28, 10, 0).astimezone()

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_same_weekday_later_today_is_today(self):
        wednesday = self.now
        self.assertEqual(parse_when("quarta 18:00", wednesday).date(), wednesday.date())
        self.assertEqual(parse_when("quarta 08:00", wednesday).date(), (wednesday + timedelta(days=7)).date())

    def test_due_reminder_fires_once(self):
        item = self.store.add("Comprar pão", "+30m", now=self.now)
        fired = []
        scheduler = Scheduler(self.store, on_due=fired.append)
        self.assertEqual(scheduler.tick(self.now + timedelta(minutes=10)), [])
        scheduler.tick(self.now + timedelta(minutes=31))
        scheduler.tick(self.now + timedelta(minutes=40))
        self.assertEqual([event["id"] for event in fired], [item["id"]])
        self.assertEqual(self.store.count_active(), 0)

    def test_daily_reminder_reschedules(self):
        self.store.add("Tomar o remédio", "11:00", recurrence="daily", now=self.now)
        Scheduler(self.store).tick(self.now + timedelta(hours=2))
        (item,) = self.store.list()
        self.assertEqual(datetime.fromisoformat(item["due"]).astimezone().day, 29)

    def test_cancel(self):
        item = self.store.add("Reunião", "+1h", now=self.now)
        self.assertTrue(self.store.cancel(item["id"]))
        self.assertFalse(self.store.cancel(item["id"]))

    def test_cancel_tool_by_text(self):
        from types import SimpleNamespace

        from mapi.scheduler import reminder_cancel
        from mapi.tools import ToolError

        ctx = SimpleNamespace(scheduler=SimpleNamespace(store=self.store))
        later = datetime.now().astimezone()
        self.store.add("Ligar pro dentista", "+2h", now=later)
        self.store.add("Pagar a conta de luz", "+3h", now=later)
        self.store.add("Pagar o aluguel", "+4h", now=later)
        self.assertIn("Ligar pro dentista", reminder_cancel({"text": "dentista"}, ctx))
        with self.assertRaises(ToolError):
            reminder_cancel({"text": "pagar"}, ctx)
        self.assertIn("aluguel", reminder_cancel({"id": "aluguel"}, ctx))
        self.assertEqual(self.store.count_active(), 1)


if __name__ == "__main__":
    unittest.main()
