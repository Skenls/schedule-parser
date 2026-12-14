"""Local PP-OCRv5 mobile recognition on pre-segmented cells."""

from pathlib import Path

import cv2 as cv
import numpy as np
import onnxruntime as ort


class Paddle:
    def __init__(self):
        folder = Path(__file__).with_name("models")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        self.session = ort.InferenceSession(
            str(folder / "rec.onnx"), options, providers=["CPUExecutionProvider"]
        )
        self.input = self.session.get_inputs()[0].name
        self.chars = (
            [""]
            + (folder / "dict.txt").read_text(encoding="utf-8").splitlines()
            + [" "]
        )

    def recognize(self, images, width):
        for start in range(0, len(images), 16):
            batch = []
            for image in images[start : start + 16]:
                norm = cv.normalize(image, None, 0, 255, cv.NORM_MINMAX)
                padded = cv.copyMakeBorder(
                    norm, 4, 4, 3, 3, cv.BORDER_CONSTANT, value=255
                )
                batch.append(
                    cv.resize(padded, (width, 48), interpolation=cv.INTER_CUBIC)
                )
            x = np.repeat(np.stack(batch)[:, None], 3, 1).astype(np.float32) / 127.5 - 1
            for probs in self.session.run(None, {self.input: x})[0]:
                # CTC removes adjacent repeats before removing blank tokens.
                ids = probs.argmax(axis=1)
                keep = (ids != 0) & (ids != np.roll(ids, 1))
                keep[0] = ids[0] != 0
                text = "".join(self.chars[k] for k in ids[keep])
                confidence = float(probs.max(axis=1)[keep].mean()) if keep.any() else 0
                yield text.strip(" .…"), confidence
