"""音声合成エンジン（VOICEVOX CORE の Python API を包む）。

音声はこの PC の中だけで作り、外部へは送信しない。
"""

from __future__ import annotations

import dataclasses
import glob
import os
import re
import shutil
import threading
import time
from collections import OrderedDict

from . import paths
from .config import clean_params
from .textproc import apply_rules, normalize_kana, speakable

ENGINE_DIR_NAME = "engine"
DICT_DIR_NAME = "open_jtalk_dic_utf_8-1.11"
SAMPLE_RATE = 24000


class EngineError(Exception):
    """利用者に見せるエラー。"""


def engine_dir() -> str:
    return paths.path(ENGINE_DIR_NAME)


def find_runtime(d: str) -> str | None:
    pats = ["runtime/**/voicevox_onnxruntime.dll", "runtime/**/libvoicevox_onnxruntime.so.*",
            "runtime/**/libvoicevox_onnxruntime.*.dylib", "runtime/**/libvoicevox_onnxruntime.dylib"]
    for p in pats:
        hits = sorted(glob.glob(os.path.join(d, p), recursive=True))
        hits = [h for h in hits if os.path.isfile(h) and not os.path.islink(h)] or hits
        if hits:
            return hits[-1]
    return None


def find_vvms(d: str) -> list:
    files = glob.glob(os.path.join(d, "vvms", "*.vvm"))

    def key(p):
        b = os.path.basename(p)[:-4]
        return (0, int(b), "") if b.isdigit() else (1, 0, b)

    return sorted(files, key=key)


def missing_parts(d: str | None = None) -> list:
    d = d or engine_dir()
    miss = []
    if not find_runtime(d):
        miss.append("runtime（VOICEVOX ONNX Runtime）")
    if not os.path.isfile(os.path.join(d, DICT_DIR_NAME, "sys.dic")):
        miss.append(f"{DICT_DIR_NAME}（読みの辞書）")
    if not find_vvms(d):
        miss.append("vvms（音声モデル）")
    return miss


def _is_ascii(p: str) -> bool:
    try:
        p.encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


def ascii_safe_dict(dict_dir: str) -> str:
    """Windows で日本語を含むフォルダから辞書を読めない場合に備え、英数字だけのフォルダへ写す。"""
    if os.name != "nt" or _is_ascii(dict_dir):
        return dict_dir
    root = os.path.join(os.environ.get("PROGRAMDATA") or os.environ.get("PUBLIC") or "C:\\", "VoiceReader")
    dst = os.path.join(root, DICT_DIR_NAME)
    os.makedirs(dst, exist_ok=True)
    for f in os.listdir(dict_dir):
        s, t = os.path.join(dict_dir, f), os.path.join(dst, f)
        if os.path.isfile(s) and (not os.path.exists(t) or os.path.getsize(t) != os.path.getsize(s)):
            shutil.copyfile(s, t)
    return dst


# ------------------------------------------------------------------ 変換
def phrases_to_json(aps) -> list:
    def mora(m):
        if isinstance(m, dict):
            return {k: m.get(k) for k in ("text", "consonant", "consonant_length", "vowel", "vowel_length", "pitch")}
        return {"text": m.text, "consonant": m.consonant, "consonant_length": m.consonant_length,
                "vowel": m.vowel, "vowel_length": m.vowel_length, "pitch": m.pitch}

    return [{"moras": [mora(m) for m in a.moras], "accent": a.accent,
             "pause_mora": mora(a.pause_mora) if a.pause_mora is not None else None,
             "is_interrogative": bool(a.is_interrogative)} for a in aps]


def adjust_phrases(aps, offsets=None, pause_scale: float = 1.0):
    """句ごとの音高の上げ下げ（offsets）と、読点の間（pause_scale）を反映する。"""
    out = []
    for i, a in enumerate(aps):
        off = 0.0
        if offsets and i < len(offsets):
            try:
                off = max(-1.0, min(1.0, float(offsets[i] or 0)))
            except (TypeError, ValueError):
                off = 0.0
        moras = a.moras
        if off:
            moras = [dataclasses.replace(m, pitch=m.pitch + off) if m.pitch > 0 else m for m in moras]
        pm = a.pause_mora
        if pm is not None and pause_scale != 1.0:
            # 実測（voicevox_core 0.17.1）: pause_mora は Mora ではなく dict で返ることがある
            if isinstance(pm, dict):
                pm = {**pm, "vowel_length": max(0.0, float(pm.get("vowel_length") or 0) * pause_scale)}
            else:
                pm = dataclasses.replace(pm, vowel_length=max(0.0, pm.vowel_length * pause_scale))
        out.append(dataclasses.replace(a, moras=moras, pause_mora=pm))
    return out


def silence_wav(sec: float, rate: int = SAMPLE_RATE) -> bytes:
    from .wavutil import make_wav

    return make_wav(b"\x00\x00" * int(max(0.0, sec) * rate), rate)


class Engine:
    """バックグラウンドで準備し、準備ができたら synth() を受け付ける。"""

    def __init__(self, settings: dict, words: list, rules: list, base: str | None = None):
        self.settings = settings
        self.words = list(words)
        self.rules = list(rules)
        self.base = base or engine_dir()
        self.status = "loading"  # loading / ready / error
        self.error = ""
        self.load_sec = 0.0
        self.threads = 0
        self.speakers = []  # [{"name","uuid","styles":[{"id","name","type"}]}]
        self.dict_errors = []
        self._style_file = {}  # style_id -> vvm path
        self._loaded = OrderedDict()  # vvm path -> model id
        self._syn = None
        self._oj = None
        self._vc = None
        self._lock = threading.RLock()

    # ------------------------------------------------------------ 起動
    def start(self):
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self):
        t0 = time.time()
        try:
            miss = missing_parts(self.base)
            if miss:
                raise EngineError("音声合成の部品がありません: " + "、".join(miss) +
                                  f"（場所: {self.base}）。setup.bat を実行してください。")
            import voicevox_core as vc  # noqa: 遅延 import（起動を速くする）
            from voicevox_core.blocking import Onnxruntime, OpenJtalk, Synthesizer, VoiceModelFile

            self._vc = vc
            self._VoiceModelFile = VoiceModelFile
            ort = Onnxruntime.load_once(filename=find_runtime(self.base))
            oj = OpenJtalk(ascii_safe_dict(os.path.join(self.base, DICT_DIR_NAME)))
            n = int(self.settings.get("cpu_threads") or 0)
            if n <= 0:
                n = max(1, min(4, os.cpu_count() or 2))
            self.threads = n
            self._syn = Synthesizer(ort, oj, acceleration_mode="CPU", cpu_num_threads=n)
            self._oj = oj
            speakers = {}
            for path in find_vvms(self.base):
                with VoiceModelFile.open(path) as m:
                    for c in m.metas:
                        sp = speakers.setdefault(c.speaker_uuid, {"name": c.name, "uuid": c.speaker_uuid, "styles": []})
                        for s in c.styles:
                            if str(s.type) not in ("talk", "streaming_talk") and "talk" not in str(s.type):
                                continue  # 歌唱用は使わない
                            sid = int(s.id)
                            if sid in self._style_file:
                                continue
                            self._style_file[sid] = path
                            sp["styles"].append({"id": sid, "name": s.name})
            self.speakers = [sp for sp in speakers.values() if sp["styles"]]
            if not self._style_file:
                raise EngineError("読み上げに使える声が見つかりません（vvms フォルダを確認してください）。")
            self.set_dictionary(self.words)
            self.load_sec = time.time() - t0
            self.status = "ready"
        except EngineError as e:
            self.status, self.error = "error", str(e)
        except Exception as e:  # noqa: 画面にそのまま出す
            self.status, self.error = "error", f"{type(e).__name__}: {e}"

    def wait_ready(self, timeout: float = 120) -> bool:
        t0 = time.time()
        while self.status == "loading" and time.time() - t0 < timeout:
            time.sleep(0.05)
        return self.status == "ready"

    def _need_ready(self):
        if self.status != "ready":
            raise EngineError("音声合成の準備ができていません: " + (self.error or "準備中です。少し待ってください。"))

    # ------------------------------------------------------------ 辞書
    def set_dictionary(self, words: list) -> list:
        """読み辞書を入れ替える。登録できなかった語の一覧（[(表記, 理由)]）を返す。"""
        self.words = list(words)
        if self._oj is None:
            return []
        vc = self._vc
        from voicevox_core.blocking import UserDict

        d = UserDict()
        errors = []
        for w in self.words:
            try:
                d.add_word(vc.UserDictWord(surface=w.surface, pronunciation=w.reading, accent_type=w.accent,
                                           word_type=w.word_type, priority=w.priority))
            except Exception as e:  # noqa
                errors.append((w.surface, f"{e}"))
        with self._lock:
            self._oj.use_user_dict(d)
        self.dict_errors = errors
        return errors

    def check_words(self, words: list) -> list:
        """登録した語が、その語だけを読ませたときに登録どおりの読みになるか確かめる。
        ならなかった語の一覧 [(表記, 実際の読み)] を返す（元の辞書の語に負けている＝優先度不足など）。"""
        if self.status != "ready" or not self._style_file:
            return []
        sid = next(iter(self._style_file))
        out = []
        for w in words:
            try:
                _aps, k = self.phrases(sid, text=w.surface)
            except Exception:  # noqa
                continue
            got = re.sub(r"[/'_、？]", "", k)
            if got != normalize_kana(w.reading).replace("'", ""):
                out.append((w.surface, got))
        return out

    def set_rules(self, rules: list):
        self.rules = list(rules)

    # ------------------------------------------------------------ 声
    def has_style(self, style_id: int) -> bool:
        return int(style_id) in self._style_file

    def _ensure(self, style_id: int):
        path = self._style_file.get(int(style_id))
        if path is None:
            raise EngineError(f"声（番号 {style_id}）が見つかりません。")
        if path in self._loaded:
            self._loaded.move_to_end(path)
            return
        limit = max(1, int(self.settings.get("max_loaded_models") or 4))
        while len(self._loaded) >= limit:
            _old, mid = self._loaded.popitem(last=False)
            try:
                self._syn.unload_voice_model(mid)
            except Exception:  # noqa
                pass
        with self._VoiceModelFile.open(path) as m:
            self._syn.load_voice_model(m)
            self._loaded[path] = m.id

    # ------------------------------------------------------------ 合成
    def read_text(self, text: str) -> str:
        return apply_rules(text, self.rules)

    def phrases(self, style_id: int, text: str = "", kana: str = ""):
        """(アクセント句の列, 読み記号) を返す。kana があれば kana を優先する。"""
        self._need_ready()
        vc = self._vc
        with self._lock:
            self._ensure(style_id)
            if kana:
                k = normalize_kana(kana)
                try:
                    aps = self._syn.create_accent_phrases_from_kana(k, int(style_id))
                except Exception as e:  # noqa
                    raise EngineError(f"読み記号の書き方に誤りがあります（{_short(e)}）。"
                                      "句は / か 、 で区切り、各句に ' を1つ付けてください。")
                return aps, vc.AudioQuery.from_accent_phrases(aps).kana
            t = self.read_text(text)
            if not speakable(t):
                return [], ""
            try:
                aps = self._syn.create_accent_phrases(t, int(style_id))
            except Exception as e:  # noqa
                if type(e).__name__ == "AnalyzeTextError":
                    return [], ""  # 記号だけなど、読める文字が無い
                raise
            return aps, vc.AudioQuery.from_accent_phrases(aps).kana

    def synth(self, style_id: int, text: str = "", kana: str = "", params: dict | None = None,
              offsets: list | None = None) -> tuple:
        """(WAV バイト列, 読み記号, 秒数) を返す。"""
        p = clean_params(params)
        aps, k = self.phrases(style_id, text, kana)
        if not aps:
            sec = p["pre"] + p["post"]
            return silence_wav(sec), k, sec
        vc = self._vc
        aps = adjust_phrases(aps, offsets, p["pause"])
        q = vc.AudioQuery.from_accent_phrases(aps)
        q = dataclasses.replace(q, speed_scale=p["speed"], pitch_scale=p["pitch"], intonation_scale=p["intonation"],
                                volume_scale=p["volume"], pre_phoneme_length=p["pre"], post_phoneme_length=p["post"],
                                output_sampling_rate=SAMPLE_RATE, output_stereo=False)
        with self._lock:
            self._ensure(style_id)
            wav = self._syn.synthesis(q, int(style_id), enable_interrogative_upspeak=True)
        sec = max(0, len(wav) - 44) / 2 / SAMPLE_RATE
        return wav, k, sec

    def phrases_json(self, style_id: int, text: str = "", kana: str = "") -> dict:
        aps, k = self.phrases(style_id, text, kana)
        return {"kana": k, "phrases": phrases_to_json(aps)}


def _short(e: Exception) -> str:
    s = str(e)
    return s if len(s) < 160 else s[:160] + "…"
