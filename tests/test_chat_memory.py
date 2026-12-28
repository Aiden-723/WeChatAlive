import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from wechat_ai_bot import ContextListener, Listener, mentioned_me
from wechatauto.db import _reply_fields
from wechatauto.chat_memory import LongMemory


class ChatMemoryTest(unittest.TestCase):
    def test_quote_only_checks_the_new_title(self):
        me = {"nick_name": "鱼", "username": "self_id"}
        xml = ("wxid_a:\n<msg><appmsg><title>@鱼\u2005评价一下</title><type>57</type>"
               "<refermsg><type>3</type><content>@鱼\u2005旧消息</content></refermsg></appmsg></msg>")
        message = dict(type="文件/链接/卡片", sender_id=3, mention_targets=["self_id"], **_reply_fields(xml))
        self.assertEqual(mentioned_me(message, me), "评价一下")
        self.assertIn("未提供图片", message["quoted_content"])
        self.assertFalse(mentioned_me(dict(message, mention_targets=["other"]), me))
        self.assertFalse(mentioned_me(dict(message, reply_title="普通回复"), me))
        self.assertFalse(_reply_fields(xml.replace("<type>57", "<type>5")))

    def test_only_mentions_get_a_snapshot_before_the_question(self):
        def message(seq, body, sender=3):
            return dict(sort_seq=seq, content=body, type="文本", sender_id=sender)

        db = Mock()
        db.group_id_to_name.return_value = "测试群"
        db.get_group_members.return_value = [
            dict(username="a", nick_name="小林", is_owner=True, remark="私人备注"),
            dict(username="b", nick_name="小林"),
            dict(username="bot", nick_name="鱼"),
        ]
        db.messages_before.return_value = [message(i, str(i)) for i in range(50)]
        listener = ContextListener(db, self_info={"nick_name": "鱼", "username": "bot"}, watermark_file="")
        batch = [message(50, "@鱼 你好"), message(51, "@鱼\u2005你好", 2),
                 message(52, "@鱼\u2005第一问"), message(53, "随后发言"), message(54, "第二问@鱼\u2005")]
        batch[2]["sender_username"] = "b"
        batch.insert(4, dict(type="系统消息", sender_id=5, content="系统提示"))
        with patch.object(Listener, "_dispatch"):
            listener._dispatch("room", batch)
        db.messages_before.assert_called_once_with("room", 52, 50)
        self.assertEqual([m.get("prompt") for m in batch], [None, None, "第一问", None, None, "第二问"])
        self.assertEqual([line[1] for line in batch[2]["context"]["最近群聊"]], list(map(str, range(50))))
        ctx = batch[2]["context"]
        self.assertEqual(ctx["群资料"]["人数"], 3)
        self.assertEqual(ctx["群资料"]["群主"], "小林")
        self.assertEqual(ctx["提问者"], "小林（同名2）")
        self.assertNotIn("私人备注", str(ctx))
        self.assertEqual(batch[-1]["context"]["最近群聊"][-1][1], "随后发言")

    def test_notes_survive_restart_and_stay_in_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notes.sqlite3"
            memory = LongMemory(path)
            memory.recall("A", "1", "以后叫我小林")
            memory.recall("A", "1", "记住群梗：周五放鱼")
            memory = LongMemory(path)
            self.assertEqual(memory.recall("A", "1", "你好")["个人笔记"], ["称呼：小林"])
            self.assertEqual(memory.recall("A", "2", "你好"), {"个人笔记": [], "本群群梗": ["周五放鱼"]})
            self.assertFalse(any(memory.recall("B", "1", "你好").values()))
            memory.recall("A", "1", "忘记我的长期记忆")
            self.assertFalse(any(LongMemory(path).recall("A", "1", "你好").values()))
