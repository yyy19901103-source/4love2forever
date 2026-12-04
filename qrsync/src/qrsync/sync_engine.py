"""差分検出と反映（Excel への具体的な操作は SheetAdapter に委譲）。

- poll_once(): 定期読取で変化した行だけ更新（M2, M3）
- full_sync(): 全行照合。画像の代替テキストのハッシュと比較し、不一致だけ作り直す（M5, M7）
- delete_all(): ツールが作った QR とエラーメモだけ削除（M4）

テストでは FakeSheet、本番では excel_com.ComSheet を渡す。
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from . import qrgen
from .log import value_for_log

ALT_PREFIX = "QRSync|"
NOTE_MARKER = "[QRSync]"


@dataclass
class ShapeInfo:
    handle: Any       # COM の Shape オブジェクト（テストでは id）
    name: str
    alt: str
    row: int          # 実際に置かれている行（TopLeftCell.Row）


class SheetAdapter(Protocol):
    sheet_name: str

    def read_rows(self, columns: list[str], start_row: int) -> dict[int, tuple]: ...
    def is_protected(self) -> bool: ...
    def shape_count(self) -> int: ...
    def list_tool_shapes(self, name_prefix: str) -> list[ShapeInfo]: ...
    def get_shape(self, name: str) -> ShapeInfo | None: ...
    def delete_shape(self, handle: Any) -> None: ...
    def rename_shape(self, handle: Any, name: str) -> None: ...
    def add_qr(self, row: int, column: str, png: bytes, name: str, alt: str,
               size_pt: float, margin_pt: float, auto_row_height: bool) -> Any: ...
    def set_note(self, row: int, column: str, text: str) -> None: ...
    def clear_note(self, row: int, column: str, marker: str) -> None: ...
    def list_note_rows(self, column: str, marker: str) -> set[int]: ...
    def begin_update(self) -> None: ...
    def end_update(self) -> None: ...


class SheetProtectedError(RuntimeError):
    pass


@dataclass
class SyncResult:
    mode: str = "poll"
    created: int = 0
    deleted: int = 0
    renamed: int = 0
    kept: int = 0
    errors: int = 0
    skipped_protected: bool = False
    escalated: str = ""          # poll から full に切り替えた理由
    elapsed_sec: float = 0.0
    error_rows: list[int] = field(default_factory=list)

    @property
    def changed(self) -> int:
        return self.created + self.deleted + self.renamed


@dataclass
class _Want:
    text: str
    hash: str


class SyncEngine:
    def __init__(self, sheet: SheetAdapter, cfg: dict, logger: logging.Logger | None = None):
        self.sheet = sheet
        self.cfg = cfg
        self.log = logger or logging.getLogger("qrsync")
        self.col = cfg["target_column"]
        self.prefix = f"QRSync_{sheet.sheet_name}_{self.col}"
        # 行 -> 現在シート上に反映済みの状態（hash、エラー時は "ERR:"+hash）
        self.known: dict[int, str] = {}
        self._expected_shape_count: int | None = None
        self._initialized = False
        self._protect_warned = False

    # ---------- 共通 ----------
    def shape_name(self, row: int) -> str:
        return f"{self.prefix}{row}"

    @staticmethod
    def alt_text(h: str) -> str:
        return ALT_PREFIX + h

    def size_pt(self) -> float:
        return float(self.cfg["qr"]["size_mm"]) * qrgen.MM_TO_PT

    def _desired(self) -> dict[int, _Want]:
        rows = self.sheet.read_rows(self.cfg["source_columns"], self.cfg["start_row"])
        out: dict[int, _Want] = {}
        for r, vals in rows.items():
            text = qrgen.join_values(vals, self.cfg["join_separator"], self.cfg["strip_whitespace"])
            if text != "":
                out[r] = _Want(text, qrgen.content_hash(text, self.cfg["qr"]))
        return out

    def _check_protect(self, result: SyncResult) -> bool:
        if self.sheet.is_protected():
            result.skipped_protected = True
            if not self._protect_warned:
                self.log.warning("シートが保護されているため L列を変更しません（M11）")
                self._protect_warned = True
            return True
        self._protect_warned = False
        return False

    def _create(self, row: int, want: _Want, result: SyncResult, old: str | None) -> None:
        """QR を作って貼る。作れない値はセルにメモを付ける。"""
        try:
            png = qrgen.make_qr_png(want.text, self.cfg["qr"])
        except qrgen.QRTooLongError as e:
            self.sheet.set_note(row, self.col, f"{NOTE_MARKER} QRを作成できません: {e}")
            self.known[row] = "ERR:" + want.hash
            result.errors += 1
            result.error_rows.append(row)
            self.log.error(
                f"row={row}\t{old or '-'} -> {want.hash}\tERROR\t{e}{value_for_log(want.text, self.cfg)}"
            )
            return
        self.sheet.clear_note(row, self.col, NOTE_MARKER)
        try:
            self.sheet.add_qr(row, self.col, png, self.shape_name(row), self.alt_text(want.hash),
                              self.size_pt(), float(self.cfg["margin_pt"]), bool(self.cfg["auto_row_height"]))
        except Exception as e:
            if type(e).__name__ in ("ExcelBusyError", "ExcelDisconnectedError"):
                raise  # 監視ループ側で待機・停止を判断する
            # 1行の失敗で全体を止めない。known に入れないので次の周期で再試行される
            self.known.pop(row, None)
            result.errors += 1
            result.error_rows.append(row)
            self.log.error(f"row={row}\t{old or '-'} -> {want.hash}\tPASTE_FAILED\t{e!r}")
            return
        self.known[row] = want.hash
        result.created += 1
        self.log.info(f"row={row}\t{old or '-'} -> {want.hash}\tOK{value_for_log(want.text, self.cfg)}")

    # ---------- 全行照合 ----------
    def full_sync(self, reason: str = "") -> SyncResult:
        t0 = time.perf_counter()
        result = SyncResult(mode="full", escalated=reason)
        if self._check_protect(result):
            return result
        desired = self._desired()
        shapes = self.sheet.list_tool_shapes(self.prefix)
        by_row: dict[int, list[ShapeInfo]] = {}
        for s in shapes:
            by_row.setdefault(s.row, []).append(s)

        to_delete: list[ShapeInfo] = []
        to_rename: list[tuple[ShapeInfo, int]] = []
        to_create: list[int] = []
        new_known: dict[int, str] = {}
        for row in sorted(set(desired) | set(by_row)):
            want = desired.get(row)
            existing = by_row.get(row, [])
            keep = None
            if want:
                alt = self.alt_text(want.hash)
                keep = next((s for s in existing if s.alt == alt), None)
            to_delete.extend(s for s in existing if s is not keep)
            if want and keep:
                new_known[row] = want.hash
                if keep.name != self.shape_name(row):
                    to_rename.append((keep, row))
                else:
                    result.kept += 1
            elif want:
                to_create.append(row)

        note_rows = self.sheet.list_note_rows(self.col, NOTE_MARKER)
        self.sheet.begin_update()
        try:
            for s in to_delete:
                self.sheet.delete_shape(s.handle)
                result.deleted += 1
                self.log.info(f"row={s.row}\t{s.alt.removeprefix(ALT_PREFIX) or '-'} -> -\tDELETED")
            # 名前の一時的な重複を避けるため2段階で改名
            for s, _row in to_rename:
                self.sheet.rename_shape(s.handle, f"{s.name}__tmp")
            for s, row in to_rename:
                self.sheet.rename_shape(s.handle, self.shape_name(row))
                result.renamed += 1
            self.known = new_known
            for row in to_create:
                self._create(row, desired[row], result, None)
            # 今回エラーでない行に残っているツールのメモを消す
            for row in note_rows - set(result.error_rows):
                self.sheet.clear_note(row, self.col, NOTE_MARKER)
        finally:
            self.sheet.end_update()
        self._expected_shape_count = self.sheet.shape_count()
        self._initialized = True
        result.elapsed_sec = time.perf_counter() - t0
        self.log.info(
            f"全行照合 完了 reason={reason or '-'} 作成={result.created} 削除={result.deleted} "
            f"改名={result.renamed} 維持={result.kept} エラー={result.errors} {result.elapsed_sec:.2f}s"
        )
        return result

    # ---------- 定期読取（差分のみ） ----------
    def poll_once(self) -> SyncResult:
        if not self._initialized:
            return self.full_sync("起動時照合")
        t0 = time.perf_counter()
        result = SyncResult(mode="poll")
        desired = self._desired()
        changed = []
        for row in set(desired) | set(self.known):
            want = desired.get(row)
            cur = self.known.get(row)
            want_h = want.hash if want else None
            if cur is not None and cur.startswith("ERR:"):
                cur = cur[4:]
            if want_h != cur:
                changed.append(row)

        # ユーザーが図形を追加・削除した／行削除で画像が消えた → 全行照合
        if self.sheet.shape_count() != self._expected_shape_count:
            return self.full_sync("図形数の変化")
        if not changed:
            return result
        if self._check_protect(result):
            return result

        changed.sort()
        # 行の挿入・並べ替えの検知：画像が名前と違う行にあれば全行照合（M7）
        lookups: dict[int, ShapeInfo | None] = {}
        for row in changed:
            s = self.sheet.get_shape(self.shape_name(row))
            if s is not None and s.row != row:
                return self.full_sync(f"行構造の変化（{s.name} が {s.row} 行目）")
            lookups[row] = s

        self.sheet.begin_update()
        try:
            for row in changed:
                want = desired.get(row)
                old = self.known.get(row)
                s = lookups[row]
                if s is not None:
                    self.sheet.delete_shape(s.handle)
                    result.deleted += 1
                if want:
                    self._create(row, want, result, old)
                else:
                    self.sheet.clear_note(row, self.col, NOTE_MARKER)
                    self.known.pop(row, None)
                    self.log.info(f"row={row}\t{old or '-'} -> -\tDELETED")
        finally:
            self.sheet.end_update()
        self._expected_shape_count = self.sheet.shape_count()
        result.elapsed_sec = time.perf_counter() - t0
        return result

    # ---------- 全削除 ----------
    def delete_all(self) -> SyncResult:
        result = SyncResult(mode="delete_all")
        if self._check_protect(result):
            return result
        shapes = self.sheet.list_tool_shapes(self.prefix)
        notes = self.sheet.list_note_rows(self.col, NOTE_MARKER)
        self.sheet.begin_update()
        try:
            for s in shapes:
                self.sheet.delete_shape(s.handle)
                result.deleted += 1
            for row in notes:
                self.sheet.clear_note(row, self.col, NOTE_MARKER)
        finally:
            self.sheet.end_update()
        self.known.clear()
        self._initialized = False  # 次の poll で全行照合から再開
        self._expected_shape_count = self.sheet.shape_count()
        self.log.info(f"QR全削除 削除={result.deleted}")
        return result
