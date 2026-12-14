"""One timetable for Telegram and Scriptable, in UTC+3."""

import asyncio
import logging
import sqlite3
from datetime import datetime, time, timedelta, timezone

from telethon.errors import RPCError

from scan import Group, describe

ZONE = timezone(timedelta(hours=3))
LEAD = timedelta(minutes=15)
log = logging.getLogger(__name__)


def now():
    return datetime.now(ZONE)


def install(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS muted(uid INTEGER PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS sent(
            uid INTEGER, at TEXT, PRIMARY KEY(uid,at));
        CREATE TABLE IF NOT EXISTS widgets(
            uid INTEGER PRIMARY KEY, digest TEXT NOT NULL UNIQUE);
    """)


def bells(day):
    start = datetime.combine(day, time(8), ZONE)
    result = {}
    for number in range(1, 9):
        end = start + timedelta(minutes=45)
        result[number] = start, end
        lunch = number == 5 and day.weekday() != 5
        start = end + timedelta(minutes=20 if lunch else 10)
    return result


def entries(group, day):
    slots = bells(day)
    result = []
    for lesson in sorted(group.lessons, key=lambda x: x.number):
        if lesson.number not in slots or not (lesson.upper or lesson.lower):
            continue
        physical = lesson.kind == "физкультура"
        labels = ("Основная", "СМГ") if physical else ("1-я", "2-я")
        lines = []
        if lesson.kind == "общий":
            lines.append(describe(lesson.upper))
        else:
            for label, row in zip(labels, (lesson.upper, lesson.lower), strict=True):
                lines.append(f"{label} — {describe(row, physical=physical)}")
        start, end = slots[lesson.number]
        result.append(
            {
                "number": lesson.number,
                "start": start,
                "end": end,
                "title": "Физкультура" if physical else "",
                "lines": lines,
            }
        )
    return result


def notices(group, day):
    items = entries(group, day)
    if not items:
        return

    def details(item):
        title = item["title"]
        info = "\n".join(([title] if title else []) + item["lines"])
        return f"№{item['number']} · {item['start']:%H:%M}–{item['end']:%H:%M}\n{info}"

    header = f"{group.name} • {day:%d.%m}\n"
    yield (
        items[0]["start"] - LEAD,
        (header + "Через 15 минут начнётся первый жопсель.\n" + details(items[0])),
    )
    for i, current in enumerate(items):
        if i + 1 == len(items):
            text = (
                f"Через 15 минут конец последнего жопселя. "
                f"В {current['end']:%H:%M} занятия закончатся."
            )
        else:
            text = (
                f"До конца жопселя №{current['number']} осталось 15 минут.\n"
                f"Швопсель {details(items[i + 1])}"
            )
        yield current["end"] - LEAD, header + text


async def notify(db, bot, at):
    minute = at.replace(second=0, microsecond=0)
    if all(minute + LEAD not in pair for pair in bells(at.date()).values()):
        return
    stamp = minute.isoformat()
    rows = db.execute(
        """
        SELECT s.body,group_concat(u.id) FROM users u
        JOIN schedules s ON s.name=u.name AND s.day=?
        WHERE NOT EXISTS (SELECT 1 FROM muted WHERE uid=u.id)
          AND NOT EXISTS (SELECT 1 FROM sent WHERE uid=u.id AND at=?)
        GROUP BY s.name
    """,
        (at.date().isoformat(), stamp),
    ).fetchall()
    for body, ids in rows:
        group = Group.model_validate_json(body)
        message = dict(notices(group, at.date())).get(minute)
        if not message:
            continue
        for uid in map(int, ids.split(",")):
            try:
                await bot.send_message(uid, message, parse_mode=None)
            except (RPCError, OSError, ValueError) as exc:
                log.warning("Notification failed: %s", type(exc).__name__)
                continue
            with db:
                db.execute("INSERT OR IGNORE INTO sent VALUES(?,?)", (uid, stamp))


async def reminders(db, bot):
    while True:
        try:
            await notify(db, bot, now())
        except (sqlite3.Error, ValueError) as exc:
            log.warning("Reminders: %s", type(exc).__name__)
        await asyncio.sleep(60 - now().second)
