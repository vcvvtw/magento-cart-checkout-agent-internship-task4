# Magento Cart & Checkout Browser Agent

Automated Playwright + Browser-Use (`1.0.6`) agent that opens a list of shop URLs over Chrome DevTools Protocol (CDP), detects anti-bot gates (Cloudflare) and shop platforms, dismisses overlays, adds an in-stock product to the cart, verifies Magento's `mage-cache-storage` via a custom CDP tool and an independent post-run check, and saves screenshots of checkout delivery address forms.

## Requirements

- Python 3.11+
- Playwright Chromium (or an installed Chrome / Edge binary via `--channel`)
- DeepSeek API key (`DEEPSEEK_API_KEY`) or another supported provider key

Install dependencies:

```bash
pip install -r requirements.txt
python -m playwright install chromium
```

Copy `.env.example` to `.env` and set `DEEPSEEK_API_KEY`:

```bash
cp .env.example .env
```

## Usage

Process all URLs from `urls.txt` using DeepSeek (`deepseek:deepseek-flash`):

```bash
python magento_cart_agent.py --urls urls.txt
```

Common options:

```bash
# Stop after the first verified Magento cart + checkout screenshot
python magento_cart_agent.py --urls urls.txt --stop-on-success

# Use installed Google Chrome or Microsoft Edge instead of Playwright Chromium
python magento_cart_agent.py --urls urls.txt --channel chrome
python magento_cart_agent.py --urls urls.txt --channel msedge

# Run headless with custom limits, proxy, cookies, or output file
python magento_cart_agent.py --urls urls.txt --headless --max-steps 35 --timeout 300 --output results.json

# Check remaining DeepSeek balance (0 LLM tokens used)
python magento_cart_agent.py --balance
```

Important CLI flags (mirrored via `MAGENTO_*` environment variables and `.env`):
- `--urls` (`MAGENTO_URLS`) — path to plain-text URL list (ignores blank lines and `#` comments; bare domains get `https://`)
- `--env-file` — `.env` path loaded before CLI defaults
- `--llm` / `--model` / `--api-key` — provider selection (`auto`, `deepseek`, `openai`, `anthropic`, `google`, `browser-use`)
- `--cdp-port` (`MAGENTO_CDP_PORT`, default `9222`) — Chromium remote debugging port (automatically picks a free localhost port if occupied)
- `--profile-dir` / `--channel` / `--executable-path` / `--headless`
- `--proxy` (`scheme://[user:pass@]host[:port]`) / `--user-agent` / `--cookies` / `--stealth-js` / `--no-stealth-js`
- `--max-steps` / `--timeout` / `--stop-on-success` / `--screenshot-dir` / `--output` / `--balance`

## Output

- `checkout_screenshots/<NN>_<domain>.png` — viewport screenshot of the delivery/shipping address form for each verified Magento cart
- `results.json` — per-URL status (`ok`, `ok_no_checkout`, `blocked_cloudflare`, `blocked`, `platform_mismatch`, `failed`), detected `platform`, `cloudflare` flag/markers, ground-truth `cart`, `agent_success`, `final_result`, `screenshot`, plus `steps`, `duration_s`, `usage`, and `cost_usd`

## Tests

```bash
python -m unittest discover -s tests -v
# or, if pytest is installed:
python -m pytest tests/ -v
```
