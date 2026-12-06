"""サーバーの API（音声合成部分は偽物に差し替えて、VOICEVOX が無い環境でも試す）。"""

import io
import json
import os
import threading
import urllib.error
import urllib.request
import zipfile

import pytest
from vrd_testutil import APP_DIR, copy_config, make_pptx

from vrd.config import load_config
from vrd.engine import EngineError, silence_wav
from vrd.server import App, serve
from vrd.textproc import apply_rules


class FakeEngine:
    status = "ready"
    error = ""
    load_sec = 0.1
    threads = 2

    def __init__(self, rules):
        self.rules = rules
        self.dict_errors = []
        self.words = []
        self.calls = []
        self.speakers = [
            {"name": "ずんだもん", "styles": [{"id": 3, "name": "ノーマル"}, {"id": 1, "name": "あまあま"}]},
            {"name": "九州そら", "styles": [{"id": 16, "name": "ノーマル"}]},
            {"name": "No.7", "styles": [{"id": 29, "name": "ノーマル"}]},
        ]

    def synth(self, style_id, text="", kana="", params=None, offsets=None):
        self.calls.append((style_id, apply_rules(text, self.rules), kana, params, offsets))
        if kana == "ERR":
            raise EngineError("読み記号の書き方に誤りがあります")
        return silence_wav(0.25), kana or "テ'スト", 0.25

    def phrases_json(self, style_id, text="", kana=""):
        return {"kana": "テ'スト", "phrases": [{"moras": [], "accent": 1}]}

    def set_dictionary(self, words):
        self.words = words
        return [(w.surface, "x") for w in words if w.surface == "NG"]

    def check_words(self, words):
        return [(w.surface, "ヨワイ") for w in words if w.surface == "WEAK"]

    def set_rules(self, rules):
        self.rules = rules


@pytest.fixture
def srv(tmp_path):
    cfg = load_config(copy_config(tmp_path))
    eng = FakeEngine(cfg.rules)
    app = App(cfg, eng, os.path.join(APP_DIR, "web"))
    httpd, url = serve(app, "127.0.0.1", 18770)
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    yield url, app, eng
    httpd.shutdown()
    httpd.server_close()


def post(url, path, obj=None, raw=None):
    data = raw if raw is not None else json.dumps(obj or {}).encode("utf-8")
    req = urllib.request.Request(url.rstrip("/") + path, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def get(url, path):
    try:
        with urllib.request.urlopen(url.rstrip("/") + path, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_state_and_index(srv):
    url, app, eng = srv
    code, body = get(url, "/api/state")
    st = json.loads(body)
    assert code == 200 and st["engine"]["status"] == "ready"
    names = {v["name"]: v for v in st["voices"]}
    assert names["ずんだもん"]["usable"] and not names["No.7"]["usable"]
    assert names["ずんだもん"]["styles"][0]["hz"] is not None
    assert st["dictionary"] and st["presets"]
    code, body = get(url, "/")
    assert code == 200 and "やさしい読み上げ".encode() in body
    assert get(url, "/../config/settings.json")[0] == 404
    assert get(url, "/%2e%2e/app.py")[0] == 404


def test_split(srv):
    url, _, _ = srv
    code, _, body = post(url, "/api/split", {"text": "こんにちは。元気？\n\n次"})
    j = json.loads(body)
    assert [s["text"] for s in j["sentences"]] == ["こんにちは。", "元気？", "次"]


def test_synth_and_restrictions(srv):
    url, _, eng = srv
    code, h, body = post(url, "/api/synth", {"style_id": 3, "text": "80℃", "params": {"speed": 1.2}})
    assert code == 200 and h["Content-Type"] == "audio/wav" and body[:4] == b"RIFF"
    assert eng.calls[-1][1] == "80度"  # 置換ルールが効く
    assert float(h["X-Sec"]) == 0.25
    code, _, body = post(url, "/api/synth", {"style_id": 29, "text": "a"})  # 企業利用は要確認の声
    assert code == 400 and "事前確認" in json.loads(body)["message"]
    code, _, body = post(url, "/api/synth", {"style_id": 999, "text": "a"})
    assert code == 400
    code, _, body = post(url, "/api/synth", {"style_id": 3, "kana": "ERR"})
    assert code == 400 and "読み記号" in json.loads(body)["message"]


def test_corporate_off_allows_all(srv):
    url, app, _ = srv
    app.cfg.settings["corporate_use"] = False
    app._catalog = None
    code, _, _ = post(url, "/api/synth", {"style_id": 29, "text": "a"})
    assert code == 200


def test_export_wav_and_zip(srv):
    url, _, _ = srv
    items = [{"style_id": 3, "text": "あ", "gap": 0.5}, {"style_id": 16, "text": "い", "gap": 2}]
    code, h, body = post(url, "/api/export", {"items": items, "file": "yomiage_2026/x"})
    assert code == 200 and body[:4] == b"RIFF"
    from vrd.wavutil import duration
    assert abs(duration(body) - (0.25 + 0.5 + 0.25)) < 0.01  # 最後の間は付けない
    assert h["Content-Disposition"] == 'attachment; filename="yomiage_2026_x.wav"'
    blocks = [{"name": "はじめに", "items": items}, {"name": "空", "items": []}, {"name": "まとめ", "items": items[:1]}]
    code, h, body = post(url, "/api/export_zip", {"blocks": blocks, "name": "発表"})
    z = zipfile.ZipFile(io.BytesIO(body))
    names = z.namelist()
    assert names == ["slide01.wav", "slide03.wav", "credits.txt", "slides.txt"]
    idx = z.read("slides.txt").decode("utf-8-sig")
    assert "1\tslide01.wav\tはじめに" in idx and "2\t（ノートなし）\t空" in idx
    cred = z.read("credits.txt").decode("utf-8-sig")
    assert "VOICEVOX:ずんだもん" in cred and "VOICEVOX:九州そら" in cred
    code, _, body = post(url, "/api/export", {"items": []})
    assert not json.loads(body)["ok"]


def test_dictionary_save(srv, tmp_path):
    url, app, eng = srv
    rows = [{"表記": "MHI", "読み": "えむえいちあい", "アクセント": "0", "品詞": "固有名詞", "優先度": "5", "メモ": ""},
            {"表記": "", "読み": "", "アクセント": "", "品詞": "名詞", "優先度": "", "メモ": ""}]
    j = json.loads(post(url, "/api/dictionary", {"rows": rows})[2])
    assert j["ok"] and j["dictionary"][0]["読み"] == "エムエイチアイ"
    assert [w.surface for w in eng.words] == ["MHI"]
    assert [w.surface for w in load_config(app.cfg.config_dir).words] == ["MHI"]
    j = json.loads(post(url, "/api/dictionary", {"rows": [{"表記": "X", "読み": "abc"}]})[2])
    assert not j["ok"] and "読み" in j["message"]
    j = json.loads(post(url, "/api/dictionary", {"rows": [{"表記": "X", "読み": "エックス"}, {"表記": "X", "読み": "バツ"}]})[2])
    assert not j["ok"] and "重複" in j["message"]
    j = json.loads(post(url, "/api/dictionary", {"rows": [{"表記": "NG", "読み": "エヌジー"}]})[2])
    assert not j["ok"] and "登録できません" in j["message"]
    j = json.loads(post(url, "/api/dictionary", {"rows": [{"表記": "WEAK", "読み": "ウィーク"}]})[2])
    assert not j["ok"] and "優先度" in j["message"] and j["weak"] == ["WEAK"]


def test_replace_and_presets_save(srv):
    url, app, eng = srv
    j = json.loads(post(url, "/api/replace", {"rows": [{"置換前": "★", "置換後": "", "種類": "文字", "メモ": ""}]})[2])
    assert j["ok"] and len(eng.rules) == 1
    j = json.loads(post(url, "/api/replace", {"rows": [{"置換前": "(", "置換後": "", "種類": "正規表現"}]})[2])
    assert not j["ok"]
    j = json.loads(post(url, "/api/presets", {"presets": [{"name": "朝礼", "style_id": 16, "params": {"speed": 5}}, {"name": ""}]})[2])
    assert j["ok"] and j["my_presets"][0]["params"]["speed"] == 2.0 and len(j["my_presets"]) == 1
    assert load_config(app.cfg.config_dir).my_presets[0]["name"] == "朝礼"


def test_pptx_upload(srv):
    url, _, _ = srv
    data = make_pptx([("表紙", [["こんにちは。"]], False)])
    j = json.loads(post(url, "/api/pptx", raw=data)[2])
    assert j["ok"] and j["slides"][0]["notes"] == "こんにちは。"
    code, _, body = post(url, "/api/pptx", raw=b"xx")
    assert code == 400


def test_engine_not_ready(srv):
    url, app, eng = srv
    eng.status = "loading"
    app._catalog = None
    code, _, body = post(url, "/api/synth", {"style_id": 3, "text": "a"})
    assert code == 400
