"""M8: ネットワーク通信を行うモジュールを import していないことを静的に確認する。"""
import ast
from pathlib import Path

FORBIDDEN = {"requests", "urllib", "urllib3", "http", "socket", "ssl", "ftplib", "smtplib",
             "httpx", "aiohttp", "websocket", "websockets", "xmlrpc", "telnetlib", "poplib", "imaplib"}
SRC = Path(__file__).resolve().parents[1] / "src" / "qrsync"


def _imports(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                yield a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            yield node.module.split(".")[0]


def test_no_network_imports():
    files = list(SRC.glob("*.py"))
    assert len(files) >= 7
    bad = {(f.name, m) for f in files for m in _imports(f) if m in FORBIDDEN}
    assert not bad, bad


def test_segno_png_path_has_no_network(monkeypatch):
    """QR 生成中にソケットを開こうとしたら失敗させる。"""
    import socket

    def deny(*a, **k):
        raise AssertionError("ネットワーク接続が試みられた")
    monkeypatch.setattr(socket, "socket", deny)
    monkeypatch.setattr(socket, "create_connection", deny)
    from qrsync import qrgen
    from qrsync.config import DEFAULT_CONFIG
    assert qrgen.make_qr_png("ABC123", DEFAULT_CONFIG["qr"])


def test_build_inputs_are_ascii():
    """pip / cmd.exe が日本語 Windows で cp932 として読んでも壊れないよう、ビルド入力は ASCII のみ。"""
    root = SRC.parents[1]
    for name in ["requirements.txt", "requirements-dev.txt", "qrsync.spec", "run_qrsync.py", "build.bat"]:
        data = (root / name).read_bytes()
        bad = [i for i, b in enumerate(data) if b > 0x7F]
        assert not bad, f"{name}: 非ASCII文字あり（位置 {bad[:3]}）"


def test_build_bat_uses_windows_null_device():
    """build.bat に Linux の /dev/null が混入すると cmd.exe で『指定されたパスが見つかりません』になる。"""
    data = (SRC.parents[1] / "build.bat").read_bytes()
    assert b"/dev/" + b"null" not in data
    assert b"\r\n" in data and b"\n" not in data.replace(b"\r\n", b"")  # CRLF only
