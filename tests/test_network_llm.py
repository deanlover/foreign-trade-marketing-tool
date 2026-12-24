"""Network adapter checks using only synthetic text and mocked HTTP."""
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import core
import d09_collect
import llm
import server

PUBLIC_TEXT = "产品名称：Cotton sweater\n成分：100% cotton\n尺码：S/M/L"
PUBLIC_REQUEST = {"kind": "产品", "text": PUBLIC_TEXT}


class NetworkLLM(unittest.TestCase):
    def config(self,**values):
        return {'base_url':'https://api.example.test/v1','model':'synthetic-v1','key_env':'SYNTHETIC_MODEL_API_KEY','allowed':True,**values}

    def test_config_rejects_secrets_and_plan_endpoints(self):
        for values in (self.config(api_key='not-a-real-key'),self.config(base_url='https://ark.example/api/plan/v3'),self.config(base_url='https://ark.example/api/%63oding/v3'),self.config(base_url='https://user:pass@example.test/v1'),self.config(base_url='http://api.example.test/v1')):
            with self.assertRaises(llm.LLMError):llm.network_config(values)

    def test_credentials_and_consent_required_before_http(self):
        with patch.dict(os.environ,{},clear=True),patch('llm.build_opener') as opener:
            with self.assertRaises(llm.LLMError):llm.network_call(PUBLIC_REQUEST,self.config())
            with self.assertRaises(llm.LLMError):llm.network_call(PUBLIC_REQUEST,self.config(allowed=False))
            opener.assert_not_called()

    def test_network_parse_records_real_source(self):
        response=io.BytesIO(json.dumps({'choices':[{'finish_reason':'stop','message':{'content':'{"material":"100% cotton"}'}}]}).encode())
        with patch.dict(os.environ,{'SYNTHETIC_MODEL_API_KEY':'synthetic-test-only'}),patch('llm.build_opener') as opener,patch('llm._call',side_effect=AssertionError('must not fall back to local')):
            opener.return_value.open.return_value=response
            result,by=llm.parse('产品',PUBLIC_TEXT,{'source':'network','network':self.config()})
        self.assertEqual('100% cotton',result['material']);self.assertIn('网络 api.example.test / synthetic-v1',by)
        req=opener.return_value.open.call_args.args[0]
        self.assertEqual('https://api.example.test/v1/chat/completions',req.full_url)

        messages = json.loads(req.data)["messages"]
        self.assertEqual(messages, [{"role": "system", "content": llm.PROMPTS["产品"]},
                                    {"role": "user", "content": "name: Cotton sweater\nmaterial: 100% cotton\nsizes: S/M/L"}])

    def test_private_unknown_and_mixed_denied_at_every_entry(self):
        model = {"source": "network", "network": self.config()}
        rejected = [(kind, PUBLIC_TEXT) for kind in ("客户", "询盘", "交易", "未知")]
        rejected += [("产品", PUBLIC_TEXT + "\n" + value) for value in (
            "Buyer: PRIVATE", "Price: USD 10", "订单号: 123", "未知", "联系: private@example.test",
            "Material: wool", " " * llm.MAX_CHARS + "private")]
        rejected.extend([("产品", "Material: cotton PRIVATE"), ("产品", "Name: private@example.test"),
                         ("产品", "成分：棉 订单号 321"), ("产品", "客户名称：客户"), ("产品", "")])
        with patch.dict(os.environ, {"SYNTHETIC_MODEL_API_KEY": "synthetic-test-only"}), \
                patch("llm.build_opener") as opener, patch("llm._call") as local:
            for kind, text in rejected:
                with self.subTest(kind=kind, text=text[:36]):
                    with patch("llm.parse") as parse:
                        _, by, note, error = core.parse_run({"kind": kind, "raw_text": text, "source": "独立站"}, model, True)
                        parse.assert_not_called()
                        self.assertEqual((by, error), ("本地规则", None))
                        self.assertIn("未外发", note)
                    with self.assertRaises(llm.LLMError):
                        llm.parse(kind, text, model)
                    with self.assertRaises(llm.LLMError):
                        llm.network_call({"kind": kind, "text": text}, self.config())
            for data in ({"messages": [{"role": "user", "content": "private"}]},
                         dict(PUBLIC_REQUEST, messages=[]), dict(PUBLIC_REQUEST, notes="private")):
                with self.assertRaises(llm.LLMError):
                    llm.network_call(data, self.config())
            opener.assert_not_called()
            local.assert_not_called()

    def test_business_routes_preserve_source_and_local_review(self):
        conn = core.connect(":memory:")
        self.addCleanup(conn.close)
        core.set_setting(conn, "llm_source", "network")
        core.set_setting(conn, "llm_network", json.dumps(self.config()))
        data = {"kind": "产品", "source": "独立站", "raw_text": PUBLIC_TEXT}
        with patch("llm.parse", return_value=({}, "网络 synthetic")) as parse:
            for item in (dict(data, source="邮件"), dict(data, source="其他"),
                         dict(data, source_type="阿里询盘"), dict(data, payload={"order": "private"}),
                         dict(data, kind="询盘"), dict(data, kind="客户"),
                         dict(data, raw_text=PUBLIC_TEXT + "\nPrice: USD 10\nBuyer: PRIVATE")):
                result = core.parse_import(conn, core.create_import(conn, item))
                self.assertEqual(result["parsed_by"], "本地规则")
                self.assertEqual(result["raw_text"], item["raw_text"])
                self.assertEqual(result["status"], "待核")
            parse.assert_not_called()
            self.assertEqual(core.parse_import(conn, core.create_import(conn, data))["parsed_by"], "网络 synthetic")
            parse.assert_called_once()

    def test_employee_and_d09_are_rules_only_even_for_public_product(self):
        with TemporaryDirectory() as folder, patch.object(d09_collect, "ROOT", Path(folder).resolve()):
            path = Path(folder) / "data" / "marketing.db"
            path.parent.mkdir()
            conn = core.connect(path)
            try:
                core.set_setting(conn, "llm_source", "network")
                core.set_setting(conn, "llm_network", json.dumps(self.config()))
                iid = core.create_import(conn, {"kind": "产品", "source": "独立站", "raw_text": PUBLIC_TEXT})
                handler = Mock(employee="Dean", path="/api/imports/%d/parse" % iid)
                body = b'{"use_llm":true}'
                handler.headers = {"Content-Length": str(len(body))}
                handler.rfile = io.BytesIO(body)
                with patch.object(server, "CONN", conn), patch.object(server, "daily_backup"), \
                        patch("llm.parse", side_effect=AssertionError("model not allowed")) as parse:
                    server.Handler._handle(handler, "POST")
                    status, result = handler._send.call_args.args
                    self.assertEqual(status, 200)
                    self.assertEqual(result["parsed_by"], "本地规则")
                    with conn:
                        d09_collect._schema(conn)
                        conn.execute("INSERT INTO d09_collection_receipts VALUES (?,?,?,?,?)",
                                     ("test", "demo", "hash", iid, '{"status":"parsing"}'))
                    with self.assertRaises(core.UserError):
                        core.parse_prepare(conn, iid)
                    prepared = core.parse_prepare(conn, iid, d09_task_id="test")
                    self.assertEqual(prepared[1:], (None, False))
                    self.assertEqual(core.parse_run(*prepared)[1], "本地规则")
                    parse.assert_not_called()
            finally:
                conn.close()

    def test_local_alias_cannot_silently_send_to_cloud(self):
        for result in ({'models':[{'name':'local-looking','remote_host':'https://remote.example'}]}, {'models':[]}):
            with patch('llm._call',return_value=result) as call:
                with self.assertRaisesRegex(llm.LLMError,'未发送资料'):llm.parse('客户','synthetic private text','local-looking')
                self.assertEqual(['/api/tags'],[c.args[0] for c in call.call_args_list])
        with patch('llm._call',side_effect=[{'models':[{'name':'local-looking'}]},{'remote_model':'cloud-secret'}]) as call:
            with self.assertRaises(llm.LLMError):llm.parse('客户','synthetic private text','local-looking')
            self.assertEqual(['/api/tags','/api/show'],[c.args[0] for c in call.call_args_list])

    def test_network_rejects_truncated_tool_and_oversized_response(self):
        for raw in (json.dumps({'choices':[{'finish_reason':'length','message':{'content':'{}'}}]}).encode(),json.dumps({'choices':[{'finish_reason':'stop','message':{'content':'{}','tool_calls':[{}]}}]}).encode(),b'x'*(llm.MAX_RESPONSE_BYTES+1)):
            with patch.dict(os.environ,{'SYNTHETIC_MODEL_API_KEY':'synthetic-test-only'}),patch('llm.build_opener') as opener:
                opener.return_value.open.return_value=io.BytesIO(raw)
                with self.assertRaises(llm.LLMError):llm.network_call(PUBLIC_REQUEST,self.config())
                opener.return_value.open.assert_called_once()

    def test_network_failure_does_not_call_ollama(self):
        with patch.dict(os.environ,{'SYNTHETIC_MODEL_API_KEY':'synthetic-test-only'}),patch('llm.build_opener') as opener,patch('llm._call') as local:
            opener.return_value.open.side_effect=OSError('synthetic failure')
            with self.assertRaisesRegex(llm.LLMError,'未切换'):llm.parse('产品',PUBLIC_TEXT,{'source':'network','network':self.config()})
            local.assert_not_called()


if __name__=='__main__':unittest.main()
