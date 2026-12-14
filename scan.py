import asyncio
import base64
import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Literal

import cv2 as cv
import numpy as np
from pydantic import BaseModel

from catalog import Catalog
from glyphs import room_digits
from local import grid, named_groups, predict, read_date, template_scores
from paddle import Paddle


class Row(BaseModel):
    subject: str
    room: str | None
    teacher: str | None


class Lesson(BaseModel):
    number: int
    kind: Literal["общий", "подгруппы", "физкультура"]
    upper: Row | None
    lower: Row | None


class Group(BaseModel):
    name: str
    lessons: list[Lesson]
    fragment: str | None = None


def decode(raw):
    a = cv.imdecode(np.frombuffer(raw, np.uint8), cv.IMREAD_GRAYSCALE)
    if a is None:
        raise ValueError("invalid image")
    h, w = a.shape
    scale = min(1600 / h, 1600 / w)
    return cv.resize(a, None, fx=scale, fy=scale, interpolation=cv.INTER_CUBIC)


def read_room(z, model, ocr):
    text, confidence = ocr
    if z[4:16, 471:531].std() < 19:
        return None
    # The printed ч/з is often read as a high-confidence 973.
    template, match = predict(z, 3, model)
    rooms = model["catalog"].rooms
    if template == "ч/з" and match >= 0.8 and template in rooms:
        return template
    if text in rooms and confidence >= 0.94:
        return text
    digits, score = room_digits(z, model)
    if digits not in rooms:
        return "?"
    # Accept Cyrillic lookalikes only if the independent glyphs agree.
    numeric = text.lower().translate(str.maketrans("зоб", "306"))
    if numeric == digits and score >= 0.90:
        return digits
    if digits == text and score > 0.70:
        return digits
    if template == digits and match >= 0.86 and score >= 0.83:
        return digits
    return "?"


def read_teacher(z, model, subject):
    if z[3:-3, 555:837].std() < 19:
        return None
    # Compare the photograph with labelled names. Multiple examples of
    # one teacher must not compete with each other for second place.
    scores = template_scores(z, 4, model)
    candidates = {}
    for name, score in zip(model["y4"], scores, strict=True):
        courses = model["catalog"].teachers.get(name)
        if not courses:
            continue
        related = subject in courses
        minimum = 0.71 if related else (0.82 if subject == "?" else 0.91)
        if score >= minimum:
            candidates[name] = max(
                candidates.get(name, 0), float(score) + (0.08 if related else 0)
            )
    ranked = sorted(candidates, key=candidates.get, reverse=True)
    if not ranked or (
        len(ranked) > 1 and candidates[ranked[0]] - candidates[ranked[1]] < 0.035
    ):
        return None
    return str(ranked[0])


def read_row(z, model, subject_ocr, room_ocr):
    subject, s = predict(z, 2, model)
    # A slanted row can include the bottom of the previous subject.
    if (
        subject == "✓"
        and s >= 0.48
        and min(z[5:15, 210:430].std(), z[11:17, 210:430].std()) < 24
    ):
        return None
    text, confidence = subject_ocr
    # Prefer the spelling from the printed examples where the readers agree.
    similar = SequenceMatcher(None, subject.lower(), text.lower()).ratio()
    if (
        subject not in model["catalog"].subjects
        or s < 0.62
        or (confidence >= 0.84 and similar < 0.54 and s < 0.92)
    ):
        subject = model["catalog"].subject(text) if confidence >= 0.75 else "?"
    return Row(
        subject=subject,
        room=read_room(z, model, room_ocr),
        teacher=read_teacher(z, model, subject),
    )


def lessons(p, model, ocr):
    cells = grid(p, model)
    subjects = ocr.recognize([z[:, 166:452] for _, z in cells], 320)
    rooms = ocr.recognize([z[:, 468:534] for _, z in cells], 96)
    entries = [
        (n, read_row(z, model, subject, room))
        for (n, z), subject, room in zip(cells, subjects, rooms, strict=True)
    ]
    result = []
    i = 0
    while i < len(entries):
        n, top = entries[i]
        i += 1
        if n is None:
            continue
        split = i < len(entries) and entries[i][0] is None
        bottom = entries[i][1] if split else None
        i += int(split)
        if top is None and bottom is None:
            continue
        subjects = {r.subject for r in (top, bottom) if r}
        if subjects & {"СМГ", "Физкультура"}:
            kind = "физкультура"
            if (top and top.subject == "СМГ") or (
                bottom and bottom.subject == "Физкультура"
            ):
                top, bottom = bottom, top
        else:
            kind = "подгруппы" if split else "общий"
        result.append(Lesson(number=n, kind=kind, upper=top, lower=bottom))
    return result


class Reader:
    def __init__(self, catalog=None):
        self.ocr = Paddle()
        with np.load(Path(__file__).with_name("samples.npz")) as samples:
            self.model = dict(samples)
            self.model["catalog"] = catalog or Catalog.standalone()
            self.model["letters"] = ~np.char.isdigit(self.model["chars"])
            self.model["numbers"] = self.model["y1"].astype(int)

    async def header(self, a):
        return await asyncio.to_thread(read_date, a, self.model["digits"])

    async def groups(self, a):
        return await asyncio.to_thread(self.parse, a)

    def parse(self, a):
        result = {}
        for name, p in named_groups(a, self.model, self.ocr):
            fragment = base64.b64encode(cv.imencode(".jpg", p)[1]).decode()
            result[name] = Group(
                name=name, lessons=lessons(p, self.model, self.ocr), fragment=fragment
            )
        if not result:
            raise ValueError("no groups recognized")
        return result


SUBJECT_NAMES = {
    "ИнструментПО": "Инструмент ПО",
    "ЗащитаНаселен": "Защита населения",
    "ИнЯзык": "Иностранный язык",
    "Математика(пк)": "Математика (пк)",
}


def describe(row, *, physical=False):
    if row is None:
        return "нет занятия"
    subject = SUBJECT_NAMES.get(row.subject, row.subject)
    room = row.room
    if room and room != "ч/з":
        room = f"каб. {room}"
    teacher = re.sub(r"([а-яё])([А-ЯЁ])([А-ЯЁ])$", r"\1 \2. \3.", row.teacher or "")
    parts = [room, teacher] if physical else [subject, room, teacher]
    return " · ".join(filter(None, parts)) or "занятие"


def render(group, day):
    lines = [f"{group.name} • {day:%d.%m.%Y}"]
    for lesson in group.lessons:
        n = lesson.number
        if lesson.kind == "общий":
            lines.append(f"{n}. {describe(lesson.upper)}")
        elif lesson.kind == "физкультура":
            lines.append(
                f"{n}. Физкультура\n"
                f"    Основная — {describe(lesson.upper, physical=True)}\n"
                f"    СМГ — {describe(lesson.lower, physical=True)}"
            )
        else:
            lines.append(
                f"{n}. 1-я — {describe(lesson.upper)}\n    2-я — {describe(lesson.lower)}"
            )
    if not group.lessons:
        lines.append("Не удалось прочитать уроки. Откройте фрагмент листа.")
    elif group.fragment:
        lines.append("Распознано с фото. Проверьте по оригиналу.")
    return "\n\n".join(lines)
