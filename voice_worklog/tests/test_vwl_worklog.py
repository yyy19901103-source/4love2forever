import csv
import os

import pytest

from vwl.classifier import Classifier
from vwl.worklog import WorkLog


@pytest.fixture
def env(cfg, tmp_path, clock):
    clf = Classifier(cfg)
    wl = WorkLog(cfg, str(tmp_path / "out"), clock=clock)
    wl.set_worker("中西")

    def say(text, minutes_later=0):
        clock.advance(minutes_later)
        return wl.apply(clf.classify(text))

    return wl, say, clock, tmp_path / "out"


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def test_example_from_request(env):
    """依頼文の例: 10:00「クレーン待ちで作業中断」10:30「クレーン空いたので作業再開」→ 30分"""
    wl, say, clock, out = env
    assert say("A作業開始")["event"] == "START"                      # 9:00
    r = say("クレーン待ちで作業中断", 60)                            # 10:00
    assert r["event"] == "PAUSE" and wl.state["mode"] == "loss"
    r = say("クレーン空いたので作業再開", 30)                         # 10:30
    assert r["event"] == "RESUME" and wl.state["mode"] == "work"
    say("作業終了", 90)                                              # 12:00
    rows = read_csv(out / "worklog_20261204.csv")
    assert [x["時間_分"] for x in rows] == ["60", "30", "90"]
    loss = rows[1]
    assert loss["区分パス"] == "A作業（ロータ組立）/05.ロス時間/01：待ち時間/0A：クレーン待ち/30分"
    assert (loss["大区分コード"], loss["中区分コード"], loss["小区分コード"]) == ("05", "01", "0A")
    assert loss["開始時刻"] == "2026-12-04 10:00:00" and loss["終了時刻"] == "2026-12-04 10:30:00"
    assert loss["作業者"] == "中西" and loss["要確認"] == ""
    assert rows[0]["小区分名"] == "作業" and rows[2]["小区分名"] == "作業"
    assert wl.state["mode"] == "idle"
    # 判定ログも残る
    ev = read_csv(out / "events_20261204.csv")
    assert len(ev) == 4 and ev[1]["判定イベント"] == "中断"


def test_pause_without_reason_filled_on_resume(env):
    wl, say, clock, out = env
    say("A作業開始")
    r = say("ちょっと中断します", 10)
    assert wl.state["open"]["category"]["minor_name"] == "要確認"
    assert wl.state["open"]["needs_review"]
    say("クレーン空いたので再開", 15)
    row = wl.rows[-1]
    assert row["小区分名" if False else "minor_name"] == "クレーン待ち"
    assert row["minutes"] == "15"


def test_unclassified_stays_review(env):
    wl, say, clock, out = env
    say("A作業開始")
    say("中断", 5)
    say("再開", 5)
    assert wl.rows[-1]["minor_name"] == "要確認" and wl.rows[-1]["needs_review"] == "1"


def test_wait_finished_means_resume(env):
    wl, say, clock, out = env
    say("A作業開始")
    say("部品待ち", 5)
    r = say("部品待ちが終わった", 20)
    assert r["event"] == "RESUME" and wl.state["mode"] == "work"
    assert wl.rows[-1]["minor_name"] == "部品待ち" and wl.rows[-1]["minutes"] == "20"


def test_switch_reason_while_paused(env):
    wl, say, clock, out = env
    say("A作業開始")
    say("クレーン待ち", 5)
    say("指示待ちで中断", 10)
    assert wl.rows[-1]["minor_name"] == "クレーン待ち"
    assert wl.state["open"]["category"]["minor_name"] == "指示待ち"


def test_task_switch_by_voice(env):
    wl, say, clock, out = env
    say("A作業開始")
    say("ビー作業開始", 30)
    assert wl.rows[-1]["task_code"] == "A" and wl.state["task"]["code"] == "B"


def test_start_without_task(env):
    wl, say, clock, out = env
    r = say("開始します")
    assert not r["ok"] and wl.state["mode"] == "idle"


def test_unknown_does_not_change_state(env):
    wl, say, clock, out = env
    say("A作業開始")
    r = say("今日はいい天気", 1)
    assert not r["ok"] and wl.state["mode"] == "work"


def test_undo(env):
    wl, say, clock, out = env
    say("A作業開始")
    say("クレーン待ち", 10)
    assert len(wl.rows) == 1
    wl.undo()
    assert len(wl.rows) == 0 and wl.state["mode"] == "work"
    assert read_csv(out / "worklog_20261204.csv") == []


def test_correct_row_and_open(env, cfg):
    wl, say, clock, out = env
    say("A作業開始")
    say("クレーン待ち", 10)
    say("再開", 5)
    rid = wl.rows[1]["id"]
    res = wl.correct(rid, cfg.category_by_key("05-01-0B"))
    assert res["ok"]
    row = read_csv(out / "worklog_20261204.csv")[1]
    assert row["小区分名"] == "部品待ち" and row["修正済"] == "1"
    assert row["区分パス"].endswith("0B：部品待ち/5分")
    say("中断", 1)
    assert wl.correct("open", cfg.category_by_key("05-04-0A"))["ok"]
    say("再開", 2)
    assert wl.rows[-1]["minor_name"] == "呼び出し・打合せ" and wl.rows[-1]["corrected"] == "1"


def test_restart_keeps_state(env, cfg, clock):
    wl, say, clock, out = env
    say("A作業開始")
    say("クレーン待ち", 10)
    wl2 = WorkLog(cfg, str(out), clock=clock)
    assert wl2.state["mode"] == "loss" and len(wl2.rows) == 1
    clf = Classifier(cfg)
    clock.advance(7)
    wl2.apply(clf.classify("再開"))
    assert wl2.rows[-1]["minutes"] == "7" and wl2.rows[-1]["id"] == "2"


def test_excel_lock_is_retried(env, monkeypatch):
    wl, say, clock, out = env
    say("A作業開始")
    real = os.replace

    def locked(src, dst):
        if str(dst).endswith(".csv"):
            raise PermissionError("locked")
        return real(src, dst)

    monkeypatch.setattr(os, "replace", locked)
    say("クレーン待ち", 10)
    assert wl.pending_write and "Excel" in wl.last_error
    monkeypatch.setattr(os, "replace", real)
    say("再開", 5)
    assert not wl.pending_write
    assert len(read_csv(out / "worklog_20261204.csv")) == 2


def test_midnight_rollover(env):
    wl, say, clock, out = env
    say("A作業開始")
    clock.advance(16 * 60)   # 翌 01:00
    say("作業終了")
    # 開始日のファイルに入る
    rows = read_csv(out / "worklog_20261204.csv")
    assert rows[-1]["時間_分"] == "960"
    assert wl.state["day"] == "20261205"


def test_button_style_forced(env, cfg):
    wl, say, clock, out = env
    from vwl.classifier import Classification

    blank = Classification("[ボタン]", "", "PAUSE", [], None, 0.0, [], False, None, [], [])
    wl.apply(blank, forced_event="START", forced_task=cfg.task_by_code("C"))
    clock.advance(3)
    wl.apply(blank, forced_event="PAUSE", forced_category=cfg.category_by_key("05-02-0A"))
    assert wl.state["open"]["category"]["minor_name"] == "設備故障"
    assert not wl.state["open"]["needs_review"]
