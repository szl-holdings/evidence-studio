"""Offline inventory replay, including provider continuations and partial failures."""
import unittest
from unittest.mock import patch

import httpx

from szl_observatory import collectors as c


class InventoryTests(unittest.TestCase):
    def replay(self, handler, collect=c.collect_huggingface_org):
        make_client = httpx.Client
        with patch.object(c.httpx, "Client", side_effect=lambda **kw: make_client(
            transport=httpx.MockTransport(handler), **kw
        )):
            return collect("demo", token="fixture")

    def test_distinct_assets_per_kind_and_page(self):
        def handler(req):
            self.assertEqual(req.url.params["author"], "demo")
            if req.url.path != "/api/models":
                return httpx.Response(200, json=[{"id": "demo/0"}])
            if "cursor" in req.url.params:
                return httpx.Response(200, json=[{"id": "demo/99"}, {"id": "demo/100"}])
            return httpx.Response(200, json=[{"id": f"demo/{n}"} for n in range(100)],
                                  headers={"Link": f'<{req.url}&cursor=next>; rel="next"'})
        metrics = self.replay(handler)
        self.assertEqual([(m.name, m.value) for m in metrics],
                         [("models", 101), ("datasets", 1), ("spaces", 1)])

    def test_github_numeric_identity_and_state(self):
        repo = {"id": 10, "owner": {"login": "DEMO"}, "archived": False}
        def handler(req):
            if req.url.params["page"] == "2":
                return httpx.Response(200, json=[repo, dict(repo, id=11, archived=True)])
            nxt = req.url.copy_set_param("page", 2)
            return httpx.Response(200, json=[repo], headers={"link": f'<{nxt}>; rel="next"'})
        self.assertEqual([m.value for m in self.replay(handler, c.collect_github_org)], [2, 1, 1])
        for bad in [dict(repo, archived=True), dict(repo, archived="false"),
                    dict(repo, id=True), dict(repo, owner={})]:
            with self.assertRaises(ValueError):
                self.replay(lambda r: httpx.Response(200, json=[repo, bad]), c.collect_github_org)

    def test_no_partial_or_cross_scope_follow(self):
        for target in ["https://example.org/api/models?author=demo", "/api/spaces?author=demo",
                       "?author=other", "?author=demo&author=other", "same"]:
            requests = []
            def handler(req):
                requests.append(req)
                nxt = req.url if target == "same" else target
                return httpx.Response(200, json=[], headers={"link": f'<{nxt}>; rel="next"'})
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.replay(handler)
            self.assertEqual(len(requests), 1)
        for row in [None, {}, {"id": "outside/name"}, {"id": "demo/"}, {"id": True}]:
            with self.assertRaises(ValueError):
                self.replay(lambda req: httpx.Response(200, json=[row]))

    def test_exhaustion_and_unavailable_are_not_zero(self):
        def page(req):
            return httpx.Response(200, json=[{"id": "demo/first"}],
                                  headers={"link": '<?author=demo&cursor=2>; rel="next"'})
        with patch.object(c, "MAX_PAGES", 1), self.assertRaisesRegex(ValueError, "budget"):
            self.replay(page)
        for code in [403, 429, 503, 302]:
            with self.assertRaises(httpx.HTTPStatusError):
                self.replay(lambda req: httpx.Response(code) if "cursor" in req.url.params else page(req))
        self.assertEqual([m.value for m in self.replay(lambda r: httpx.Response(200, json=[]))],
                         [0, 0, 0])
