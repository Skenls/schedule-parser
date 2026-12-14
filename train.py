"""Build local OCR templates from the annotated training photographs."""

from pathlib import Path

import numpy as np

from glyphs import encode, tiles, variants
from local import features, groups, headers, lines, rows
from scan import decode

files = sorted(Path("training").glob("*.jpeg"))


def read(i):
    return decode(files[i].read_bytes())


def digits():
    # Two shapes of digit 3 occur in the sample headers.
    for three in [(38, 96, 35), (27, 82, 35)]:
        for i, x, y in [
            (8, 96, 35),
            (5, 85, 36),
            (31, 86, 35),
            three,
            (18, 91, 35),
            (0, 96, 36),
            (31, 99, 35),
            (14, 99, 34),
            (12, 101, 35),
            (44, 97, 35),
        ]:
            yield next(headers(read(i)))[y - 16 : y, x : x + 13]


def build():
    ps = {}
    data = {f"{k}{i}": [] for k in "xy" for i in range(5)}
    previous = None
    glyphs = []
    chars = []

    def add(i, p, name):
        if (i == 0 and name != "-") or (i == 3 and name.isdecimal() and len(name) == 3):
            for char, tile in zip(name, tiles(p, len(name)), strict=True):
                for image in variants(tile):
                    glyphs.append(image)
                    chars.append(char)
        data[f"x{i}"].append(features(p, i)[4])
        data[f"y{i}"].append(name)

    for line in Path("labels.txt").read_text().splitlines():
        a, b, name, *fields = line.split()
        i, j = int(a), int(b)
        if i not in ps:
            ps[i] = list(groups(read(i)))
        p = ps[i][j]
        if (i, j) != previous:
            add(0, p, name)
            previous = (i, j)
            k = 0
        if len(fields) == 5:
            k = int(fields.pop())
        n = {
            (1, 1): 5,
            (1, 11): 8,
            (1, 13): 9,
            (1, 15): 9,
            (1, 19): 9,
            (1, 20): 11,
            (1, 24): 6,
            (3, 10): 10,
            (3, 21): 14,
            (21, 15): 10,
            (21, 16): 7,
            (21, 18): 7,
            (21, 21): 9,
            (21, 6): 11,
            (21, 7): 7,
            (50, 5): 15,
            (51, 20): 9,
            (51, 22): 13,
        }.get((i, j), lines(p))
        z = rows(p, n)[k]
        for c, field in enumerate(fields, 1):
            if field != "-":
                add(c, z, field)
        k += 1
    for i, ns in [
        (4, "97б 96б 83м 82м 81м 181к 182к 183к 189к 10п 9п 8п 7п"),
        (50, "- 97б 96б 83м 181к 182к 183к 189к 146ш 120д 10п - 9п 8п 7п"),
        (5, "- 97б 96б 83м 82м 181к 182к 183к 189к 10п 9п 8п - 7п"),
        (
            7,
            "- 99б 98б 63ф 62ф 61ф 60ф 190к 191к 187к 188к 150ш 149ш 14п - 148ш 13п 124д 125д 126д 121д 122д 123д 11п 100б 101б",
        ),
    ]:
        for p, name in zip(groups(read(i)), ns.split(), strict=True):
            add(0, p, name)
    np.savez_compressed(
        "samples.npz", digits=list(digits()), glyphs=encode(glyphs), chars=chars, **data
    )


if __name__ == "__main__":
    build()
