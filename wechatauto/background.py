"""微信 4.x 群文本回复。控件写入并定向提交，不回退到前台输入。"""

import time

import win32con
import win32gui
import win32process

from .accounts import owns_session, session_owners


def _wait_until(check, timeout=1.5):
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


def _is_group(window, name):
    # 每次重新查找，避免切换会话后读到旧标题。
    header = window.GroupControl(ClassName="mmui::ChatTitleBarChatRoomView")
    return header.Exists(0) and header.TextControl(
        Name=name,
        Compare=lambda control, depth: control.AutomationId.endswith(".current_chat_name_label"),
    ).Exists(0)


def _open_group(window, name):
    sessions = window.ListControl(AutomationId="session_list")
    if not sessions.Exists(0):
        raise RuntimeError("无法读取微信会话列表")
    matches = [
        item for item in sessions.GetChildren()
        if item.ClassName == "mmui::ChatSessionCell"
        and item.Name.partition("\n")[0].strip() == name
    ]
    if len(matches) > 1:
        raise RuntimeError("会话列表中存在同名会话，已取消回复")
    if _is_group(window, name):
        return
    if not matches:
        raise RuntimeError("会话列表中未找到目标群，请先在微信中打开该群")
    # SELFLAG_TAKESELECTION，不请求 TAKEFOCUS。
    session = matches[0].GetLegacyIAccessiblePattern()
    if not session or not session.Select(2, 0.05) or not _wait_until(lambda: _is_group(window, name)):
        raise RuntimeError("无法在后台切换到目标群")


def _send(window, name, text):
    _open_group(window, name)
    panel = window.GroupControl(ClassName="mmui::ChatInputView")
    edit = panel.EditControl(ClassName="mmui::ChatInputField")
    button = panel.ButtonControl(RegexName=r"^发送(?:\(S\))?$")
    if not panel.Exists(0.5) or not edit.Exists(0.5) or not button.Exists(0.5):
        raise RuntimeError("未找到微信输入框或发送按钮")

    value = edit.GetValuePattern()
    writer = edit.GetLegacyIAccessiblePattern()
    if not value or value.IsReadOnly or not writer:
        raise RuntimeError("当前微信不支持后台控件发送")
    if edit.Name != name or not _is_group(window, name):
        raise RuntimeError("当前群聊已变化，已取消写入")
    if button.IsEnabled or value.Value != "":
        raise RuntimeError("目标群已有草稿，已跳过回复")
    if not writer.SetValue(text, 0.05) or not _wait_until(lambda: button.IsEnabled):
        raise RuntimeError("后台写入失败或发送按钮不可用")
    if not _is_group(window, name) or edit.Name != name or value.Value != text:
        raise RuntimeError("群聊或输入内容已变化，已取消发送")
    # Qt 的 Invoke 会激活微信且未必发送。仅向已验证的主窗口提交回车，
    # 不向系统输入队列注入按键，也不向当前前台窗口发送消息。
    hwnd = window.NativeWindowHandle
    if win32process.GetWindowThreadProcessId(hwnd)[1] != window.ProcessId or not button.IsEnabled:
        raise RuntimeError("发送窗口或按钮状态已变化，已取消发送")
    if value.Value != text or edit.Name != name:
        raise RuntimeError("群聊或输入内容已变化，已取消发送")
    for message, flags in ((win32con.WM_KEYDOWN, 0x001C0001), (win32con.WM_KEYUP, 0xC01C0001)):
        win32gui.SendMessageTimeout(hwnd, message, win32con.VK_RETURN, flags, win32con.SMTO_ABORTIFHUNG, 500)
    if not _wait_until(lambda: value.Value == "", timeout=3):
        raise RuntimeError("发送后输入框未清空，请检查微信草稿，未重试")


def account_window(uia, account_dir):
    owners = session_owners(account_dir)
    matches = []

    def visit(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return True
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        if owners is not None and pid not in owners:
            return True
        if owners is None and not win32gui.GetClassName(hwnd).startswith("Qt"):
            return True
        if owns_session(pid, account_dir, owners):
            window = uia.ControlFromHandle(hwnd)
            if window and window.ProcessId == pid and window.ClassName == "mmui::MainWindow":
                matches.append(window)
        return True

    win32gui.EnumWindows(visit, None)
    if len(matches) != 1:
        raise RuntimeError("监听账号的微信主窗口不可用，请检查登录和无障碍控件")
    return matches[0]


def check_account_window(account_dir):
    from . import uia

    with uia.UIAutomationInitializerInThread():
        account_window(uia, account_dir)


def send_group_text(name: str, text: str, *, account_dir: str) -> None:
    from . import uia

    if not name or not text.strip():
        raise ValueError("群名和回复内容不能为空")
    with uia.UIAutomationInitializerInThread():
        window = account_window(uia, account_dir)
        _send(window, name, text)
