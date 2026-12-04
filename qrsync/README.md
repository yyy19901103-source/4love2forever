# QRSync（開発者向け）

Excel のセル値（既定 C列）から QR コードを作り、同じ行の L列に自動で貼る Windows 用オフラインツール。
仕様：「Excel QR自動生成ツール QRSync 要求仕様・設計書 v1.0（2026-12-04）」。利用者向けは `README_利用者向け.md`。

## 構成

```
qrsync/
├─ src/qrsync/
│   ├─ __main__.py     起動入口（引数なし=GUI、--batch=一括モード）
│   ├─ config.py       config.json 読込・既定値・検証
│   ├─ qrgen.py        QR 生成（純粋関数・Excel 非依存）
│   ├─ excel_com.py    COM 操作（接続・一括読取・貼付・削除・メモ・一括モード）
│   ├─ sync_engine.py  差分検出と反映（SheetAdapter 経由。Excel 非依存でテスト可能）
│   ├─ monitor.py      監視スレッド（COM はこのスレッド内のみ）※設計書の構成に追加
│   ├─ gui.py          tkinter 画面
│   └─ log.py          日別ログ
├─ tests/              pytest（Linux/Windows どちらでも実行可。Excel 不要）
│   └─ fake_sheet.py   行挿入・削除・並べ替え・保護を再現する Excel 模擬
├─ tools/
│   ├─ acceptance_com.py  実 Excel での受入テスト（Windows で実行）
│   └─ collect_licenses.py THIRD_PARTY_LICENSES.txt 生成（ビルド時）
├─ run_qrsync.py       PyInstaller 用入口
├─ config.json / build.bat / qrsync.spec
└─ requirements.txt / requirements-dev.txt
```

## 開発・テスト

```bat
py -3 -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
python -m pytest -q tests
python -m qrsync            :: ソースから GUI 起動（src を PYTHONPATH に入れるか、cd src で実行）
python tools\acceptance_com.py   :: 実 Excel で T1〜T5, T7, T9, T10, M11 を自動確認
```

## ビルド（P5）

`build.bat` を実行 → `dist\qrsync\` フォルダ一式が配布物（onedir・UPX 無効・コンソールなし）。
`config.json`・利用者マニュアル・`THIRD_PARTY_LICENSES.txt`・`logs\` を同梱する。

## 設計上の要点

| 項目 | 実装 |
|---|---|
| 変化検知（M3） | イベントではなく `Range.Value2` の列一括読取を `poll_interval_sec` ごとに実行し、行ごとのハッシュをメモリと比較 |
| 画像の識別（M4） | 名前 `QRSync_<シート>_<列><行>`。この接頭辞＋行番号の図形だけを操作 |
| 再起動後の照合（M5, T7） | 代替テキスト `QRSync|<SHA-256先頭16桁>`。ハッシュには QR 設定（誤り訂正・文字コード・サイズ等）も含めるので、設定変更時は自動で作り直す |
| 行の挿入・削除・並べ替え（M6, M7） | Placement=xlMoveAndSize で追従。差分処理時に「名前の行番号 ≠ 実際の行（TopLeftCell.Row）」または図形数の想定外の変化を検知したら全行照合に切り替え、ハッシュ一致の画像は改名だけで再利用 |
| Excel 入力中（M9, T6） | COM の `RPC_E_CALL_REJECTED` 等を `com_call` で再試行。それでも拒否なら今回の周期を飛ばして次周期で再試行（落ちない） |
| エラー表示 | QR 容量超過・文字コード不可は L列セルに `[QRSync]` で始まるメモ。利用者のメモは上書きしない |
| 通信なし（M8） | ネットワーク系モジュールを import しないことを `tests/test_no_network.py` で静的検査 |

## 要件の実装状況

| 要件 | 状況 | 確認方法 |
|---|---|---|
| M1〜M7, M11 | 実装済み | `tests/test_sync_engine.py`（模擬シート）／`tools/acceptance_com.py`（実 Excel・未実行） |
| M8 | 実装済み | `tests/test_no_network.py`＋導入先でリソースモニター確認（設計書 §9-3） |
| M9, M10 | 実装済み | 実 Excel での手動確認が必要（T6） |
| M12 | 実装済み | `tests/test_log.py` |
| S1 複数列結合 | 実装済み | `test_S1_multi_column_join` |
| S2 QR 下に値を表示 | **未実装**（画像に文字を描くには Pillow＋日本語フォント同梱が必要。要否確認後に対応） | - |
| S3 デコード自己検証 | 開発時テストで実施（zxing-cpp。EXE には含めない） | `test_decode_roundtrip` |
| S4 タスクトレイ常駐 | 未実装（初版は通常ウィンドウ） | - |

## 手動で確認する受入テスト

- **T6**：監視中に C列のセルをダブルクリックして編集状態のまま 10 秒放置 → 画面に「Excel 入力中のため待機」が出てもツールが落ちない → Enter で確定後 3 秒以内に L列が更新される。
- **T8**：LAN ケーブルを抜き無線 OFF の状態で起動〜監視〜全再生成〜一括モードまで実行。あわせて、ネットワーク接続中にリソースモニター（`resmon`）の「ネットワーク」タブで `qrsync.exe` の通信が 0 であることを確認。
- **M10**：監視中にブックを閉じる → 「停止: ブックが閉じられました」→ 開き直して「監視開始」で復帰。
- 実機スキャナで、英数字・日本語（`utf-8` と `shift_jis`）の読取を確認（Q4）。
