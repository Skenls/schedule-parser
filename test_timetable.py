import sqlite3
import unittest
from datetime import date, datetime
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

import timetable
import widget
from scan import Group, Lesson, Row

MONDAY = date(2026, 12, 14)
SATURDAY = date(2026, 12, 12)


def instant(hour, minute):
    return datetime(2026, 12, 14, hour, minute, tzinfo=timetable.ZONE)


class TimetableTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE users(id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE schedules(day TEXT, name TEXT, body TEXT);
            INSERT INTO users VALUES(1,'X'),(2,'X');
        """)
        timetable.install(self.db)
        self.db.execute("INSERT INTO muted VALUES(2)")
        row = Row(subject="Физика", room="101", teacher="ТестАБ")
        self.group = Group(
            name="X",
            fragment="private",
            lessons=[
                Lesson(number=2, kind="общий", upper=row, lower=None),
                Lesson(number=5, kind="подгруппы", upper=None, lower=row),
                Lesson(number=8, kind="общий", upper=row, lower=None),
            ],
        )
        self.db.execute(
            "INSERT INTO schedules VALUES(?,?,?)",
            (MONDAY.isoformat(), "X", self.group.model_dump_json()),
        )

    def test_bells(self):
        for day, after in [
            (MONDAY, "12:45 13:40 14:35"),
            (SATURDAY, "12:35 13:30 14:25"),
        ]:
            times = timetable.bells(day)
            self.assertEqual(
                [start.strftime("%H:%M") for start, end in times.values()],
                ("08:00 08:55 09:50 10:45 11:40 " + after).split(),
            )
            self.assertTrue(
                all(
                    (end - start).total_seconds() == 2700
                    for start, end in times.values()
                )
            )
        self.assertEqual(
            list(timetable.notices(self.group, SATURDAY))[-1][0].strftime("%H:%M"),
            "14:55",
        )

    def test_first_gap_and_last(self):
        notices = dict(timetable.notices(self.group, MONDAY))
        self.assertEqual(
            list(notices),
            [instant(8, 40), instant(9, 25), instant(12, 10), instant(15, 5)],
        )
        self.assertIn("первый жопсель", notices[instant(8, 40)])
        self.assertIn("Швопсель №5", notices[instant(9, 25)])
        self.assertIn("1-я — нет занятия", notices[instant(9, 25)])
        self.assertIn("Физика · каб. 101 · Тест А. Б.", notices[instant(9, 25)])
        self.assertIn("последнего жопселя", notices[instant(15, 5)])
        for text in notices.values():
            self.assertNotRegex(text.lower(), "урок|перемен")

    async def test_no_duplicates_and_muted(self):
        bot = AsyncMock()
        for when in [instant(8, 39), instant(8, 40), instant(8, 40), instant(8, 41)]:
            await timetable.notify(self.db, bot, when)
        bot.send_message.assert_awaited_once()
        self.assertEqual(bot.send_message.await_args.args[0], 1)

    async def test_widget(self):
        key = widget.issue_key(self.db, 1)
        at = instant(8, 55)
        self.assertEqual(widget.snapshot(self.db, key, at)["current"]["number"], 2)
        self.assertIsNone(widget.snapshot(self.db, key, instant(9, 40))["current"])
        self.assertIsNone(widget.snapshot(self.db, key, instant(15, 20))["upcoming"])
        new_key = widget.issue_key(self.db, 1)
        self.assertIsNone(widget.snapshot(self.db, key, at))
        async with TestClient(TestServer(widget.app(self.db))) as client:
            self.assertEqual((await client.get("/api/widget")).status, 401)
            self.assertEqual((await client.get("/health")).status, 200)
            self.assertEqual((await client.get("/Schedule.js")).status, 200)
            with patch("widget.now", return_value=at):
                response = await client.get(
                    "/api/widget", headers={"Authorization": "Bearer " + new_key}
                )
            self.assertEqual(response.status, 200)
            data = await response.json()
            self.assertNotIn("private", str(data))
            self.assertEqual(
                data["current"]["end"], int(instant(9, 40).timestamp() * 1000)
            )
            self.assertEqual(data["upcoming"]["number"], 5)
