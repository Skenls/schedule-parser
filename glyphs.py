"""Small banks of glyphs taken from rectified timetable cells."""

import cv2 as cv
import numpy as np


def variants(tile):
    # Residual skew and uneven light after correcting page perspective.
    for angle, light in [(0, 0), (-5, 35), (5, -35), (-2, -24), (2, 24)]:
        matrix = cv.getRotationMatrix2D((10, 10), angle, 1)
        image = cv.warpAffine(tile, matrix, (20, 20), borderMode=cv.BORDER_REPLICATE)
        gradient = np.linspace(-light, light, 20)
        yield np.clip(image.astype(float) + gradient, 0, 255).astype(np.uint8)


def tiles(cell, count):
    # The printer uses a fixed character advance, right-aligned for group IDs.
    if cell.shape[0] > 20:
        right = 89 if count == 4 else 69
        cell = cv.resize(cell[2:26, right - count * 20 : right], (count * 20, 20))
    else:
        cell = cell[:, 473:533]
    return np.hsplit(cell, count)


def encode(images):
    vectors = np.array(
        [cv.resize(im, (10, 10), interpolation=cv.INTER_AREA) for im in images],
        np.float32,
    ).reshape(-1, 100)
    vectors -= vectors.mean(axis=1, keepdims=True)
    return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1)


def lookup(tiles, model):
    patches = [
        cv.warpAffine(
            im,
            np.float32([[1, 0, x], [0, 1, y]]),
            (20, 20),
            borderMode=cv.BORDER_REPLICATE,
        )
        for im in tiles
        for x in (-2, 0, 2)
        for y in (-2, 0, 2)
    ]
    scores = encode(patches) @ model["glyphs"].T
    return scores.reshape(len(tiles), 9, -1).max(axis=1)


def room_digits(z, model):
    scores = lookup(tiles(z, 3), model)
    choices = model["chars"]
    scores[:, model["letters"]] = -1
    return "".join(choices[scores.argmax(axis=1)]), scores.max(axis=1).min()


def group_hint(panel, count, model):
    scores = lookup(tiles(panel, count), model)
    scores[:-1, model["letters"]] = -1
    scores[-1, ~model["letters"]] = -1
    if scores.max(axis=1).min() < 0.75:
        return None
    return "".join(model["chars"][scores.argmax(axis=1)])
