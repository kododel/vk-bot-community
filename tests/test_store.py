import tempfile
import unittest
from pathlib import Path

from vk_bot.store import Store, StoreError


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "bot.db"

    def test_subscription_is_saved_and_listed(self):
        with Store(self.path) as store:
            self.assertTrue(store.add_subscription(10, "ev-101", "2026-01-01T00:00:00+00:00"))
            subscriptions = store.list_subscriptions(10)

        self.assertEqual(len(subscriptions), 1)
        self.assertEqual(subscriptions[0].user_id, 10)
        self.assertEqual(subscriptions[0].event_id, "ev-101")
        self.assertEqual(subscriptions[0].created_at, "2026-01-01T00:00:00+00:00")

    def test_duplicate_subscription_is_ignored(self):
        with Store(self.path) as store:
            first = store.add_subscription(10, "ev-101")
            second = store.add_subscription(10, "ev-101")
            total = store.count_subscriptions()

        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(total, 1)

    def test_different_users_can_subscribe_to_same_event(self):
        with Store(self.path) as store:
            store.add_subscription(10, "ev-101")
            store.add_subscription(20, "ev-101")
            subscribers = store.subscribers_for_event("ev-101")

        self.assertEqual(subscribers, [10, 20])

    def test_unsubscribe_removes_only_selected_event(self):
        with Store(self.path) as store:
            store.add_subscription(10, "ev-101")
            store.add_subscription(10, "ev-102")
            removed = store.remove_subscription(10, "ev-101")
            remaining = store.list_subscriptions(10)
            second_remove = store.remove_subscription(10, "ev-101")

        self.assertTrue(removed)
        self.assertFalse(second_remove)
        self.assertEqual([item.event_id for item in remaining], ["ev-102"])

    def test_mark_sent_excludes_subscriber_from_pending(self):
        with Store(self.path) as store:
            store.add_subscription(10, "ev-101")
            store.add_subscription(20, "ev-101")
            self.assertTrue(store.mark_sent(10, "ev-101"))
            pending = store.pending_subscribers("ev-101")
            marked = store.is_sent(10, "ev-101")

        self.assertEqual(pending, [20])
        self.assertTrue(marked)

    def test_repeated_mark_sent_is_ignored(self):
        with Store(self.path) as store:
            first = store.mark_sent(10, "ev-101")
            second = store.mark_sent(10, "ev-101")

        self.assertTrue(first)
        self.assertFalse(second)

    def test_read_only_store_does_not_create_file(self):
        with Store(self.path, read_only=True) as store:
            self.assertEqual(store.count_subscriptions(), 0)
        self.assertFalse(self.path.exists())

    def test_read_only_store_rejects_writes(self):
        with Store(self.path, read_only=True) as store:
            with self.assertRaises(StoreError):
                store.add_subscription(1, "ev-1")

    def test_read_only_store_reads_existing_subscriptions(self):
        with Store(self.path) as store:
            store.add_subscription(10, "ev-101")
        with Store(self.path, read_only=True) as store:
            self.assertTrue(store.is_subscribed(10, "ev-101"))
            self.assertEqual(store.count_subscriptions(), 1)

    def test_database_is_created_on_write(self):
        nested = Path(self.tmp.name) / "data" / "nested" / "bot.db"
        with Store(nested) as store:
            store.add_subscription(1, "ev-1")
        self.assertTrue(nested.exists())


if __name__ == "__main__":
    unittest.main()
