"""管理界面和监听进程共用的微信账号选择逻辑。"""

import ctypes
import sqlite3
from pathlib import Path

import psutil
import pywintypes
import win32file

from .db import list_accounts


def account_options(runtime):
    accounts = list_accounts()
    names = {}
    cache = runtime / "db-cache"
    # 只读已有通讯录缓存，打开设置页不启动监听器。
    for path in [*(cache.glob("*/contact__contact.db")), cache / "contact__contact.db"]:
        if not path.is_file():
            continue
        try:
            conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1)
            try:
                for item in accounts:
                    row = conn.execute("SELECT nick_name FROM contact WHERE username=? LIMIT 1",
                                       (item["wxid"],)).fetchone()
                    if row and row[0] and (item["account"] == path.parent.name or item["account"] not in names):
                        names[item["account"]] = row[0]
            finally:
                conn.close()
        except sqlite3.Error:
            continue
    return {f"{names.get(x['account'], '微信账号')}  ·  {x['account']}": x["account"] for x in accounts}


def selected_account(settings):
    accounts = list_accounts()
    target = settings.get("listen_account")
    if not target and len(accounts) == 1:
        return accounts[0]
    for item in accounts:
        if item["account"] == target:
            return item
    raise RuntimeError("请在管理界面的连接信息中选择监听账号并保存")


def session_owners(account_dir):
    """一次查询会话库的打开者，避免每次回复扫描全部微信进程的文件。"""
    path = Path(account_dir) / "db_storage" / "session" / "session.db"
    try:
        handle = win32file.CreateFile(str(path), 0, 7, None, win32file.OPEN_EXISTING, 0, None)
        try:
            # FileProcessIdsUsingFileInformation，计数之后为指针对齐的 PID 数组。
            status = (ctypes.c_size_t * 2)()
            result = (ctypes.c_size_t * 64)()
            code = ctypes.windll.ntdll.NtQueryInformationFile(
                ctypes.c_void_p(int(handle)), status, result, ctypes.sizeof(result), 47)
            if code == 0 and 0 < result[0] < len(result):
                return set(result[1:1 + result[0]])
        finally:
            handle.Close()
    except (AttributeError, OSError, pywintypes.error):
        pass
    return None


def owns_session(pid, account_dir, owners=None):
    """按当前打开的会话库路径核实窗口归属，避免根据窗口顺序或昵称猜测。"""
    session = Path(account_dir) / "db_storage" / "session" / "session.db"
    try:
        process = psutil.Process(pid)
        if process.name().lower() != "weixin.exe":
            return False
        if owners is not None:
            return pid in owners
        return any(Path(f.path) == session for f in process.open_files())
    except psutil.Error:
        return False
