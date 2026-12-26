"""CPU MiniLM embedding without importing PyTorch."""
import json
from pathlib import Path

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"

def cache_model():
    """Allow the deployment build to cache pinned weights before serving requests."""
    from huggingface_hub import hf_hub_download

    return {name: hf_hub_download(MODEL, name, revision=REVISION)
            for name in ("tokenizer.json", "sentence_bert_config.json", "onnx/model.onnx")}


def direct_onnx(batch_size=4):
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    files = cache_model()
    tokenizer = Tokenizer.from_file(files["tokenizer.json"])
    config = json.loads(Path(files["sentence_bert_config.json"]).read_text())
    tokenizer.enable_truncation(max_length=config["max_seq_length"])
    tokenizer.enable_padding(pad_id=tokenizer.token_to_id("[PAD]"), pad_token="[PAD]")
    # Requests can already run concurrently. A host-sized thread pool can
    # starve the isolated OCR process under a shared container CPU quota.
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    session = ort.InferenceSession(files["onnx/model.onnx"], sess_options=options,
                                   providers=["CPUExecutionProvider"])

    def encode(texts):
        vectors = []
        for start in range(0, len(texts), batch_size):
            batch = tokenizer.encode_batch(
                [s.replace("\n", " ").strip() for s in texts[start:start + batch_size]]
            )
            inputs = {
                "input_ids": np.asarray([t.ids for t in batch], dtype=np.int64),
                "attention_mask": np.asarray([t.attention_mask for t in batch], dtype=np.int64),
                "token_type_ids": np.asarray([t.type_ids for t in batch], dtype=np.int64),
            }
            tokens = session.run(None, {i.name: inputs[i.name] for i in session.get_inputs()})[0]
            mask = inputs["attention_mask"][:, :, None].astype(np.float32)
            pooled = (tokens * mask).sum(axis=1) / mask.sum(axis=1)
            vectors.extend((pooled / np.linalg.norm(pooled, axis=1, keepdims=True)).tolist())
        return vectors

    return encode
