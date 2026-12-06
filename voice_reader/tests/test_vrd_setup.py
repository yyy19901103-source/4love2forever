"""tools/setup_engine.py のブラウザ方式（ダウンロードフォルダからの自動回収）のテスト。ネット接続は使わない。"""
import importlib.util
import os
import threading
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "tools", "setup_engine.py")


@pytest.fixture
def se(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("vrd_setup_engine_t", SRC)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "DOWNLOADS", str(tmp_path / "downloads"))
    monkeypatch.setattr(m, "ENGINE", str(tmp_path / "engine"))
    watch = tmp_path / "UserDownloads"
    watch.mkdir()
    monkeypatch.setenv("VRD_WATCH_DIR", str(watch))
    monkeypatch.setenv("VRD_NO_OPEN", "1")
    m._watch = str(watch)
    return m


def put(d, name, size):
    with open(os.path.join(d, name), "wb") as f:
        f.write(b"x" * size)


NEED = [("README.txt", "https://example.invalid/README.txt", 10),
        ("3.vvm", "https://example.invalid/3.vvm", 20),
        ("open_jtalk_dic_utf_8-1.11.tar.gz", "https://example.invalid/d.tar.gz", 30)]


def test_collect_accepts_browser_duplicate_names_and_checks_size(se):
    put(se._watch, "README (1).txt", 10)          # ブラウザの重複番号付き → 回収
    put(se._watch, "3.vvm", 19)                    # 大きさ違い（途中）→ 回収しない
    put(se._watch, "3.vvm.crdownload", 20)         # ダウンロード中の一時ファイル → 回収しない
    put(se._watch, "open_jtalk_dic_utf_8-1.11(2).tar.gz", 30)
    rest = se.collect(NEED, [se._watch])
    assert [r[0] for r in rest] == ["3.vvm"]
    assert os.path.getsize(os.path.join(se.DOWNLOADS, "README.txt")) == 10
    assert os.path.exists(os.path.join(se.DOWNLOADS, "open_jtalk_dic_utf_8-1.11.tar.gz"))
    assert not os.path.exists(os.path.join(se._watch, "README (1).txt"))
    assert os.path.exists(os.path.join(se._watch, "3.vvm"))  # 違うファイルは触らない


def test_variants_do_not_match_other_files(se):
    pat = se._variants("1.vvm")
    assert pat.match("1.vvm") and pat.match("1 (3).vvm") and pat.match("1(2).VVM")
    assert not pat.match("11.vvm") and not pat.match("1.vvm.crdownload") and not pat.match("21.vvm")


def test_browser_mode_waits_and_collects(se):
    def later():
        for name, _, size in NEED:
            time.sleep(0.15)
            put(se._watch, name, size)

    t = threading.Thread(target=later)
    t.start()
    ok = se.browser_mode(NEED, poll=0.05, timeout=10)
    t.join()
    assert ok
    page = os.path.join(se.DOWNLOADS, "download_links.html")
    text = open(page, encoding="utf-8").read()
    for name, url, _ in NEED:
        assert name in text and url in text
    for name, _, size in NEED:
        assert os.path.getsize(os.path.join(se.DOWNLOADS, name)) == size


def test_browser_mode_timeout_returns_false(se):
    assert se.browser_mode(NEED, poll=0.05, timeout=0.2) is False


def test_acquire_falls_back_to_browser_when_offline(se, monkeypatch):
    monkeypatch.setattr(se, "can_reach", lambda url, timeout=10: False)
    called = {}

    def fake_browser(rest):
        called["n"] = [r[0] for r in rest]
        return True

    monkeypatch.setattr(se, "browser_mode", fake_browser)
    put(se._watch, "TERMS.txt", 5)  # 無関係のファイル
    assert se.acquire(NEED) is True
    assert called["n"] == [n for n, _, _ in NEED]


def test_needed_files_skips_installed_and_placed(se, monkeypatch):
    monkeypatch.setattr(se, "wheel_installed", lambda: True)
    vdir = os.path.join(se.ENGINE, "vvms")
    os.makedirs(vdir)
    for doc, size in se.VVM_DOCS.items():
        put(vdir, doc, size)
    os.makedirs(se.DOWNLOADS)
    names = ["0", "1", "2"]
    with open(os.path.join(vdir, "0.vvm"), "wb") as f:   # 配置済み（大きさ一致）
        f.truncate(se.VVM_SIZES["0"])
    with open(os.path.join(se.DOWNLOADS, "1.vvm"), "wb") as f:  # downloads に置いてある
        f.truncate(se.VVM_SIZES["1"])
    need = [n for n, _, _ in se.needed_files(names)]
    assert need == [se.ORT, se.DICT_TGZ, "2.vvm"]


def test_install_models_moves_from_downloads(se):
    os.makedirs(se.DOWNLOADS)
    for doc, size in se.VVM_DOCS.items():
        put(se.DOWNLOADS, doc, size)
    with open(os.path.join(se.DOWNLOADS, "5.vvm"), "wb") as f:
        f.truncate(se.VVM_SIZES["5"])
    se.install_models(["5"])
    vdir = os.path.join(se.ENGINE, "vvms")
    assert sorted(os.listdir(vdir)) == ["5.vvm", "README.txt", "TERMS.txt"]
    with pytest.raises(RuntimeError):
        se.install_models(["6"])
