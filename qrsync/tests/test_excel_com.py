"""excel_com の Excel 非依存部分（再試行ロジック・読取の形の変換）を、pywin32 の模擬で確認する。
実 Excel での確認は tools/acceptance_com.py。"""
import sys
import types

import pytest


class _ComError(Exception):
    pass


@pytest.fixture(autouse=True)
def fake_pywintypes(monkeypatch):
    mod = types.ModuleType("pywintypes")
    mod.com_error = _ComError
    monkeypatch.setitem(sys.modules, "pywintypes", mod)


from qrsync import excel_com  # noqa: E402
from qrsync.config import DEFAULT_CONFIG, validate  # noqa: E402

CFG = validate(DEFAULT_CONFIG)


def test_retry_then_success():
    n = {"i": 0}

    def f():
        n["i"] += 1
        if n["i"] < 3:
            raise _ComError(excel_com.RPC_E_CALL_REJECTED, "rejected", None, None)
        return "ok"
    assert excel_com.com_call(f, retries=5, wait=0) == "ok"
    assert n["i"] == 3


def test_retry_exhausted_is_busy():
    def f():
        raise _ComError(excel_com.RPC_E_SERVERCALL_RETRYLATER, "busy", None, None)
    with pytest.raises(excel_com.ExcelBusyError):
        excel_com.com_call(f, retries=2, wait=0)


def test_disp_exception_scode_unwrapped():
    def f():
        raise _ComError(-2147352567, "exc", (0, "Excel", "x", None, 0, excel_com.VBA_E_IGNORE), None)
    with pytest.raises(excel_com.ExcelBusyError):
        excel_com.com_call(f, retries=1, wait=0)


def test_disconnected():
    def f():
        raise _ComError(-2147417848, "disconnected", None, None)
    with pytest.raises(excel_com.ExcelDisconnectedError):
        excel_com.com_call(f, retries=5, wait=0)


def test_other_error_propagates():
    def f():
        raise _ComError(-1, "other", None, None)
    with pytest.raises(_ComError):
        excel_com.com_call(f, retries=5, wait=0)


class _Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class _WS:
    """Range("C2:C4").Value2 → ((v,),(v,),(v,))、1セルならスカラー、を再現。"""
    def __init__(self, data, last):
        self.data, self.last = data, last
        self.Name = "Sheet1"
        self.Rows = _Obj(Count=1048576)

    def Cells(self, r, c):
        return _Obj(End=lambda d: _Obj(Row=self.last))

    def Range(self, ref):
        col = ref[0]
        a, b = ref.split(":")
        r1, r2 = int(a[1:]), int(b[1:])
        vals = [self.data.get(f"{col}{r}") for r in range(r1, r2 + 1)]
        return _Obj(Value2=vals[0] if r1 == r2 else tuple((v,) for v in vals))


def _sheet(ws):
    return excel_com.ComSheet(_Obj(), _Obj(Name="book.xlsx"), ws, CFG)


def test_read_rows_multi():
    ws = _WS({"C2": "A", "C3": 1.0, "C4": None, "D2": "x"}, last=4)
    assert _sheet(ws).read_rows(["C", "D"], 2) == {2: ("A", "x"), 3: (1.0, None), 4: (None, None)}


def test_read_rows_single_cell():
    ws = _WS({"C2": "A"}, last=2)
    assert _sheet(ws).read_rows(["C"], 2) == {2: ("A",)}


def test_read_rows_empty():
    ws = _WS({}, last=1)
    assert _sheet(ws).read_rows(["C"], 2) == {}
