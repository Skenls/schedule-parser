import sqlite3
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bot import Importer
from scan import Group


class TestImport(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE photos(id INTEGER PRIMARY KEY, day TEXT, complete INTEGER DEFAULT 0);
            CREATE TABLE schedules(day TEXT, name TEXT, source INTEGER, body TEXT, PRIMARY KEY(day,name));
        """)
        self.today = date(2026, 12, 15)
        self.tomorrow = date(2026, 12, 16)
        self.later = date(2026, 12, 17)
        self.reader = AsyncMock()
        self.reader.header.side_effect = {
            1: self.today,
            2: self.tomorrow,
            3: self.tomorrow,
            4: self.later,
        }.get
        self.reader.groups.side_effect = lambda mid: {
            "ABCD"[mid - 1]: Group(name="ABCD"[mid - 1], lessons=[])
        }
        self.job = Importer(self.db, self.reader)
        self.messages = [SimpleNamespace(id=i) for i in [4, 3, 2, 1]]
        picture = patch("bot.picture", new=AsyncMock(side_effect=lambda m: m.id))
        picture.start()
        self.addCleanup(picture.stop)

    def saved(self):
        return self.db.execute(
            "SELECT source FROM schedules ORDER BY source"
        ).fetchall()

    async def test_future_post(self):
        await self.job.run([self.messages[0]], self.today, automatic=True)
        self.assertEqual(self.saved(), [(4,)])

    async def test_history_recovers_missing_sheet_after_single_update(self):
        pair = self.messages[1:3]
        await self.job.run(pair[:1], self.today, automatic=True)
        self.assertEqual(self.saved(), [(3,)])
        await self.job.run(pair, self.today, automatic=True)
        self.assertEqual(self.saved(), [(2,), (3,)])
        self.assertEqual(self.reader.groups.await_count, 2)

    async def test_catch_up_deferred_album_and_multiple_dates(self):
        self.db.execute("INSERT INTO photos VALUES(2, '2026-12-16', 0)")
        self.db.execute("INSERT INTO photos VALUES(5, '2026-12-10', 0)")
        messages = [*self.messages, SimpleNamespace(id=5)]
        for _ in range(2):
            await self.job.run(messages, self.today, automatic=True)
        self.assertEqual(self.saved(), [(1,), (2,), (3,), (4,)])
        self.assertEqual(self.reader.groups.await_count, 4)

    async def test_admin_filters(self):
        await self.job.run(self.messages, self.today)
        self.assertEqual(self.saved(), [(1,)])
        await self.job.run(self.messages, self.today, future=True)
        self.assertEqual(self.saved(), [(1,), (2,), (3,)])
