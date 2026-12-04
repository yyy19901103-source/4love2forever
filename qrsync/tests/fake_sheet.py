"""Excel のシートを模したテスト用アダプタ（行挿入・削除・並べ替え・保護・メモを再現）。"""
from __future__ import annotations

import itertools

from qrsync.config import column_to_index
from qrsync.sync_engine import ShapeInfo


class FakeShape:
    _ids = itertools.count(1)

    def __init__(self, name, alt, row, col, png=b"", user=False):
        self.id = next(self._ids)
        self.name, self.alt, self.row, self.col, self.png, self.user = name, alt, row, col, png, user


class FakeSheet:
    def __init__(self, name="Sheet1"):
        self.sheet_name = name
        self.cells: dict[tuple[int, int], object] = {}
        self.shapes: list[FakeShape] = []
        self.notes: dict[tuple[int, int], str] = {}
        self.protected = False
        self.row_height: dict[int, float] = {}
        self.calls = {"add": 0, "delete": 0, "rename": 0}
        self.updating = 0

    # --- テスト操作用 ---
    def set(self, ref: str, value):
        col = "".join(ch for ch in ref if ch.isalpha())
        row = int("".join(ch for ch in ref if ch.isdigit()))
        if value is None:
            self.cells.pop((row, column_to_index(col)), None)
        else:
            self.cells[(row, column_to_index(col))] = value

    def qr_shapes(self, col="L"):
        return [s for s in self.shapes if not s.user and s.col == column_to_index(col)]

    def shapes_at(self, row):
        return [s for s in self.shapes if s.row == row]

    def insert_row(self, at: int):
        self.cells = {((r + 1 if r >= at else r), c): v for (r, c), v in self.cells.items()}
        self.notes = {((r + 1 if r >= at else r), c): v for (r, c), v in self.notes.items()}
        for s in self.shapes:
            if s.row >= at:
                s.row += 1

    def delete_row(self, at: int):
        self.cells = {((r - 1 if r > at else r), c): v for (r, c), v in self.cells.items() if r != at}
        self.notes = {((r - 1 if r > at else r), c): v for (r, c), v in self.notes.items() if r != at}
        self.shapes = [s for s in self.shapes if s.row != at]  # MoveAndSize の画像は行と一緒に消える
        for s in self.shapes:
            if s.row > at:
                s.row -= 1

    def sort_rows(self, rows: list[int], new_order: list[int], move_shapes=True):
        """rows の各行を new_order（元の行番号の並び）に並べ替える。"""
        old_cells = dict(self.cells)
        mapping = {src: dst for dst, src in zip(rows, new_order)}
        for (r, c) in list(self.cells):
            if r in mapping:
                del self.cells[(r, c)]
        for (r, c), v in old_cells.items():
            if r in mapping:
                self.cells[(mapping[r], c)] = v
        if move_shapes:
            for s in self.shapes:
                if s.row in mapping:
                    s.row = mapping[s.row]

    # --- SheetAdapter ---
    def read_rows(self, columns, start_row):
        idx = [column_to_index(c) for c in columns]
        rows = [r for (r, c) in self.cells if c in idx]
        if not rows:
            return {}
        last = max(rows)
        return {r: tuple(self.cells.get((r, c)) for c in idx) for r in range(start_row, last + 1)}

    def is_protected(self):
        return self.protected

    def shape_count(self):
        return len(self.shapes)

    def _info(self, s):
        return ShapeInfo(handle=s, name=s.name, alt=s.alt, row=s.row)

    def list_tool_shapes(self, prefix):
        out = []
        for s in self.shapes:
            if s.name.startswith(prefix) and s.name[len(prefix):].split("__")[0].isdigit():
                out.append(self._info(s))
        return out

    def get_shape(self, name):
        for s in self.shapes:
            if s.name == name:
                return self._info(s)
        return None

    def delete_shape(self, handle):
        assert not handle.user, "利用者の図形を削除しようとした"
        self.shapes.remove(handle)
        self.calls["delete"] += 1

    def rename_shape(self, handle, name):
        assert not handle.user
        handle.name = name
        self.calls["rename"] += 1

    def add_qr(self, row, column, png, name, alt, size_pt, margin_pt, auto_row_height):
        assert not self.protected
        assert png.startswith(b"\x89PNG")
        if auto_row_height:
            self.row_height[row] = max(self.row_height.get(row, 18.75), size_pt + 2 * margin_pt)
        s = FakeShape(name, alt, row, column_to_index(column), png)
        self.shapes.append(s)
        self.calls["add"] += 1
        return s

    def set_note(self, row, column, text):
        key = (row, column_to_index(column))
        cur = self.notes.get(key)
        if cur is not None and not cur.startswith("[QRSync]"):
            return
        self.notes[key] = text

    def clear_note(self, row, column, marker):
        key = (row, column_to_index(column))
        if self.notes.get(key, "").startswith(marker):
            del self.notes[key]

    def list_note_rows(self, column, marker):
        c = column_to_index(column)
        return {r for (r, cc), t in self.notes.items() if cc == c and t.startswith(marker)}

    def begin_update(self):
        self.updating += 1

    def end_update(self):
        self.updating -= 1
