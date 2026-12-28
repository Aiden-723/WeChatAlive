import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from wechat_ai_bot import ask_model


class SearchTest(unittest.TestCase):
    def setUp(self):
        self.settings = dict(model="test", system_prompt="", max_reply_chars=100,
                             base_url="https://qianfan.baidubce.com/v2/",
                             request_timeout_seconds=1)

    @patch("urllib.request.urlopen")
    def test_auto_search_and_opt_out(self, post):
        message = {"content": "**有阵雨**[2][1]，记得带伞（www.example.org）。\n来源：https://example.org/news", "search_results": [
            {"index": 1, "url": "https://example.org/" + "x" * 100},
            {"index": 2, "url": "https://example.org/news"}]}
        post.return_value.__enter__.return_value.read.return_value = json.dumps(
            {"choices": [{"message": message}]}).encode()
        answer = ask_model(self.settings, "test", [], "天气", context={})
        self.assertEqual(answer, "有阵雨，记得带伞。")
        self.assertEqual(json.loads(post.call_args.args[0].data)["web_search_options"],
                         {"search_mode": "auto"})
        for change in ({"web_search_enabled": False}, {"base_url": "https://example.org"}):
            ask_model({**self.settings, **change}, "test", [], "你好")
            self.assertNotIn("web_search_options", json.loads(post.call_args.args[0].data))

    @patch("urllib.request.urlopen")
    def test_repeat_search_keeps_memory_out_of_query(self, post):
        post.return_value.__enter__.return_value.read.return_value = (
            b'{"choices":[{"message":{"content":"unverified"}}]}')
        background = {"最近群聊": [["甲", "北京天气"]], "个人笔记": ["昵称"], "本群群梗": ["周五"]}
        history = [{"role": "user", "content": "厦门明天天气怎么样？"},
                   {"role": "assistant", "content": "之前的回答"},
                   {"role": "user", "content": "百度查查"},
                   {"role": "assistant", "content": "上次检索结果"}]
        ask_model(self.settings, "test", [], "百度查查", context=background)
        post.assert_not_called()
        answer = ask_model(self.settings, "test", history, "再搜一下", context=background)
        body = json.loads(post.call_args.args[0].data)
        self.assertEqual(body["web_search_options"]["search_mode"], "required")
        self.assertEqual(json.loads(body["messages"][1]["content"]), background)
        self.assertEqual(body["messages"][3:-1], history)
        self.assertEqual(body["messages"][-1]["content"], "请重新联网查询：厦门明天天气怎么样？")
        self.assertIn("无法核实", answer)

    @patch("urllib.request.urlopen")
    def test_unsupported_search_retries_once_without_search(self, post):
        error = HTTPError("url", 400, "Bad request", {}, io.BytesIO(b"unsupported web_search_options"))
        response = post.return_value
        response.__enter__.return_value.read.return_value = b'{"choices":[{"message":{"content":"ok"}}]}'
        post.side_effect = [error, response]
        self.assertEqual(ask_model(self.settings, "test", [], "天气"), "ok")
        self.assertEqual(post.call_count, 2)
        self.assertNotIn("web_search_options", json.loads(post.call_args.args[0].data))
