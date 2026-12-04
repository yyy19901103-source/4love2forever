import json
import threading
import urllib.request

import pytest

np = pytest.importorskip("numpy")

from vwl.classifier import Classifier  # noqa: E402
from vwl.server import App, make_handler  # noqa: E402
from vwl.worklog import WorkLog  # noqa: E402


class FakeRecognizer:
    status = "ready"
    error = ""
    hotwords_used = 0
    load_sec = 0.0

    def __init__(self):
        self.next_text = "クレーン待ちで作業中断"

    def recognize(self, samples, sr):
        return self.next_text


@pytest.fixture
def server(cfg, tmp_path):
    from http.server import ThreadingHTTPServer
    import os

    web = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
    rec = FakeRecognizer()
    app = App(cfg, Classifier(cfg), WorkLog(cfg, str(tmp_path / "out")), rec, web)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    yield base, app, rec
    httpd.shutdown()
    httpd.server_close()


def get(url):
    with urllib.request.urlopen(url) as r:
        return r.status, r.headers, r.read()


def post(url, obj=None, data=None, headers=None):
    body = data if data is not None else json.dumps(obj or {}).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers=headers or {"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read().decode())


def tone(sec=1.0, sr=48000, amp=0.1):
    t = np.arange(int(sec * sr)) / sr
    return (amp * np.sin(2 * np.pi * 300 * t)).astype("<f4").tobytes()


def test_index_and_state(server):
    base, app, rec = server
    code, h, body = get(base + "/")
    assert code == 200 and "音声作業記録" in body.decode() and "charset=utf-8" in h["Content-Type"]
    st = json.loads(get(base + "/api/state")[2])
    assert st["asr"]["status"] == "ready" and len(st["tasks"]) == 4
    assert any(c["minor_name"] == "要確認" for c in st["categories"])


def test_path_traversal_blocked(server):
    base, *_ = server
    with pytest.raises(urllib.error.HTTPError) as e:
        get(base + "/../config/settings.json")
    assert e.value.code == 404


def test_audio_flow(server):
    base, app, rec = server
    post(base + "/api/text", {"text": "A作業開始"})
    r = post(base + "/api/audio", data=tone(), headers={"X-Sample-Rate": "48000"})
    assert r["event"] == "PAUSE" and r["text"] == "クレーン待ちで作業中断"
    assert r["audio_sec"] == 1.0
    rec.next_text = "クレーン空いたので作業再開"
    r = post(base + "/api/audio", data=tone(), headers={"X-Sample-Rate": "48000"})
    assert r["event"] == "RESUME" and r["closed_rows"][0]["minor_name"] == "クレーン待ち"
    code, h, body = get(base + "/api/download")
    assert code == 200 and "クレーン待ち" in body.decode("utf-8-sig")


def test_audio_too_quiet_or_short(server):
    base, *_ = server
    r = post(base + "/api/audio", data=tone(amp=0.0001), headers={"X-Sample-Rate": "48000"})
    assert not r["ok"] and "小さすぎ" in r["message"]
    r = post(base + "/api/audio", data=tone(sec=0.1), headers={"X-Sample-Rate": "48000"})
    assert not r["ok"] and "短すぎ" in r["message"]


def test_noise_single_char_rejected(server):
    base, app, rec = server
    rec.next_text = "え"   # 無音・雑音で出やすい認識結果
    r = post(base + "/api/audio", data=tone(), headers={"X-Sample-Rate": "48000"})
    assert not r["ok"] and "聞き取れません" in r["message"]


def test_bad_sample_rate(server):
    base, *_ = server
    with pytest.raises(urllib.error.HTTPError) as e:
        post(base + "/api/audio", data=tone(), headers={"X-Sample-Rate": "0"})
    assert e.value.code == 400


def test_buttons_correct_undo_worker(server):
    base, app, rec = server
    assert post(base + "/api/worker", {"name": "テスト太郎"})["ok"]
    assert post(base + "/api/action", {"event": "START", "task": "B"})["ok"]
    assert post(base + "/api/action", {"event": "PAUSE", "category": "05-02-0A"})["ok"]
    r = post(base + "/api/action", {"event": "RESUME"})
    assert r["ok"]
    st = json.loads(get(base + "/api/state")[2])
    rid = st["rows"][-1]["id"]
    assert st["rows"][-1]["worker"] == "テスト太郎"
    assert post(base + "/api/correct", {"id": rid, "key": "05-02-0B"})["ok"]
    st = json.loads(get(base + "/api/state")[2])
    assert st["rows"][-1]["minor_name"] == "エラー・アラーム"
    assert post(base + "/api/undo", {})["ok"]
    st = json.loads(get(base + "/api/state")[2])
    assert st["rows"][-1]["minor_name"] == "設備故障"
    assert not post(base + "/api/action", {"event": "BAD"})["ok"]
    assert not post(base + "/api/correct", {"id": rid, "key": "zz"})["ok"]


def test_asr_not_ready(server):
    base, app, rec = server
    rec.status = "loading"
    r = post(base + "/api/audio", data=tone(), headers={"X-Sample-Rate": "48000"})
    assert not r["ok"] and "準備中" in r["message"]
