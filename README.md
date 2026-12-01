# Discount Code Retriever

Searches public Bing results for coupon pages and extracts code-like text. It
does not use Claude or require an API key.

## Setup

```bash
pip install -r requirements.txt
```

## Open the search page

```bash
python coupon_puller.py
```

This starts the app on your computer and opens it in your browser. Enter a
store URL such as `https://www.nike.com`; results appear on the page and are
also saved to `coupons.csv`.

To search from the terminal instead:

```bash
python coupon_puller.py Nike "Best Buy" "Home Depot"
```

## Publish on Render

The app includes a Render Blueprint in `render.yaml`.

1. Push this repository to GitHub.
2. In Render, choose **New → Blueprint** and connect this repository.
3. Apply the Blueprint. Render will build the app and provide a public
   `onrender.com` address.

The source stays in GitHub; Render runs the live website. Render's free
service may sleep when idle and take a little time to wake up.

This is a basic scraper, not an AI researcher: it only recognizes coupon codes
written in common formats such as `promo code: SAVE20` or `use code SAVE20`.
Search engines and coupon sites may block automated requests, and extracted
codes or expiry dates may be stale or incorrect. Check each linked page before
using a code.
