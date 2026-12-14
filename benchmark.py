"""Reproduce the room comparison on manually read cells outside the room templates."""

from pathlib import Path

from glyphs import room_digits
from local import grid, groups, predict
from scan import Reader, decode, read_room

# Photograph index, group rectangles, and room in the first printed row.
CASES = [
    (3, [1, 4, 7, 11, 14, 17], "- 509 515 405 507 511"),
    (7, [1, 5, 9, 13, 18, 22], "- 106 409 308 507 101"),
    (9, [1, 5, 9, 13, 18, 22], "512 202 407 509 502 511"),
    (16, [1, 4, 7, 11, 15, 18], "502 502 509 106 407 511"),
    (19, [1, 5, 9, 13, 18, 22], "- 308 408 508 507 101"),
    (31, [1, 3, 5, 7, 9, 12], "- 310 302 207 410 304"),
    (37, [0, 4, 8, 12, 16, 20], "308 508 106 - 414 505"),
    (44, [1, 2, 3, 4, 5, 6], "- - - 508 501 308"),
    (55, [1, 5, 9, 13, 18, 22], "- 501 409 507 509 101"),
    (59, [1, 5, 9, 14, 18, 22], "- 202 301 512 313 312"),
]


# Additional middle rows. Skip missing, cut or illegible numbers.
MIDDLE = [
    (8, "513 513 507 501 106 409 - - 304 -"),
    (20, "402 305 306 302 210 302 405 409 301 -"),
    (27, "402 310 306 502 505 202 501 508 - 106"),
    (34, "515 508 302 512 210 310 210 - 411 -"),
    (41, "313 - 402 - 408 - - 414 - 513"),
    (49, "308 508 414 512 304 201 - 410 207 106"),
    (56, "508 411 306 - 210 505 409 207 103 -"),
]


def main():
    reader = Reader()
    files = sorted(Path("training").glob("*.jpeg"))
    correct = [0] * 4
    total = 0
    for i, indices, labels in CASES + [(i, None, label) for i, label in MIDDLE]:
        panels = list(groups(decode(files[i].read_bytes())))
        cells = []
        for j in indices or range(1, 11):
            lines = grid(panels[j], reader.model)
            cells.append(lines[0 if indices else len(lines) // 2][1])
        outputs = reader.ocr.recognize([z[:, 468:534] for z in cells], 96)
        for z, expected, result in zip(cells, labels.split(), outputs, strict=True):
            if expected == "-":
                continue
            total += 1
            predictions = [
                predict(z, 3, reader.model)[0],
                room_digits(z, reader.model)[0],
                result[0],
                read_room(z, reader.model, result),
            ]
            for j, text in enumerate(predictions):
                correct[j] += text == expected
    for label, hits in zip(
        ["Целая ячейка", "Символы", "PaddleOCR", "Бот"], correct, strict=True
    ):
        print(f"{label}  {hits}/{total}")


if __name__ == "__main__":
    main()
