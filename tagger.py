import os

import httpx
import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

MODEL = ("https://huggingface.co/MoritzLaurer/"
         "deberta-v3-base-zeroshot-v2.0/resolve/main/onnx/")
LABELS = {
    "complaint": "a complaint or a problem",
    "praise": "praise",
    "looking to buy": "looking to buy or choosing a tool",
    "other": "other: news or announcement",
}
PATH = "/tmp/model/model.onnx"


def download(log) -> None:
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    log("Downloading the model (about 700 MB)")
    with httpx.stream("GET", MODEL + "model.onnx",
                      follow_redirects=True,
                      timeout=120) as page:
        page.raise_for_status()
        with open(PATH, "wb") as f:
            for chunk in page.iter_bytes(1 << 20):
                f.write(chunk)


def load_tagger(log):
    download(log)
    words = httpx.get(MODEL + "tokenizer.json",
                      follow_redirects=True, timeout=60)
    tok = Tokenizer.from_str(words.text)
    tok.enable_truncation(512)
    opts = ort.SessionOptions()
    opts.graph_optimization_level = (
        ort.GraphOptimizationLevel.ORT_ENABLE_BASIC)
    model = ort.InferenceSession(PATH, opts)
    names = [i.name for i in model.get_inputs()]
    log("Model loaded")

    def tag(text: str) -> str:
        pairs = [(text, f"This text is {label}.")
                 for label in LABELS.values()]
        enc = tok.encode_batch(pairs)
        n = max(len(e.ids) for e in enc)

        def pad(rows):
            return np.array([r + [0] * (n - len(r))
                             for r in rows], dtype=np.int64)

        feed = {"input_ids": pad([e.ids for e in enc]),
                "attention_mask":
                    pad([e.attention_mask for e in enc])}
        if "token_type_ids" in names:
            feed["token_type_ids"] = pad(
                [e.type_ids for e in enc])
        yes = model.run(None, feed)[0][:, 0]
        sure = np.exp(yes - yes.max())
        sure /= sure.sum()
        best = int(sure.argmax())
        if sure[best] < 0.5:
            return "other"
        return list(LABELS)[best]

    return tag
