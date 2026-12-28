import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image
from wechat_ai_bot import ContextListener, Listener, ask_model
from wechatauto.chat_images import ImagePairs, ImageReader, _local_picture, _match
from wechatauto.db import _image_identity, _reply_fields


class ChatImageTest(unittest.TestCase):
    def test_preload_is_local_and_scoped(self):
        reader = ImageReader("test")
        message = dict(sender_id=3, image_id="111", _previous_text="前一条文字")
        with patch("wechatauto.background.account_window"), patch("wechatauto.background._open_group") as switch, \
                patch("wechatauto.chat_images._preview", return_value="preview"), patch("urllib.request.urlopen") as post:
            self.assertTrue(reader.preload("group", "群", message))
            switch.assert_not_called()
            post.assert_not_called()
        self.assertNotIn(("other", "111"), reader.cache)
        self.assertNotIn(("group", "111"), ImageReader("other-account").cache)
        with patch("wechatauto.background.account_window", side_effect=AssertionError):
            self.assertEqual(reader.read("group", "群", "", ("quote", "111")), "preview")

    def test_local_image_without_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            room = hashlib.md5(b"group", usedforsecurity=False).hexdigest()
            now = int(time.time())
            folder = Path(tmp) / "msg" / "attach" / room / time.strftime("%Y-%m") / "Img"
            folder.mkdir(parents=True)
            path = folder / "photo.dat"
            Image.new("RGB", (32, 32), "blue").save(path, "PNG")
            digest = hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest()
            xml = f'<msg><img md5="{digest}"/></msg>'
            identity = _image_identity(xml, now)
            reply = _reply_fields(f'<msg><appmsg><type>57</type><refermsg><type>3</type>'
                                  f'<createtime>{now}</createtime><content><![CDATA[{xml}]]></content>'
                                  '</refermsg></appmsg></msg>')
            self.assertEqual(identity, reply["image_identity"])
            reader = ImageReader(tmp)
            with patch("wechatauto.background.account_window", side_effect=AssertionError):
                for relation in ("before", "after", "quote"):
                    result = reader.read("group", "test", "看图", (relation, "42"), identity)
                    self.assertTrue(result.startswith("data:image/jpeg;base64,"))
            self.assertIsNone(_local_picture(tmp, "other", identity))
            Image.new("RGB", (32, 32), "red").save(path, "PNG")
            self.assertIsNone(_local_picture(tmp, "group", identity))

    def test_order_and_scope(self):
        def event(kind, who=1, t=100):
            return dict(type=kind, sender_id=who, create_time=t, image_id="9")

        for group, sender, gap, allowed in [
            ("g", 1, 1, True), ("other", 1, 0, False),
            ("g", 3, 1, False), ("g", 1, 5, False),
        ]:
            pairs = ImagePairs()
            question = event("文本")
            pairs.observe("g", question, "看图")
            pairs.observe(group, event("图片", sender, 100 + gap), "")
            self.assertEqual(question.get("_picture"), ("after", "9") if allowed else None)

        pairs = ImagePairs()
        pairs.observe("g", event("图片"), "")
        question = event("文本")
        pairs.observe("g", question, "看图")
        self.assertEqual(question["_picture"], ("before", "9"))
        pairs.observe("g", event("图片"), "")
        quote = dict(event("文件/链接/卡片"), quoted_image_id="12", reply_title="引用提问")
        pairs.observe("g", quote, "看图")
        self.assertEqual(quote["_picture"], ("quote", "12"))

    def test_unmentioned_images_and_ambiguous_controls(self):
        db = Mock()
        listener = ContextListener(db, self_info={"nick_name": "鱼"}, watermark_file="")
        rows = [dict(type="图片", sender_id=3, create_time=10),
                dict(type="文本", sender_id=3, create_time=11, content="看看这个")]
        with patch.object(Listener, "_dispatch"):
            listener._dispatch("g", rows)
        self.assertTrue(all("prompt" not in m and "_picture" not in m for m in rows))
        db.messages_before.assert_not_called()
        image = Mock(ClassName="mmui::ChatImageItemView")
        text = Mock(ClassName="mmui::ChatTextItemView", Name="@鱼 看看")
        self.assertIs(_match([text, image], text.Name, "after"), image)
        self.assertIsNone(_match([text, image, text, image], text.Name, "after"))
        self.assertIsNone(_match([text, image], text.Name, "quote"))

    def test_model_body_keeps_images_out_of_history(self):
        settings = dict(model="test", system_prompt="", base_url="https://example.invalid",
                        request_timeout_seconds=1, max_reply_chars=100)
        history = [{"role": "user", "content": "上一次提问"}]
        data = "data:image/jpeg;base64,AA=="
        with patch("urllib.request.urlopen") as post:
            post.return_value.__enter__.return_value.read.return_value = (
                b'{"choices":[{"message":{"content":"ok"}}]}')
            ask_model(settings, "test", history, "看图", context={}, image_url=data)
            messages = json.loads(post.call_args.args[0].data)["messages"]
            self.assertEqual(messages[-1]["content"][1]["image_url"]["url"], data)
            self.assertNotIn(data, str(history))
            ask_model(settings, "test", history, "普通问题", context={})
            self.assertNotIn(data, post.call_args.args[0].data.decode())
