import unittest

from tests.freshness_assertions import assert_capture_passes


def page(status=200, missing=(), passages=("$1 per 1M tokens",)):
    return {"http_status": status, "missing_expected": list(missing), "passages": list(passages)}


class CapturePassTests(unittest.TestCase):
    def test_a_page_without_prices_may_lack_the_expected_values(self):
        assert_capture_passes(self, "example/model", [page(), page(missing=["$1"], passages=[])])

    def test_a_capture_that_leaves_the_price_unproven_fails(self):
        for case, pages in {
            "a price page lacks a value": [page(), page(missing=["$1"])],
            "no page shows the price": [page(missing=["$1"], passages=[])],
            "a page did not load": [page(), page(status=404, missing=["$1"], passages=[])],
            "nothing was captured": [],
        }.items():
            with self.subTest(case), self.assertRaises(AssertionError):
                assert_capture_passes(self, "example/model", pages)


if __name__ == "__main__":
    unittest.main()
