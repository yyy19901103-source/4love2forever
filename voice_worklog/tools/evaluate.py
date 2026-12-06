"""精度評価ツール（音声認識の文字誤り率 CER と、区分判定の正解率）。

使い方:
    python tools/evaluate.py eval/eval_list.csv
    python tools/evaluate.py eval/eval_list.csv --no-asr     … 音声を使わず「正解文」で区分判定だけ評価

eval_list.csv の列（UTF-8 / Shift_JIS どちらでも可）:
    音声ファイル, 正解文, 正解イベント, 正解区分コード, 正解作業コード
    - 音声ファイル: eval_list.csv から見た相対パス（16bit PCM の wav）。空なら正解文で判定のみ
    - 正解イベント: 開始 / 中断 / 再開 / 終了（空なら評価しない）
    - 正解区分コード: 例 05-01-0A（空なら評価しない）
    - 正解作業コード: 例 A（空なら評価しない）
結果は eval_list と同じフォルダに eval_result_YYYYMMDD_HHMMSS.csv で出力。
"""

from __future__ import annotations

import argparse
import csv
import io
import os
import sys
import time
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vwl.classifier import Classifier, normalize  # noqa: E402
from vwl.reading import to_reading  # noqa: E402
from vwl.config import EVENT_TYPES, fix_code, load_config, read_text_any  # noqa: E402


def edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        prev = cur
    return prev[-1]


def read_wav(path: str):
    import numpy as np

    with wave.open(path, "rb") as w:
        ch, sw, sr, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        raw = w.readframes(n)
    if sw != 2:
        raise ValueError(f"{path}: 16bit PCM の wav にしてください（現在 {sw * 8}bit）")
    x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return x, sr


def code_key(s: str) -> str:
    parts = [fix_code(p) for p in s.replace("/", "-").split("-") if p.strip()]
    return "-".join(parts)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("eval_csv")
    ap.add_argument("--no-asr", action="store_true")
    ap.add_argument("--out-dir", default=None, help="結果CSVの出力先（省略時は eval_list と同じフォルダ）")
    args = ap.parse_args(argv)

    cfg = load_config()
    clf = Classifier(cfg)
    rec = None
    base = os.path.dirname(os.path.abspath(args.eval_csv))
    rows = list(csv.DictReader(io.StringIO(read_text_any(args.eval_csv))))
    rows = [{(k or "").strip(): (v or "").strip() for k, v in r.items()} for r in rows]
    need_asr = not args.no_asr and any(r.get("音声ファイル") for r in rows)
    if need_asr:
        from vwl.asr import Recognizer

        import tempfile

        rec = Recognizer(cfg.settings, clf.hotwords(), tempfile.mkdtemp(prefix="vwl_eval_"))
        rec.start()
        if not rec.wait_ready(600):
            raise SystemExit(f"音声認識を起動できません: {rec.error}")

    out, tot_err, tot_len, asr_time, audio_time = [], 0, 0, 0.0, 0.0
    r_err, r_len = 0, 0
    min_conf = float(cfg.settings["min_confidence"])
    cat_stat = {"正解": 0, "正解(要確認)": 0, "誤り(要確認で検出)": 0, "誤り(見逃し)": 0}
    hit = {"event": [0, 0], "category": [0, 0], "task": [0, 0]}
    for r in rows:
        ref = r.get("正解文", "")
        hyp = ref
        cer = ""
        wav = r.get("音声ファイル", "")
        if wav and rec is not None:
            x, sr = read_wav(os.path.join(base, wav))
            t0 = time.time()
            hyp = rec.recognize(x, sr)
            asr_time += time.time() - t0
            audio_time += len(x) / sr
            if ref:
                rn, hn = normalize(ref), normalize(hyp)
                e = edit_distance(rn, hn)
                tot_err += e
                tot_len += len(rn)
                cer = f"{e / max(1, len(rn)):.3f}"
                rr, hr = to_reading(ref).replace("|", ""), to_reading(hyp).replace("|", "")
                r_err += edit_distance(rr, hr)
                r_len += len(rr)
        c = clf.classify(hyp)
        res = {"音声ファイル": wav, "正解文": ref, "認識文": hyp, "CER": cer,
               "判定イベント": c.event, "判定区分": c.category.key if c.category else "",
               "信頼度": f"{c.category_confidence:.2f}", "判定作業": c.task.code if c.task else ""}
        exp_ev = EVENT_TYPES.get(r.get("正解イベント", ""), "")
        if exp_ev:
            ok = c.event == exp_ev
            hit["event"][0] += ok
            hit["event"][1] += 1
            res["イベント正誤"] = "○" if ok else "×"
        exp_cat = code_key(r.get("正解区分コード", ""))
        if exp_cat:
            ok = (c.category.key if c.category else "") == exp_cat
            hit["category"][0] += ok
            hit["category"][1] += 1
            res["区分正誤"] = "○" if ok else "×"
            review = c.category is None or c.category_fuzzy or c.category_confidence < min_conf
            kind = ("正解(要確認)" if review else "正解") if ok else ("誤り(要確認で検出)" if review else "誤り(見逃し)")
            cat_stat[kind] += 1
            res["区分結果"] = kind
        exp_task = fix_code(r.get("正解作業コード", "")) if r.get("正解作業コード") else ""
        if exp_task:
            ok = (c.task.code if c.task else "") == exp_task
            hit["task"][0] += ok
            hit["task"][1] += 1
            res["作業正誤"] = "○" if ok else "×"
        out.append(res)

    stamp = time.strftime("%Y%m%d_%H%M%S")
    out_dir = args.out_dir or base
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"eval_result_{stamp}.csv")
    cols = ["音声ファイル", "正解文", "認識文", "CER", "判定イベント", "イベント正誤", "判定区分", "信頼度", "区分正誤",
            "区分結果", "判定作業", "作業正誤"]
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(out)

    print(f"評価件数: {len(rows)}")
    if tot_len:
        print(f"文字誤り率 CER = 誤り {tot_err} / 正解文字数 {tot_len} = {tot_err / tot_len:.3f}")
        if r_len:
            print(f"読みの文字誤り率 = 誤り {r_err} / {r_len} = {r_err / r_len:.3f}（漢字/かなの表記違いを除いた実質の誤り）")
        print(f"認識速度: 音声 {audio_time:.1f}秒 を {asr_time:.2f}秒で処理（実時間比 {asr_time / max(audio_time, 1e-6):.3f}）")
    for k, jp in (("event", "イベント"), ("category", "区分"), ("task", "作業")):
        ok, n = hit[k]
        if n:
            print(f"{jp}正解率 = {ok} / {n} = {ok / n:.3f}")
    if hit["category"][1]:
        print("区分の内訳: " + " / ".join(f"{k} {v}" for k, v in cat_stat.items()))
        print("  ※「誤り(見逃し)」= 要確認にならずに誤った区分で記録される件数。0 が目標。")
    print(f"詳細: {out_path}")
    return hit, (tot_err, tot_len), cat_stat


if __name__ == "__main__":
    main()
