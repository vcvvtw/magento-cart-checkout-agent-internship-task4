import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import magento_cart_agent as agent_mod


class _FakePage:
    def __init__(self, url: str, eval_result):
        self.url = url
        self._eval_result = eval_result

    async def evaluate(self, _expr: str):
        if isinstance(self._eval_result, Exception):
            raise self._eval_result
        return self._eval_result


class TestMagentoCartAgent(unittest.TestCase):
    def test_normalize_and_load_urls(self):
        self.assertEqual(agent_mod.normalize_url("samenfest.de"), "https://samenfest.de")
        self.assertEqual(agent_mod.normalize_url("https://shop.de/p"), "https://shop.de/p")
        self.assertEqual(agent_mod.normalize_url("http://shop.de"), "http://shop.de")

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "urls.txt"
            p.write_text("# comment\n\n  rupp-onlineshop.de \nhttps://semilac.de\n", encoding="utf-8-sig")
            self.assertEqual(
                agent_mod.load_urls(p),
                ["https://rupp-onlineshop.de", "https://semilac.de"],
            )

    def test_hosts_match_scoping(self):
        self.assertTrue(agent_mod.hosts_match("https://www.samenfest.de/checkout/", "https://samenfest.de"))
        self.assertTrue(agent_mod.hosts_match("https://shop.samenfest.de/cart", "https://www.samenfest.de"))
        self.assertFalse(agent_mod.hosts_match("https://rupp-onlineshop.de/checkout/", "https://samenfest.de"))
        self.assertFalse(agent_mod.hosts_match("about:blank", "https://samenfest.de"))

    def test_parse_proxy(self):
        self.assertIsNone(agent_mod.parse_proxy(None))
        self.assertEqual(
            agent_mod.parse_proxy("http://alice:secret@127.0.0.1:8888"),
            {"server": "http://127.0.0.1:8888", "username": "alice", "password": "secret"},
        )
        self.assertEqual(
            agent_mod.parse_proxy("socks5://10.0.0.1:1080"),
            {"server": "socks5://10.0.0.1:1080"},
        )

    def test_load_cookies(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "cookies.json"
            p.write_text(
                json.dumps({"cookies": [{"name": "sid", "value": "123", "domain": ".shop.de", "sameSite": "lax"}]}),
                encoding="utf-8",
            )
            cookies = agent_mod.load_cookies(p)
            self.assertEqual(len(cookies), 1)
            self.assertEqual(cookies[0]["sameSite"], "Lax")

    def test_normalize_magento_cart(self):
        empty = agent_mod.normalize_magento_cart({"found": False})
        self.assertFalse(empty["in_cart"])
        self.assertEqual(empty["summary_count"], 0)
        self.assertFalse(empty["found"])

        full = agent_mod.normalize_magento_cart(
            {
                "found": True,
                "cart": {
                    "summary_count": 2,
                    "subtotalAmount": 39.8,
                    "items": [{"product_sku": "SKU-1"}, {"sku": "SKU-2"}],
                },
            }
        )
        self.assertTrue(full["in_cart"])
        self.assertEqual(full["summary_count"], 2)
        self.assertEqual(full["items_count"], 2)
        self.assertEqual(full["subtotal"], 39.8)
        self.assertEqual(full["skus"], ["SKU-1", "SKU-2"])

    def test_read_cart_from_pages_ignores_stale_previous_domain_tab(self):
        stale_tab = _FakePage(
            "https://www.rupp-onlineshop.de/checkout/",
            {"found": True, "cart": {"summary_count": 1, "items": [{"sku": "OLD"}], "subtotalAmount": 12.0}},
        )
        current_tab = _FakePage("https://schoen-und-wieder.de/", {"found": False})
        cart = asyncio.run(agent_mod._read_cart_from_pages([stale_tab, current_tab], "https://schoen-und-wieder.de"))
        self.assertFalse(cart["in_cart"])
        self.assertFalse(cart["found"])

    def test_score_checkout_candidate_and_filename(self):
        self.assertLess(
            agent_mod.score_checkout_candidate("https://www.samenfest.de/checkout/cart/", "https://samenfest.de"),
            agent_mod.score_checkout_candidate("https://www.samenfest.de/checkout/#shipping", "https://samenfest.de", True),
        )
        self.assertEqual(
            agent_mod.make_screenshot_filename(2, "https://www.rupp-onlineshop.de/"),
            "02_www.rupp-onlineshop.de.png",
        )

    def test_classify_outcome_does_not_trust_false_agent_success(self):
        status, platform, cf, _ = agent_mod.classify_url_outcome(
            agent_status="completed",
            agent_success=True,
            agent_error=None,
            final_result='{"platform": "magento"}',
            inspection={
                "cart": agent_mod.normalize_magento_cart({"found": True, "cart": {"summary_count": 0, "items": []}}),
                "platform": "magento",
                "cloudflare_markers": [],
                "checkout_reached": False,
                "screenshot": None,
            },
        )
        self.assertEqual(status, "failed")
        self.assertEqual(platform, "magento")
        self.assertFalse(cf)

    def test_classify_outcome_cloudflare_and_non_magento(self):
        st_cf, _plat, cf, marker = agent_mod.classify_url_outcome(
            agent_status="completed",
            agent_success=False,
            agent_error=None,
            final_result="blocked by Cloudflare",
            inspection={
                "cart": agent_mod.normalize_magento_cart({"found": False}),
                "platform": None,
                "cloudflare_markers": ["title:Just a moment..."],
                "checkout_reached": False,
                "screenshot": None,
            },
        )
        self.assertEqual(st_cf, "blocked_cloudflare")
        self.assertTrue(cf)
        self.assertIn("Just a moment", marker)

        st_shop, plat_shop, cf_shop, _ = agent_mod.classify_url_outcome(
            agent_status="completed",
            agent_success=False,
            agent_error=None,
            final_result='{"platform": "shopify", "cloudflare": false}',
            inspection={
                "cart": agent_mod.normalize_magento_cart({"found": False}),
                "platform": "shopify",
                "cloudflare_markers": [],
                "checkout_reached": False,
                "screenshot": None,
            },
        )
        self.assertEqual(st_shop, "platform_mismatch")
        self.assertEqual(plat_shop, "shopify")
        self.assertFalse(cf_shop)

    def test_env_file_loads_before_argparse_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / "custom.env"
            env_file.write_text(
                "DEEPSEEK_API_KEY=sk-test-123\nMAGENTO_CDP_PORT=9333\nMAGENTO_CHANNEL=msedge\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                args = agent_mod.parse_args(["--env-file", str(env_file), "--urls", "urls.txt"])
                self.assertEqual(args.cdp_port, 9333)
                self.assertEqual(args.channel, "msedge")
                llm, provider = agent_mod.build_llm(args.llm, args.model, args.api_key)
                self.assertEqual(provider, "deepseek")
                self.assertEqual(llm, "deepseek:deepseek-flash")

    def test_run_batch_stop_on_success_and_default_all_urls(self):
        with tempfile.TemporaryDirectory() as tmp:
            urls_path = Path(tmp) / "urls.txt"
            urls_path.write_text("shop1.de\nshop2.de\n", encoding="utf-8")
            out_all = Path(tmp) / "nested" / "all.json"
            out_stop = Path(tmp) / "stop.json"

            fake_res = MagicMock(status="completed", success=True, error=None)
            fake_res.final_result.return_value = '{"platform": "magento", "cloudflare": false}'
            fake_agent_cls = MagicMock()
            fake_agent_cls.return_value.run = AsyncMock(return_value=fake_res)

            fake_context = AsyncMock()
            fake_pw = MagicMock()
            fake_pw.chromium.launch_persistent_context = AsyncMock(return_value=fake_context)
            fake_pw_cm = MagicMock()
            fake_pw_cm.__aenter__ = AsyncMock(return_value=fake_pw)
            fake_pw_cm.__aexit__ = AsyncMock(return_value=False)

            fake_bu_browser = AsyncMock()
            fake_inspection = {
                "cart": agent_mod.normalize_magento_cart(
                    {"found": True, "cart": {"summary_count": 1, "items": [{"sku": "X"}], "subtotalAmount": 10.0}}
                ),
                "platform": "magento",
                "cloudflare_markers": [],
                "checkout_reached": True,
                "screenshot": str(Path(tmp) / "01_shop1.de.png"),
            }

            with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test"}, clear=False), \
                 patch.object(agent_mod, "async_playwright", return_value=fake_pw_cm), \
                 patch.object(agent_mod, "_wait_for_cdp", new=AsyncMock(return_value="http://127.0.0.1:9222")), \
                 patch.object(agent_mod, "is_cdp_alive", return_value=True), \
                 patch.object(agent_mod, "Browser", return_value=fake_bu_browser), \
                 patch.object(agent_mod, "Agent", fake_agent_cls), \
                 patch.object(agent_mod, "inspect_site_over_cdp", new=AsyncMock(return_value=fake_inspection)):
                args_all = agent_mod.parse_args(
                    ["--urls", str(urls_path), "--output", str(out_all), "--screenshot-dir", tmp, "--headless"]
                )
                res_all = asyncio.run(agent_mod.run_batch(args_all))
                self.assertEqual(len(res_all), 2)
                self.assertTrue(out_all.is_file())

                args_stop = agent_mod.parse_args(
                    ["--urls", str(urls_path), "--output", str(out_stop), "--screenshot-dir", tmp, "--headless", "--stop-on-success"]
                )
                res_stop = asyncio.run(agent_mod.run_batch(args_stop))
                self.assertEqual(len(res_stop), 1)
                self.assertEqual(res_stop[0]["status"], "ok")

    def test_httpx2_brotli_compat_handles_compressed_payload(self):
        import brotli
        import httpx2._decoders as decoders

        agent_mod.ensure_httpx2_brotli_compat()
        dec = decoders.BrotliDecoder()
        sample = b'{"ok": true, "message": "deepseek response"}'
        decoded = b"".join(dec.decode(brotli.compress(sample)))
        self.assertEqual(decoded, sample)

    def test_classify_outcome_no_captcha_does_not_false_trigger_blocked(self):
        st, plat, cf, _ = agent_mod.classify_url_outcome(
            agent_status="completed",
            agent_success=False,
            agent_error=None,
            final_result='{"platform": "shopify", "cloudflare": false, "notes": "no captcha observed"}',
            inspection={
                "cart": agent_mod.normalize_magento_cart({"found": False}),
                "platform": "shopify",
                "cloudflare_markers": [],
                "checkout_reached": False,
                "screenshot": None,
            },
        )
        self.assertEqual(st, "platform_mismatch")
        self.assertEqual(plat, "shopify")
        self.assertFalse(cf)

    def test_classify_outcome_cart_only_without_checkout_marks_ok_no_checkout(self):
        status, platform, cf, _ = agent_mod.classify_url_outcome(
            agent_status="completed",
            agent_success=False,
            agent_error=None,
            final_result='{"platform": "magento", "checkout_reached": false}',
            inspection={
                "cart": agent_mod.normalize_magento_cart(
                    {"found": True, "cart": {"summary_count": 1, "items": [{"sku": "2567306"}], "subtotalAmount": 67.86}},
                    page_url="https://rupp-onlineshop.de/checkout/cart/",
                ),
                "platform": "magento",
                "cloudflare_markers": [],
                "checkout_reached": False,
                "screenshot": "checkout_screenshots/01_rupp-onlineshop.de.png",
            },
        )
        self.assertEqual(status, "ok_no_checkout")
        self.assertEqual(platform, "magento")
        self.assertFalse(cf)

    def test_extract_run_metrics(self):
        res = MagicMock(
            steps=14,
            duration_s=52.34,
            cost_usd=0.004215,
            usage={"input": 12000, "output": 850, "cache_read": 9000, "cache_write": 0, "requests": 14},
        )
        m = agent_mod._extract_run_metrics(res)
        self.assertEqual(m["steps"], 14)
        self.assertEqual(m["duration_s"], 52.3)
        self.assertEqual(m["cost_usd"], 0.004215)
        self.assertEqual(m["usage"]["input"], 12000)
        self.assertEqual(m["usage"]["cache_read"], 9000)

    def test_normalize_platform_and_magento_variant_not_platform_mismatch(self):
        self.assertEqual(agent_mod.normalize_platform("Magento 2 (Smartwave Porto child theme)"), "magento")
        self.assertEqual(agent_mod.normalize_platform("Adobe Commerce 2.4"), "magento")
        self.assertEqual(agent_mod.normalize_platform("Shopware 6.5 Storefront"), "shopware")
        self.assertIsNone(agent_mod.normalize_platform("unknown (timeout)"))

        status, platform, cf, _ = agent_mod.classify_url_outcome(
            agent_status="completed",
            agent_success=False,
            agent_error=None,
            final_result='{"platform": "Magento 2 (Smartwave Porto child theme)", "cloudflare": false, "notes": "BrowserConnectionLost; WinError 1225"}',
            inspection={
                "cart": agent_mod.normalize_magento_cart({"found": False}),
                "platform": None,
                "cloudflare_markers": [],
                "checkout_reached": False,
                "screenshot": None,
            },
        )
        self.assertEqual(status, "failed")
        self.assertEqual(platform, "magento")
        self.assertFalse(cf)

    def test_run_batch_relaunches_browser_on_cdp_drop(self):
        with tempfile.TemporaryDirectory() as tmp:
            urls_path = Path(tmp) / "urls.txt"
            urls_path.write_text("shop1.de\nshop2.de\n", encoding="utf-8")
            out_path = Path(tmp) / "res.json"

            crashed_res = MagicMock(
                status="error",
                success=False,
                error="The browser is gone: CDP WS handshake failed: [WinError 1225]",
                steps=8,
                duration_s=30.0,
                cost_usd=0.002,
                usage={"input": 1000, "output": 100, "requests": 8},
            )
            crashed_res.final_result.return_value = None

            ok_res = MagicMock(
                status="completed",
                success=True,
                error=None,
                steps=12,
                duration_s=25.0,
                cost_usd=0.003,
                usage={"input": 2000, "output": 200, "requests": 12},
            )
            ok_res.final_result.return_value = '{"platform": "magento", "cloudflare": false}'

            fake_agent_cls = MagicMock()
            fake_agent_cls.return_value.run = AsyncMock(side_effect=[crashed_res, ok_res, ok_res])

            fake_context_1 = AsyncMock()
            fake_context_2 = AsyncMock()
            fake_pw = MagicMock()
            fake_pw.chromium.launch_persistent_context = AsyncMock(side_effect=[fake_context_1, fake_context_2])
            fake_pw_cm = MagicMock()
            fake_pw_cm.__aenter__ = AsyncMock(return_value=fake_pw)
            fake_pw_cm.__aexit__ = AsyncMock(return_value=False)

            fake_bu_browser = AsyncMock()
            fake_inspection = {
                "cart": agent_mod.normalize_magento_cart(
                    {"found": True, "cart": {"summary_count": 1, "items": [{"sku": "SKU-1"}], "subtotalAmount": 19.9}}
                ),
                "platform": "magento",
                "cloudflare_markers": [],
                "checkout_reached": True,
                "screenshot": str(Path(tmp) / "checkout.png"),
            }

            with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test"}, clear=False), \
                 patch.object(agent_mod, "async_playwright", return_value=fake_pw_cm), \
                 patch.object(agent_mod, "_wait_for_cdp", new=AsyncMock(side_effect=["http://127.0.0.1:9222", "http://127.0.0.1:50001"])), \
                 patch.object(agent_mod, "is_cdp_alive", side_effect=[False, True, True, True, True]), \
                 patch.object(agent_mod, "Browser", return_value=fake_bu_browser), \
                 patch.object(agent_mod, "Agent", fake_agent_cls), \
                 patch.object(agent_mod, "inspect_site_over_cdp", new=AsyncMock(return_value=fake_inspection)):
                args = agent_mod.parse_args(
                    ["--urls", str(urls_path), "--output", str(out_path), "--screenshot-dir", tmp, "--headless"]
                )
                results = asyncio.run(agent_mod.run_batch(args))

            self.assertEqual(len(results), 2)
            self.assertEqual(results[0]["status"], "ok")
            self.assertEqual(results[1]["status"], "ok")
            self.assertEqual(fake_pw.chromium.launch_persistent_context.call_count, 2)
            self.assertEqual(results[0]["usage"]["input"], 3000)
            self.assertEqual(results[0]["cost_usd"], 0.005)

    def test_parse_agent_summary_and_string_boolean_cloudflare(self):
        parsed = agent_mod.parse_agent_summary(
            'Notes: {"platform": "Shopware 6", "cloudflare": "false", "notes": "done"} | debug {trace}'
        )
        self.assertEqual(parsed["platform"], "Shopware 6")
        self.assertEqual(parsed["cloudflare"], "false")

        status, platform, cf, _ = agent_mod.classify_url_outcome(
            agent_status="completed",
            agent_success=False,
            agent_error=None,
            final_result=json.dumps(parsed),
            inspection={
                "cart": agent_mod.normalize_magento_cart({"found": False}),
                "platform": None,
                "cloudflare_markers": [],
                "checkout_reached": False,
                "screenshot": None,
            },
        )
        self.assertEqual(status, "platform_mismatch")
        self.assertEqual(platform, "shopware")
        self.assertFalse(cf)

        blk_status, _, blk_cf, _ = agent_mod.classify_url_outcome(
            agent_status="completed",
            agent_success=False,
            agent_error=None,
            final_result='{"platform": "magento", "cloudflare": "false", "notes": "no captcha, sign in required"}',
            inspection={
                "cart": agent_mod.normalize_magento_cart({"found": False}),
                "platform": "magento",
                "cloudflare_markers": [],
                "checkout_reached": False,
                "screenshot": None,
            },
        )
        self.assertEqual(blk_status, "blocked")
        self.assertFalse(blk_cf)

    def test_load_cookies_extension_format_and_empty_env_vars(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "cookies.json"
            p.write_text(
                json.dumps(
                    [
                        {
                            "name": "c1",
                            "value": "v1",
                            "domain": ".shop.de",
                            "expirationDate": 1893456000.5,
                            "hostOnly": False,
                            "sameSite": "no_restriction",
                        },
                        {
                            "name": "c2",
                            "value": "v2",
                            "domain": ".shop.de",
                            "sameSite": "unspecified",
                        },
                    ]
                ),
                encoding="utf-8",
            )
            cookies = agent_mod.load_cookies(p)
            self.assertEqual(len(cookies), 2)
            self.assertNotIn("hostOnly", cookies[0])
            self.assertNotIn("expirationDate", cookies[0])
            self.assertEqual(cookies[0]["expires"], 1893456000.5)
            self.assertEqual(cookies[0]["sameSite"], "None")
            self.assertNotIn("sameSite", cookies[1])

            with patch.dict(
                os.environ,
                {"MAGENTO_CDP_PORT": "", "MAGENTO_MAX_STEPS": " ", "MAGENTO_TIMEOUT": ""},
                clear=True,
            ):
                args = agent_mod.parse_args(["--env-file", str(Path(tmp) / "missing.env")])
                self.assertEqual(args.cdp_port, 9222)
                self.assertEqual(args.max_steps, 35)
                self.assertEqual(args.timeout, 300.0)

    def test_cross_domain_redirect_and_stale_tab_isolation(self):
        stale_tab = _FakePage(
            "https://www.rupp-onlineshop.de/checkout/",
            {"found": True, "cart": {"summary_count": 1, "items": [{"sku": "OLD"}], "subtotalAmount": 12.0}},
        )
        cart_when_no_new_tab = asyncio.run(
            agent_mod._read_cart_from_pages(
                [stale_tab],
                "https://schoen-und-wieder.de",
                previous_urls=["https://rupp-onlineshop.de"],
            )
        )
        self.assertFalse(cart_when_no_new_tab["in_cart"])

        redirected_tab = _FakePage(
            "https://new-brand-shop.de/checkout/#shipping",
            {"found": True, "cart": {"summary_count": 1, "items": [{"sku": "NEW-1"}], "subtotalAmount": 49.0}},
        )
        redirected_cart = asyncio.run(
            agent_mod._read_cart_from_pages(
                [stale_tab, redirected_tab],
                "https://old-brand.de",
                previous_urls=["https://rupp-onlineshop.de"],
            )
        )
        self.assertTrue(redirected_cart["in_cart"])
        self.assertEqual(redirected_cart["skus"], ["NEW-1"])

    def test_verify_tool_error_and_screenshot_failure_resilience(self):
        agent_mod.set_runtime_context("http://127.0.0.1:9222", "https://shop.de")
        try:
            with patch.object(agent_mod, "read_magento_cart_over_cdp", new=AsyncMock(side_effect=RuntimeError("cdp dropped"))):
                payload = json.loads(asyncio.run(agent_mod.verify_magento_cart()))
                self.assertFalse(payload["in_cart"])
                self.assertIn("cdp dropped", payload["error"])
        finally:
            agent_mod.set_runtime_context(None, None)

        page = MagicMock()
        page.url = "https://shop.de/checkout/"
        page.evaluate = AsyncMock(
            side_effect=[
                {"found": True, "cart": {"summary_count": 1, "items": [{"sku": "SKU-9"}], "subtotalAmount": 29.0}},
                {"url": "https://shop.de/checkout/", "platform": "magento", "cloudflare_markers": [], "has_delivery_form": True},
                True,
            ]
        )
        page.bring_to_front = AsyncMock()
        page.screenshot = AsyncMock(side_effect=TimeoutError("font wait timeout"))

        ctx = MagicMock()
        ctx.pages = [page]
        ctx.cookies = AsyncMock(return_value=[])
        cdp_browser = MagicMock()
        cdp_browser.contexts = [ctx]
        cdp_browser.close = AsyncMock()

        pw = MagicMock()
        pw.chromium.connect_over_cdp = AsyncMock(return_value=cdp_browser)
        pw_cm = MagicMock()
        pw_cm.__aenter__ = AsyncMock(return_value=pw)
        pw_cm.__aexit__ = AsyncMock(return_value=False)

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(agent_mod, "async_playwright", return_value=pw_cm):
                insp = asyncio.run(
                    agent_mod.inspect_site_over_cdp(
                        "http://127.0.0.1:9222",
                        "https://shop.de",
                        screenshot_path=Path(tmp) / "shot.png",
                    )
                )
        self.assertTrue(insp["cart"]["in_cart"])
        self.assertEqual(insp["platform"], "magento")
        self.assertIsNone(insp["screenshot"])


if __name__ == "__main__":
    unittest.main()
