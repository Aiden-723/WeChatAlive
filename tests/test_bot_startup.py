import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import wechat_ai_bot as bot
from wechatauto import background


class StartupTest(unittest.TestCase):
    def test_failed_start_resets_only_a_new_run(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            status = root / "status.json"
            pid = root / "bot.pid"
            counters = dict.fromkeys(("messages_seen", "mentions_handled", "replies_sent",
                                      "errors", "listening_groups"), 5)
            old = dict(counters, started_at="old", api_status="连接正常")
            status.write_text(json.dumps(old), encoding="utf8")
            with (patch.multiple(bot, RUNTIME_DIR=root, STATUS_PATH=status),
                    patch.dict(os.environ, MODEL_API_KEY="test"),
                    patch.object(bot, "selected_account", return_value={"path": "account"}),
                    patch.object(bot, "check_account_window", side_effect=RuntimeError("offline")) as check):
                pid.write_text(str(os.getpid()), encoding="ascii")
                self.assertEqual(bot._run_bot({}), 0)
                self.assertEqual(json.loads(status.read_text(encoding="utf8")), old)
                pid.unlink()
                self.assertEqual(bot._run_bot({"model": "test", "base_url": "test"}), 1)
                check.assert_called_once_with("account", recover=True)
                current = json.loads(status.read_text(encoding="utf8"))
                self.assertTrue(all(current[key] == 0 for key in counters))
                self.assertEqual(current["started_at"], "")
                self.assertEqual(current["api_status"], "等待检测")
                self.assertEqual(current["last_error"], "offline")
                self.assertFalse(pid.exists())

    def test_recovery_rechecks_only_selected_window(self):
        uia = Mock()
        main = Mock(ProcessId=22, ClassName="mmui::MainWindow")
        uia.ControlFromHandle.side_effect = [Mock(ProcessId=22, ClassName="QtWindow"), main]
        with (patch.object(background, "session_owners", return_value={22}),
                patch.object(background, "owns_session", return_value=True),
                patch.object(background, "win32gui") as gui,
                patch.object(background, "win32process") as processes,
                patch("wechatauto.uia_driver.WeChatUIA") as driver):
            gui.EnumWindows.side_effect = lambda visit, arg: [visit(h, arg) for h in (1, 2)]
            gui.GetWindowText.return_value = "微信"
            processes.GetWindowThreadProcessId.side_effect = lambda h: (0, h * 11)
            self.assertIs(background.account_window(uia, "account", recover=True), main)
            driver.return_value._hot_activate_accessibility.assert_called_once_with(
                2, verify=True, max_candidates=1)
            main.ListControl.assert_called_once_with(AutomationId="session_list")
