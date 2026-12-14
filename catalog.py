"""Seed the offline dictionaries and take a snapshot before starting OCR workers."""

import sqlite3
from difflib import SequenceMatcher, get_close_matches
from pathlib import Path

ROOT = Path(__file__).with_name("catalog")


def install_catalog(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS rooms(code TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS subjects(code TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS teachers(name TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS teacher_subjects(
            teacher TEXT REFERENCES teachers(name),
            subject TEXT REFERENCES subjects(code),
            PRIMARY KEY(teacher,subject)
        );
    """)
    with db:
        for table in ("rooms", "subjects"):
            codes = (ROOT / f"{table}.txt").read_text(encoding="utf-8").splitlines()
            db.executemany(
                f"INSERT OR IGNORE INTO {table} VALUES(?)", [(code,) for code in codes]
            )
        for line in (ROOT / "teachers.tsv").read_text(encoding="utf-8").splitlines():
            name, subjects = line.split("\t")
            db.execute("INSERT OR IGNORE INTO teachers VALUES(?)", (name,))
            db.executemany(
                "INSERT OR IGNORE INTO teacher_subjects VALUES(?,?)",
                [(name, s) for s in subjects.split()],
            )


class Catalog:
    def __init__(self, db):
        self.rooms = {code for (code,) in db.execute("SELECT code FROM rooms")}
        self.subjects = {code for (code,) in db.execute("SELECT code FROM subjects")}
        self.teachers = {}
        for name, subject in db.execute(
            "SELECT name,subject FROM teachers LEFT JOIN teacher_subjects ON name=teacher"
        ):
            key = name.replace(" ", "").replace(".", "")
            self.teachers.setdefault(key, set()).add(subject)
        self.spellings = {s.casefold().replace("ё", "е"): s for s in self.subjects}

    @classmethod
    def standalone(cls):
        db = sqlite3.connect(":memory:")
        try:
            install_catalog(db)
            return cls(db)
        finally:
            db.close()

    def subject(self, text):
        key = text.casefold().replace("ё", "е").replace(" ", "")
        if key in self.spellings:
            return self.spellings[key]
        options = get_close_matches(key, self.spellings, n=2, cutoff=0.78)
        if not options:
            return "?"
        if len(options) == 2:
            first, second = (SequenceMatcher(None, key, c).ratio() for c in options)
            if first - second < 0.06:
                return "?"
        return self.spellings[options[0]]
