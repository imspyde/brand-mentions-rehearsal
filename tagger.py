import numpy as np
import onnxruntime as ort
from huggingface_hub import hf_hub_download
from tokenizers import Tokenizer

# A small, free AI model from Hugging Face. It can sort text
# into labels it was never trained on ("zero-shot").
MODEL = "MoritzLaurer/deberta-v3-base-zeroshot-v2.0"
LABELS = ["positive", "negative", "neutral"]


def load_tagger():
    path = hf_hub_download(MODEL, "onnx/model.onnx",
                           cache_dir="/tmp/model")  # 700 MB
    model = ort.InferenceSession(path)
    words = Tokenizer.from_pretrained(MODEL)
    words.enable_truncation(512)
    words.enable_padding()

    def tag(text):
        # ask once per label: "This text is positive." ...
        asks = [(text, f"This text is {x}.") for x in LABELS]
        pairs = words.encode_batch(asks)
        feed = {"input_ids": [p.ids for p in pairs],
                "attention_mask":
                    [p.attention_mask for p in pairs]}
        feed = {k: np.array(v) for k, v in feed.items()}
        yes = model.run(None, feed)[0][:, 0]
        return LABELS[int(yes.argmax())]  # the best fit

    return tag
