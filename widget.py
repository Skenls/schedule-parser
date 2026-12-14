"""Read-only, group-scoped Scriptable API."""

import hashlib
import secrets
from pathlib import Path

from aiohttp import web

from scan import Group
from timetable import entries, now


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def issue_key(db, uid):
    key = secrets.token_urlsafe(32)
    with db:
        db.execute("INSERT OR REPLACE INTO widgets VALUES(?,?)", (uid, digest(key)))
    return key


def snapshot(db, key, at):
    user = db.execute(
        "SELECT name FROM users JOIN widgets ON uid=id WHERE digest=?", (digest(key),)
    ).fetchone()
    if not user:
        return None
    name = user[0]
    day = at.date()
    row = db.execute(
        "SELECT body FROM schedules WHERE name=? AND day=?", (name, day.isoformat())
    ).fetchone()
    items = entries(Group.model_validate_json(row[0]), day) if row else []
    current = next((i for i in items if i["start"] <= at < i["end"]), None)
    upcoming = next((i for i in items if i["start"] > at), None)
    return {
        "name": name,
        "date": day.strftime("%d.%m"),
        "available": bool(row),
        "current": current,
        "upcoming": upcoming,
    }


def app(db):
    async def status(request):
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            raise web.HTTPUnauthorized()
        body = snapshot(db, auth[7:], now())
        if body is None:
            raise web.HTTPUnauthorized()
        for item in (body["current"], body["upcoming"]):
            if item:
                for k in ("start", "end"):
                    item[k] = int(item[k].timestamp() * 1000)
        return web.json_response(body, headers={"Cache-Control": "private, no-store"})

    async def script(request):
        return web.Response(
            body=Path("Schedule.js").read_bytes(),
            content_type="application/javascript",
            headers={"Content-Disposition": 'attachment; filename="Schedule.js"'},
        )

    async def health(request):
        return web.Response(text="ok")

    site = web.Application()
    site.router.add_get("/api/widget", status)
    site.router.add_get("/Schedule.js", script)
    site.router.add_get("/health", health)
    site.router.add_get("/", script)
    return site


async def start(db, host):
    runner = web.AppRunner(app(db), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, host, 8000).start()
    return runner
