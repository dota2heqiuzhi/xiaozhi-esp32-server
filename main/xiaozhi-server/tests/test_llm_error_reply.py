import unittest

import httpx
import openai

from core.utils.util import classify_llm_error, get_llm_error_response


def _status_error(status, body):
    request = httpx.Request("POST", "https://tokenhub.example/v1/chat/completions")
    response = httpx.Response(status, request=request, json=body)
    return openai.APIStatusError(str(body), response=response, body=body)


class LlmErrorReplyTest(unittest.TestCase):
    def test_quota_exhausted_asks_parent(self):
        # The 2026-11-29 TokenHub reply when the free quota ran out.
        error = _status_error(402, {"error": {"code": "401008", "message": "free trial quota exhausted"}})
        kind, reply = get_llm_error_response({}, error)
        self.assertEqual(kind, "account")
        self.assertIn("爸爸妈妈", reply)

    def test_bad_key_is_account(self):
        self.assertEqual(classify_llm_error(_status_error(401, {"error": "invalid key"})), "account")

    def test_timeout_and_rate_limit_are_network(self):
        request = httpx.Request("POST", "https://tokenhub.example/v1")
        self.assertEqual(classify_llm_error(openai.APITimeoutError(request=request)), "network")
        self.assertEqual(classify_llm_error(openai.APIConnectionError(request=request)), "network")
        self.assertEqual(classify_llm_error(_status_error(429, {"error": "slow down"})), "network")

    def test_other_errors_keep_configured_reply(self):
        kind, reply = get_llm_error_response({"system_error_response": "稍后再试"}, ValueError("bad chunk"))
        self.assertEqual((kind, reply), ("other", "稍后再试"))


if __name__ == "__main__":
    unittest.main()
