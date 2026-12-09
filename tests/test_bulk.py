import shutil
import tempfile
import unittest
from pathlib import Path

from scout.facebook.store import Store, ST_APPROVED, ST_REVIEW, ST_DONE


class BulkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.st = Store(self.tmp / "facebook.json")
        self.st.data["queue"] = [
            {"id": "a", "status": ST_APPROVED}, {"id": "b", "status": ST_APPROVED},
            {"id": "c", "status": ST_REVIEW}, {"id": "d", "status": ST_DONE}]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def st_of(self, i):
        return self.st.get_item(i)["status"]

    def test_unapprove_and_skip_done(self):
        r = self.st.bulk_items(["a", "b", "d"], "unapprove")
        self.assertEqual((r["done"], r["skipped"]), (2, 1))
        self.assertEqual([self.st_of(i) for i in "abcd"], [ST_REVIEW, ST_REVIEW, ST_REVIEW, ST_DONE])

    def test_approve_delete(self):
        self.st.bulk_items(["c"], "approve")
        self.assertEqual(self.st_of("c"), ST_APPROVED)
        self.st.bulk_items(["a", "c", "d"], "delete")
        self.assertEqual([q["id"] for q in self.st.data["queue"]], ["b", "d"])

    def test_bad_op(self):
        with self.assertRaises(ValueError):
            self.st.bulk_items(["a"], "x")


if __name__ == "__main__":
    unittest.main()
