import unittest

from vk_bot.vk import (
    VKAPI,
    VKAPIError,
    VKLongPollError,
    VKNetworkError,
)
from tests.fake_vk import FakeVKServer


class VKAPITests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeVKServer().start()
        self.addCleanup(self.fake.stop)
        self.api = VKAPI(
            "test-token",
            "5.199",
            api_base=self.fake.api_base,
            retry_delay=0,
        )

    def test_get_long_poll_server_sends_group_and_auth(self):
        result = self.api.get_long_poll_server(555)

        self.assertEqual(result["key"], "test-key")
        method, params = self.fake.method_requests[0]
        self.assertEqual(method, "groups.getLongPollServer")
        self.assertEqual(params["group_id"], "555")
        self.assertEqual(params["access_token"], "test-token")
        self.assertEqual(params["v"], "5.199")

    def test_send_message_builds_required_params(self):
        self.api.send_message(42, "Привет", random_id=123456)

        self.assertEqual(self.fake.request_methods(), ["messages.send"])
        params = self.fake.last_method_params("messages.send")
        self.assertEqual(params["peer_id"], "42")
        self.assertEqual(params["message"], "Привет")
        self.assertEqual(params["random_id"], "123456")
        self.assertEqual(params["access_token"], "test-token")
        self.assertEqual(params["v"], "5.199")

    def test_generated_random_id_is_positive(self):
        self.api.send_message(42, "Привет")
        params = self.fake.last_method_params("messages.send")
        self.assertGreater(int(params["random_id"]), 0)

    def test_long_poll_get_contains_act_key_ts_and_wait(self):
        self.fake.long_poll_payload = {
            "ts": 11,
            "updates": [{"type": "message_new"}],
        }
        updates, new_ts = self.api.long_poll(
            self.fake.long_poll_url,
            "test-key",
            10,
            wait=25,
        )

        self.assertEqual(updates, [{"type": "message_new"}])
        self.assertEqual(new_ts, 11)
        params = self.fake.long_poll_requests[0]
        self.assertEqual(params["act"], "a_check")
        self.assertEqual(params["key"], "test-key")
        self.assertEqual(params["ts"], "10")
        self.assertEqual(params["wait"], "25")

    def test_long_poll_uses_new_ts_for_next_request(self):
        self.fake.long_poll_payload = {"ts": 11, "updates": []}
        _, new_ts = self.api.long_poll(self.fake.long_poll_url, "key", 10)
        self.fake.long_poll_payload = {"ts": 12, "updates": []}
        _, second_ts = self.api.long_poll(self.fake.long_poll_url, "key", new_ts)

        self.assertEqual(second_ts, 12)
        self.assertEqual(self.fake.long_poll_requests[1]["ts"], "11")

    def test_api_error_raises_with_code(self):
        self.fake.method_responses["messages.send"] = {
            "error": {"error_code": 5, "error_msg": "User authorization failed"}
        }
        with self.assertRaises(VKAPIError) as context:
            self.api.send_message(42, "Привет", random_id=1)
        self.assertEqual(context.exception.code, 5)

    def test_long_poll_failed_raises_with_ts(self):
        self.fake.long_poll_payload = {"failed": 2, "ts": 99}
        with self.assertRaises(VKLongPollError) as context:
            self.api.long_poll(self.fake.long_poll_url, "key", 10)
        self.assertEqual(context.exception.failed, 2)
        self.assertEqual(context.exception.ts, 99)

    def test_missing_long_poll_field_is_reported(self):
        self.fake.method_responses["groups.getLongPollServer"] = {
            "response": {"server": self.fake.long_poll_url, "key": "key"}
        }
        with self.assertRaises(VKAPIError):
            self.api.get_long_poll_server(1)

    def test_http_500_is_retried(self):
        self.fake.fail_method_times["messages.send"] = 1
        self.api.send_message(42, "Привет", random_id=1)
        self.assertEqual(self.fake.request_methods().count("messages.send"), 2)

    def test_network_error_is_reported(self):
        fake = FakeVKServer().start()
        api = VKAPI(
            "test-token",
            api_base=fake.api_base,
            attempts=1,
            retry_delay=0,
        )
        fake.stop()
        with self.assertRaises(VKNetworkError):
            api.get_long_poll_server(1)

    def test_token_is_not_added_to_long_poll_query(self):
        self.fake.long_poll_payload = {"ts": 11, "updates": []}
        self.api.long_poll(self.fake.long_poll_url, "test-key", 10)
        self.assertNotIn("access_token", self.fake.long_poll_requests[0])


if __name__ == "__main__":
    unittest.main()
