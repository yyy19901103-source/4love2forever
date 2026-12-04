"""オフライン日本語音声認識（sherpa-onnx + ReazonSpeech Zipformer int8）。

音声はこの PC の中だけで処理し、外部へは送信しない。
"""

from __future__ import annotations

import os
import threading
import time
import unicodedata

from . import paths

MODEL_NAME = "sherpa-onnx-zipformer-ja-reazonspeech-2024-08-01"
MODEL_FILES = {
    "encoder": "encoder-epoch-99-avg-1.int8.onnx",
    "decoder": "decoder-epoch-99-avg-1.int8.onnx",
    "joiner": "joiner-epoch-99-avg-1.int8.onnx",
    "tokens": "tokens.txt",
}


def model_dir() -> str:
    return paths.path("models", MODEL_NAME)


def missing_model_files(d: str | None = None) -> list:
    d = d or model_dir()
    return [f for f in MODEL_FILES.values() if not os.path.exists(os.path.join(d, f))]


def load_tokens(path: str) -> set:
    toks = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            parts = line.rstrip("\n").split()
            if parts:
                toks.add(parts[0])
    return toks


def filter_hotwords(words: list, tokens: set) -> list:
    """モデルの文字表に無い文字を含む語は除く（読み込みエラー防止）。"""
    out = []
    for w in words:
        w = unicodedata.normalize("NFKC", w).replace(" ", "")
        # モデルは英字を大文字で持つ
        w = w.upper()
        if len(w) >= 2 and all(ch in tokens for ch in w):
            out.append(w)
    return out


def _is_ascii(p: str) -> bool:
    try:
        p.encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


def ascii_safe_dir(model_d: str, work_dir: str) -> tuple:
    """Windows で日本語を含むパスからモデルを読めない場合に備え、英数字だけのフォルダを用意する。

    戻り値: (モデルフォルダ, ホットワード等の作業フォルダ)
    """
    if os.name != "nt" or (_is_ascii(model_d) and _is_ascii(work_dir)):
        return model_d, work_dir
    import shutil

    root = os.path.join(os.environ.get("PROGRAMDATA") or os.environ.get("PUBLIC") or "C:\\", "VoiceWorkLog")
    safe_model = os.path.join(root, MODEL_NAME)
    if not _is_ascii(model_d):
        os.makedirs(safe_model, exist_ok=True)
        for f in MODEL_FILES.values():
            src, dst = os.path.join(model_d, f), os.path.join(safe_model, f)
            if not os.path.exists(dst) or os.path.getsize(dst) != os.path.getsize(src):
                shutil.copyfile(src, dst)
        model_d = safe_model
    if not _is_ascii(work_dir):
        work_dir = os.path.join(root, "work")
    return model_d, work_dir


class Recognizer:
    """バックグラウンドでモデルを読み込み、準備ができたら recognize() を受け付ける。"""

    def __init__(self, settings: dict, hotwords: list, work_dir: str):
        self.settings = settings
        self.hotwords = hotwords
        self.work_dir = work_dir
        self.status = "loading"  # loading / ready / error
        self.error = ""
        self.hotwords_used = 0
        self.load_sec = 0.0
        self._rec = None
        self._lock = threading.Lock()

    def start(self):
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self):
        t0 = time.time()
        try:
            import sherpa_onnx  # noqa: 遅延 import（起動を速くする）

            d = model_dir()
            miss = missing_model_files(d)
            if miss:
                raise FileNotFoundError(
                    "音声認識モデルがありません: " + ", ".join(miss) + f"（場所: {d}）。setup.bat を実行してください。"
                )
            d, work_dir = ascii_safe_dir(d, self.work_dir)
            f = {k: os.path.join(d, v) for k, v in MODEL_FILES.items()}
            common = dict(
                encoder=f["encoder"], decoder=f["decoder"], joiner=f["joiner"], tokens=f["tokens"],
                num_threads=int(self.settings.get("num_threads", 2)), sample_rate=16000, feature_dim=80,
            )
            rec = None
            method = self.settings.get("decoding_method", "modified_beam_search")
            if method == "modified_beam_search" and self.hotwords:
                hw = filter_hotwords(self.hotwords, load_tokens(f["tokens"]))
                if hw:
                    os.makedirs(work_dir, exist_ok=True)
                    hw_path = os.path.join(work_dir, "hotwords.txt")
                    with open(hw_path, "w", encoding="utf-8") as fp:
                        fp.write("\n".join(hw) + "\n")
                    try:
                        rec = sherpa_onnx.OfflineRecognizer.from_transducer(
                            **common, decoding_method="modified_beam_search", max_active_paths=4,
                            hotwords_file=hw_path, hotwords_score=float(self.settings.get("hotwords_score", 1.5)),
                        )
                        self.hotwords_used = len(hw)
                    except Exception:  # ホットワードが原因で失敗したら無しで続行
                        rec = None
            if rec is None:
                rec = sherpa_onnx.OfflineRecognizer.from_transducer(
                    **common,
                    decoding_method="modified_beam_search" if method == "modified_beam_search" else "greedy_search",
                )
            self._rec = rec
            self.load_sec = time.time() - t0
            self.status = "ready"
        except Exception as e:  # noqa: 画面にそのまま出す
            self.status = "error"
            self.error = f"{type(e).__name__}: {e}"

    def wait_ready(self, timeout: float = 120) -> bool:
        t0 = time.time()
        while self.status == "loading" and time.time() - t0 < timeout:
            time.sleep(0.05)
        return self.status == "ready"

    def recognize(self, samples, sample_rate: int) -> str:
        """samples: float32 モノラル（-1〜1）。"""
        if self.status != "ready":
            raise RuntimeError("音声認識の準備ができていません: " + (self.error or self.status))
        with self._lock:
            s = self._rec.create_stream()
            s.accept_waveform(int(sample_rate), samples)
            self._rec.decode_stream(s)
            return s.result.text.strip()
