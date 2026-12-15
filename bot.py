import asyncio
import base64
import io
import logging
import os
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from cv2 import error as ImageError
from telethon import Button, TelegramClient, events, utils
from telethon.errors import MessageNotModifiedError, RPCError
from telethon.sessions import MemorySession

import timetable
import widget
from catalog import Catalog, install_catalog
from local import ORDER
from scan import Group, Reader, decode, render
from timetable import now

IMPORT_ERRORS = (RPCError, ImageError, OSError, ValueError, sqlite3.Error)
DATA = Path("data")
log = logging.getLogger(__name__)


def database(path):
    db = sqlite3.connect(path)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS photos(
        id INTEGER PRIMARY KEY, day TEXT, complete INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS schedules(
        day TEXT, name TEXT, source INTEGER, body TEXT, PRIMARY KEY(day,name));
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT);
    """)
    install_catalog(db)
    timetable.install(db)
    return db


def selected(days, today, future):
    if future:
        return min((d for d in days if d > today), default=None)
    return max((d for d in days if d <= today), default=None)


def is_image(m):
    return bool(
        m.photo
        or (
            m.document
            and m.document.mime_type in ("image/jpeg", "image/png", "image/webp")
        )
    )


async def picture(m):
    raw = await m.download_media(file=bytes)
    if not raw:
        raise ValueError("empty photo")
    return await asyncio.to_thread(decode, raw)


class Importer:
    def __init__(self, db, reader):
        self.db = db
        self.reader = reader
        self.lock = asyncio.Lock()

    async def identify(self, m):
        cached = self.db.execute(
            "SELECT day,complete FROM photos WHERE id=?", (m.id,)
        ).fetchone()
        if cached:
            day, done = cached
            return date.fromisoformat(day) if day else None, done, None
        a = await picture(m)
        day = await self.reader.header(a)
        with self.db:
            self.db.execute(
                "INSERT INTO photos(id,day) VALUES(?,?)",
                (m.id, day.isoformat() if day else None),
            )
        return day, False, a

    def save(self, mid, day, groups):
        with self.db:
            self.db.executemany(
                """INSERT INTO schedules VALUES(?,?,?,?)
                ON CONFLICT(day,name) DO UPDATE SET body=excluded.body,source=excluded.source
                WHERE excluded.source>=schedules.source""",
                [
                    (day.isoformat(), name, mid, g.model_dump_json())
                    for name, g in groups.items()
                ],
            )
            self.db.execute("UPDATE photos SET complete=1 WHERE id=?", (mid,))

    async def run(self, messages, today, future=False, *, automatic=False):
        async with self.lock:
            by_day = {}
            errors = unknown = 0
            for m in messages:
                try:
                    day, done, a = await self.identify(m)
                    if day:
                        by_day.setdefault(day, []).append((m, done, a))
                    else:
                        unknown += 1
                except IMPORT_ERRORS as exc:
                    log.warning("Header %s: %s", m.id, type(exc).__name__)
                    errors += 1
            targets = by_day if automatic else [selected(by_day, today, future)]
            summaries = []
            for target in targets:
                if target is None:
                    continue
                count = 0
                for m, done, a in by_day[target]:
                    if done:
                        continue
                    # Skip old, previously cached archive sheets on catch-up.
                    if automatic and target < today and a is None:
                        continue
                    try:
                        log.info("Importing photo %s for %s", m.id, target)
                        groups = await self.reader.groups(
                            a if a is not None else await picture(m)
                        )
                        self.save(m.id, target, groups)
                        log.info(
                            "Saved photo %s for %s (%d groups)",
                            m.id,
                            target,
                            len(groups),
                        )
                        count += len(groups)
                    except IMPORT_ERRORS as exc:
                        log.warning("Table %s: %s", m.id, type(exc).__name__)
                        errors += 1
                if count or not automatic:
                    summaries.append(
                        f"{target:%d.%m.%Y} • листов {len(by_day[target])}, распознано заново групп {count}"
                    )
            summary = "\n".join(summaries) or (
                "Нет новых расписаний" if automatic else "Нет подходящей даты"
            )
            return f"{summary}. Без даты {unknown}, ошибок {errors}."


def group_names(db):
    return set(ORDER).union(
        r[0] for r in db.execute("SELECT DISTINCT name FROM schedules")
    )


def choices(db):
    names = sorted(
        group_names(db),
        key=lambda name: (int(name[:-1] if name[-1].isalpha() else name), name),
    )
    buttons = [Button.inline(name, ("g" + name).encode()) for name in names]
    return "Выберите группу", [buttons[i : i + 4] for i in range(0, len(buttons), 4)]


def schedule(db, uid, day):
    row = db.execute("SELECT name FROM users WHERE id=?", (uid,)).fetchone()
    if not row:
        return choices(db)
    name = row[0]
    result = db.execute(
        "SELECT body FROM schedules WHERE day=? AND name=?", (day.isoformat(), name)
    ).fetchone()
    group = Group.model_validate_json(result[0]) if result else None
    text = (
        render(group, day)
        if group
        else f"{name} • {day:%d.%m.%Y}\nРасписания пока нет."
    )
    buttons = [
        [Button.inline("Сегодня", b"today"), Button.inline("Завтра", b"tomorrow")]
    ]
    if group and group.fragment:
        buttons.append(
            [Button.inline("Фрагмент листа", f"photo {day} {name}".encode())]
        )
    neighbor = []
    for op, fn, label in [("<", "max", "← Раньше"), (">", "min", "Позже →")]:
        d = db.execute(
            f"SELECT {fn}(day) FROM schedules WHERE name=? AND day{op}?",
            (name, day.isoformat()),
        ).fetchone()[0]
        if d:
            neighbor.append(Button.inline(label, ("d" + d).encode()))
    if neighbor:
        buttons.append(neighbor)
    muted = db.execute("SELECT 1 FROM muted WHERE uid=?", (uid,)).fetchone()
    buttons.append(
        [
            Button.inline(
                "🔕 Включить уведомления" if muted else "🔔 Выключить уведомления",
                b"unmute" if muted else b"mute",
            )
        ]
    )
    buttons.append([Button.inline("Сменить группу", b"choose")])
    return text, buttons


async def daily(job, hour=20):
    while True:
        t = now()
        deadline = t.replace(hour=hour, minute=0, second=0, microsecond=0)
        if deadline <= t:
            deadline += timedelta(days=1)
        await asyncio.sleep((deadline - t).total_seconds())
        await job()


async def send_fragment(e, db, data):
    _, iso, name = data.split()
    result = db.execute(
        "SELECT body FROM schedules WHERE day=? AND name=?", (iso, name)
    ).fetchone()
    if result:
        fragment = Group.model_validate_json(result[0]).fragment
        if fragment:
            image = io.BytesIO(base64.b64decode(fragment))
            image.name = "group.jpg"
            await e.respond(
                f"{name} • {date.fromisoformat(iso):%d.%m.%Y}",
                file=image,
                parse_mode=None,
            )


async def main():
    admin = int(os.environ["ADMIN_ID"])
    channel = os.environ["CHANNEL"]
    token = os.environ["BOT_TOKEN"]
    api = int(os.environ["API_ID"]), os.environ["API_HASH"]
    DATA.mkdir(exist_ok=True, mode=0o700)
    user = TelegramClient(os.getenv("USER_SESSION", "data/user"), *api)
    bot = TelegramClient(MemorySession(), *api)
    await user.start()
    if (await user.get_me()).bot:
        raise RuntimeError("USER_SESSION должна принадлежать пользователю")
    if channel.lstrip("-").isdigit():
        await user.get_dialogs()
        channel = int(channel)
    peer = await user.get_entity(channel)
    db = database(DATA / f"{utils.get_peer_id(peer)}.sqlite3")
    importer = Importer(db, Reader(Catalog(db)))

    async def history(future=False, *, automatic=False):
        photos = [m async for m in user.iter_messages(peer, limit=20) if is_image(m)]
        log.info("Recent channel photos: %s", [m.id for m in photos])
        return await importer.run(photos, now().date(), future, automatic=automatic)

    async def catch_up():
        try:
            log.info(await history(automatic=True))
        except IMPORT_ERRORS as exc:
            log.warning("Channel history: %s", type(exc).__name__)

    @user.on(events.NewMessage(chats=peer))
    async def posted(event):
        if is_image(event.message):
            log.info(await importer.run([event.message], now().date(), automatic=True))
            # The channel can contain a second sheet without a matching update.
            await catch_up()

    @bot.on(events.NewMessage(incoming=True))
    async def command(e):
        if not e.is_private:
            return
        cmd = e.raw_text.partition(" ")[0].partition("@")[0]
        if cmd in ("/parse", "/parsenext"):
            if e.sender_id != admin:
                return await e.reply("Только для администратора.")
            await e.reply("Проверяю последние 20 сообщений канала…")
            try:
                status = await history(cmd == "/parsenext")
            except IMPORT_ERRORS as exc:
                status = f"Ошибка чтения канала ({type(exc).__name__})."
            return await e.reply(status)
        if cmd == "/widget":
            if not db.execute(
                "SELECT 1 FROM users WHERE id=?", (e.sender_id,)
            ).fetchone():
                return await e.reply("Сначала выберите группу через /start.")
            key = widget.issue_key(db, e.sender_id)
            return await e.reply(
                "Скачайте https://hamamton.185.240.121.158.sslip.io/Schedule.js "
                "и откройте в Scriptable. Добавьте средний виджет и вставьте в Parameter "
                "личный ключ. Никому его не передавайте. Повторный /widget заменяет ключ.\n\n"
                f"`{key}`",
                parse_mode="md",
                link_preview=False,
            )
        if cmd == "/start":
            text, buttons = choices(db)
        elif cmd in ("/today", "/tomorrow"):
            text, buttons = schedule(
                db, e.sender_id, now().date() + timedelta(days=int(cmd == "/tomorrow"))
            )
        else:
            return
        await e.reply(text, buttons=buttons, parse_mode=None)

    @bot.on(events.CallbackQuery())
    async def click(e):
        if not e.is_private:
            return
        await e.answer()
        data = e.data.decode()
        day = now().date()
        if data.startswith("photo "):
            await send_fragment(e, db, data)
            return
        if data == "choose":
            text, buttons = choices(db)
        else:
            if data in ("mute", "unmute"):
                with db:
                    db.execute(
                        "INSERT OR IGNORE INTO muted VALUES(?)"
                        if data == "mute"
                        else "DELETE FROM muted WHERE uid=?",
                        (e.sender_id,),
                    )
            elif data.startswith("g") and data[1:] in group_names(db):
                with db:
                    db.execute(
                        "INSERT OR REPLACE INTO users VALUES(?,?)",
                        (e.sender_id, data[1:]),
                    )
            elif data == "tomorrow":
                day += timedelta(days=1)
            elif data.startswith("d"):
                day = date.fromisoformat(data[1:])
            text, buttons = schedule(db, e.sender_id, day)
        try:
            await e.edit(text, buttons=buttons, parse_mode=None)
        except MessageNotModifiedError:
            pass

    await bot.start(bot_token=token)
    runner = await widget.start(db, os.getenv("WIDGET_HOST", "127.0.0.1"))
    try:
        await asyncio.gather(
            daily(catch_up),
            daily(catch_up, 6),
            catch_up(),
            timetable.reminders(db, bot),
            user.run_until_disconnected(),
            bot.run_until_disconnected(),
        )
    finally:
        await runner.cleanup()
        await bot.disconnect()
        await user.disconnect()
        db.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
