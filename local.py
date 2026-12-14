from datetime import date

import cv2 as cv
import numpy as np

from glyphs import group_hint


def boxes(a):
    mask = cv.adaptiveThreshold(
        a, 255, cv.ADAPTIVE_THRESH_GAUSSIAN_C, cv.THRESH_BINARY_INV, 31, 9
    )
    for c in cv.findContours(mask, cv.RETR_LIST, cv.CHAIN_APPROX_SIMPLE)[0]:
        _x, _y, w, h = cv.boundingRect(c)
        if w < 13 or h < 10 or cv.contourArea(c) < 0.25 * w * h:
            continue
        p = c[:, 0].astype(float)
        s = p.sum(axis=1)
        d = p[:, 0] - p[:, 1]
        yield (
            p[[s.argmin(), d.argmax(), s.argmax(), d.argmin()]],
            cv.contourArea(c),
            w * h,
        )


def headers(a):
    for p, area, _ in boxes(a):
        l, r, _b, _ = p
        w = r[0] - l[0]
        if (
            l[1] > 0.38 * len(a)
            or w < 185
            or not 0.03 * w * w < area < 0.085 * w * w
            or abs(l[1] - r[1]) > 0.13 * w
        ):
            continue
        dx, dy = (r - l) / 448
        ox, oy = l + np.array([dx * 115 + dy * 42, dy * 115 - dx * 42])
        yield cv.warpAffine(
            a,
            np.array([[dx, -dy, ox], [dy, dx, oy]]),
            (240, 42),
            flags=cv.WARP_INVERSE_MAP | cv.INTER_LINEAR,
        )


def groups(a):
    rects = [
        p
        for p, area, size in boxes(a)
        if area > 0.59 * size and 14 < p[1, 0] - p[0, 0] < 150
    ]
    for r in sorted(rects, key=lambda r: (round(r[0, 0] / a.shape[1] * 2), r[0, 1])):
        tl, tr, br, bl = r
        w = tr[0] - tl[0]
        if w < 26 or bl[1] - tl[1] < 0.35 * w:
            continue
        if not any(
            np.linalg.norm(q[0] - tr) < 6
            and np.linalg.norm(q[3] - br) < 7
            and 0.44 * w < q[1, 0] - q[0, 0] < 0.79 * w
            for q in rects
        ):
            continue
        rooms = [
            q
            for q in rects
            if 4.1 * w < q[0, 0] - tl[0] < 5.15 * w
            and abs(q[0, 1] - tl[1]) < 0.52 * w
            and abs(q[3, 1] - bl[1]) < 0.52 * w
            and 0.6 * w < q[1, 0] - q[0, 0] < 1.05 * w
        ]
        if not rooms:
            continue
        room = rooms[0]
        right = room[1]
        bottom = room[2]
        h = round(
            (bl[1] - tl[1] + bottom[1] - right[1])
            * 270
            / (right[0] - tl[0] + bottom[0] - bl[0])
            * 2
        )
        if not 25 <= h <= 390:
            continue
        m = cv.getPerspectiveTransform(
            np.float32([tl, right, bottom, bl]),
            np.float32([[0, 0], [540, 0], [540, h], [0, h]]),
        )
        yield cv.warpPerspective(a, m, (870, h), flags=cv.INTER_CUBIC, borderValue=255)


def read_date(a, digits):
    candidates = []
    for p in headers(a):
        scores = np.stack([cv.matchTemplate(p, t, cv.TM_CCOEFF_NORMED) for t in digits])
        scores = scores.reshape(-1, 10, *scores.shape[1:]).max(axis=0)
        scores = np.stack([cv.dilate(s, np.ones((3, 5), np.uint8)) for s in scores])
        for step in np.arange(12.4, 14.2, 0.2):
            matches = np.stack(
                [
                    scores[:, 14:26, 55 + round(i * step) : 113 + round(i * step)]
                    for i in [0, 1, 3, 4, 6, 7]
                ]
            )
            fit = matches.max(axis=1).mean(axis=0)
            y, x = np.unravel_index(fit.argmax(), fit.shape)
            d, e, m, n, u, v = matches[:, :, y, x].argmax(axis=1).tolist()
            if fit[y, x] < 0.58:
                continue
            try:
                candidates.append(
                    (fit[y, x], date(2000 + 10 * u + v, 10 * m + n, 10 * d + e))
                )
            except ValueError:
                pass
    return max(candidates, default=(0, None))[1]


def rows(p, n):
    return cv.resize(p[3:-3], (870, n * 20), interpolation=cv.INTER_LINEAR).reshape(
        n, 20, 870
    )


def lines(p):
    def quality(n):
        a = rows(p, n)[:, :, 167:451].astype(float)
        # Characters share a baseline and repeat at a fixed pitch.
        return a.mean(axis=(0, 2)).std() + a.mean(axis=0).std() * 0.3

    return max(
        range(max(1, round((len(p) - 6) / 19) - 1), round((len(p) - 6) / 16) + 2),
        key=quality,
    )


# Column bounds after perspective correction
COLUMNS = [(6, 89), (106, 151), (166, 453), (468, 535), (552, 840)]


def vector(p):
    p = cv.resize(p, (p.shape[1] // 3, 10), interpolation=cv.INTER_AREA).astype(
        np.float32
    )
    return (p - p.mean()).flatten() / max(1, np.linalg.norm(p - p.mean()))


def features(p, col):
    left, right = COLUMNS[col]
    if col == 0:
        p = p[:29]
    return np.stack(
        [
            vector(p[2 + dy : len(p) - 2 + dy, left + dx : right + dx])
            for dy in [-2, 0, 2]
            for dx in [-4, 0, 4]
        ]
    )


def template_scores(p, col, model):
    left, right = COLUMNS[col]
    scores = (features(p, col) @ model[f"x{col}"].T).max(axis=0)
    # Perspective changes the horizontal character pitch slightly.
    if col in (2, 4) and scores.max() < 0.78:
        for scale in (0.94, 1.06):
            alt = p.copy()
            alt[:, left:right] = cv.resize(
                p[:, left : left + round((right - left) * scale)],
                (right - left, len(p)),
            )
            scores = np.maximum(
                scores, (features(alt, col) @ model[f"x{col}"].T).max(axis=0)
            )
    return scores


def predict(p, col, model):
    left, right = COLUMNS[col]
    if col in [3, 4] and p[3:-3, left + 3 : right - 3].std() < 19:
        return "-", 1
    scores = template_scores(p, col, model)
    k = scores.argmax()
    return str(model[f"y{col}"][k]), round(float(scores[k]), 2)


# Printed order disambiguates similar glyphs, e.g. 96б and 98б. Both
# missing groups and spurious rectangles may be skipped.
ORDER = [
    "99б",
    "98б",
    "63ф",
    "62ф",
    "61ф",
    "60ф",
    "190к",
    "191к",
    "187к",
    "188к",
    "150ш",
    "149ш",
    "14п",
    "148ш",
    "13п",
    "124д",
    "125д",
    "126д",
    "121д",
    "122д",
    "123д",
    "11п",
    "100б",
    "101б",
    "97б",
    "96б",
    "83м",
    "82м",
    "81м",
    "181к",
    "182к",
    "183к",
    "189к",
    "146ш",
    "120д",
    "10п",
    "9п",
    "8п",
    "7п",
]


def named_groups(a, model, ocr):
    best = [(0, [])] * (len(ORDER) + 1)
    panels = list(groups(a))
    labels = ocr.recognize([p[:29, 5:92] for p in panels], 128)
    for p, (label, confidence) in zip(panels, labels, strict=True):
        scores = (features(p, 0) @ model["x0"].T).max(axis=0)
        if model["y0"][scores.argmax()] == "-":
            continue
        # Each numeric prefix is unique here. OCR often confuses б and 6.
        if confidence >= 0.75 and label[:-1].isdecimal():
            for name in ORDER:
                if label[:-1] == name[:-1]:
                    scores[model["y0"] == name] += 0.25
        guess = model["y0"][scores.argmax()]
        hint = group_hint(p, len(guess), model)
        if hint:
            scores[model["y0"] == hint] += 0.08
        prev = best.copy()
        for j, name in enumerate(ORDER, 1):
            score = float(scores[model["y0"] == name].max())
            options = [prev[j], best[j - 1]]
            if score >= 0.53 and score >= scores.max() - 0.17:
                options.append(
                    (prev[j - 1][0] + score - 0.48, prev[j - 1][1] + [(name, p)])
                )
            best[j] = max(options, key=lambda t: t[0])
    return best[-1][1]


def grid(p, model):
    # Score alternative line spacings by the alignment of the printed
    # numbers. A blank number cell belongs to the preceding lesson.
    def candidate(n):
        grid_rows = rows(p, n)
        result = []
        points = 0
        last = 0
        for z in grid_rows:
            center = z[6:14, 129:148]
            contrast = np.percentile(z[:, 106:151], 95) - np.percentile(center, 10)
            if contrast < 0.41 * float(np.ptp(z[:, 106:151])) or center.std() < 16:
                points += 0.88 if result and result[-1] else 0.4
                result.append(None)
                continue
            scores = (features(z, 1) @ model["x1"].T).max(axis=0)
            numbers = model["numbers"]
            if last:
                scores = scores + np.where(
                    numbers == last + 1, 0.085, np.where(numbers == last, 0, -0.12)
                )
            k = scores.argmax()
            last = int(numbers[k])
            result.append(last)
            points += scores[k]
        quality = points / n - 0.014 * abs((len(p) - 6) / n - 17.8)
        return quality, list(zip(result, grid_rows))

    return max(
        (
            candidate(n)
            for n in range(
                max(1, round((len(p) - 6) / 20)), round((len(p) - 6) / 15) + 1
            )
        ),
        key=lambda t: t[0],
    )[1]
