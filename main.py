# --- NEW/UPDATED IMPORTS ---
from typing import Optional, List
from urllib.parse import urljoin, urlparse, parse_qs
import xml.etree.ElementTree as ET
import requests
from fastapi import FastAPI, HTTPException, Query

app = FastAPI()

COMMON_SITEMAP_PATHS = [
    "/sitemap.xml",
    "/sitemap_index.xml",
    "/xmlsitemap.php",
]

# ---------- FETCHERS (anti-403 hardened) ----------

def _attempt_requests(url: str, ua: str) -> str:
    headers = {
        "User-Agent": ua,
        "Accept": "application/xml,text/xml,application/xhtml+xml,text/html;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "Connection": "keep-alive",
        "Referer": url,
        # Modern browser client hints (some WAFs check these)
        "sec-ch-ua": '"Chromium";v="125", "Google Chrome";v="125", "Not.A/Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": "Windows",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
    }
    resp = requests.get(url, headers=headers, timeout=30, allow_redirects=True)
    resp.raise_for_status()
    return resp.text

def fetch_text(url: str) -> str:
    """Fetch as a real browser; try multiple strategies to bypass simple WAFs/403."""
    last_err = None
    uas = [
        # Chrome (Windows)
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
        # Safari (macOS)
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Version/17.0 Safari/605.1.15",
        # Edge (Windows)
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36 Edg/125.0.0.0",
    ]

    # 1) Try requests with a few realistic UAs
    for ua in uas:
        try:
            return _attempt_requests(url, ua)
        except requests.exceptions.HTTPError as e:
            status = getattr(e.response, "status_code", 0)
            if status and status not in (403, 429, 503):
                raise HTTPException(status_code=status, detail=f"Fetch error: {e}")
            last_err = e
        except Exception as e:
            last_err = e

    # 2) Shopify sitemaps are known to work with requests; skip cloudscraper
    if any(keyword in url for keyword in ["sitemap_products", "sitemap_pages", "sitemap_collections", "sitemap_blogs"]):
        raise HTTPException(
            status_code=403,
            detail=f"Shopify sitemap blocked by requests: last error: {last_err}",
        )

    # 3) Try cloudscraper for other domains
    try:
        import cloudscraper  # type: ignore
        scraper = cloudscraper.create_scraper(
            browser={"browser": "chrome", "platform": "windows", "mobile": False}
        )
        r = scraper.get(url, timeout=45)
        r.raise_for_status()
        return r.text
    except Exception as e:
        last_err = e

    # 4) Try curl_cffi as last fallback
    try:
        from curl_cffi import requests as curlreq  # type: ignore
        r = curlreq.get(url, impersonate="chrome124", timeout=45)
        if r.status_code < 400:
            return r.text
        last_err = Exception(f"curl_cffi status {r.status_code}")
    except Exception as e:
        last_err = e

    raise HTTPException(
        status_code=403,
        detail=f"Access forbidden or blocked by anti-bot. Last error: {last_err}",
    )


def fetch_xml(url: str) -> str:
    """Fetch XML content, handling Shopify quirks."""
    # Detect Shopify sitemap
    is_shopify = any(keyword in url for keyword in [
        "sitemap_products", "sitemap_pages", "sitemap_collections", "sitemap_blogs"
    ])

    if is_shopify:
        # Shopify: plain requests only
        resp = requests.get(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/125.0.0.0 Safari/537.36",
                "Accept": "application/xml,text/xml,*/*;q=0.9",
            },
            timeout=30,
        )
        resp.raise_for_status()
        text = resp.content.decode("utf-8-sig").strip()  # remove BOM if present
        return text
    else:
        # Other sites: use the hardened fetch_text (Cloudscraper, curl_cffi fallback)
        return fetch_text(url)


# ---------- NORMALIZATION & DISCOVERY ----------

def normalize_domain(domain: str) -> str:
    d = domain.strip()
    if not d.startswith(("http://", "https://")):
        d = "https://" + d
    return d.rstrip("/")

def domain_variants(domain: str) -> List[str]:
    """Try both www and non-www variants."""
    base = normalize_domain(domain)
    p = urlparse(base)
    host = p.netloc
    variants = {f"{p.scheme}://{host}"}
    if host.startswith("www."):
        variants.add(f"{p.scheme}://{host[4:]}")
    else:
        variants.add(f"{p.scheme}://www.{host}")
    return list(variants)

def robots_sitemaps(base_url: str) -> List[str]:
    """Parse robots.txt for Sitemap: lines."""
    try:
        robots = fetch_text(urljoin(base_url, "/robots.txt"))
    except Exception:
        return []
    found = []
    for line in robots.splitlines():
        if line.lower().startswith("sitemap:"):
            sm = line.split(":", 1)[1].strip()
            if sm:
                found.append(sm)
    return found

# ---------- CATEGORIZATION ----------

def infer_category_from_url(url: str) -> str:
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)

    # BigCommerce query param style
    if "type" in qs:
        return qs["type"][0].lower()

    path = parsed.path.lower().rstrip("/")
    filename = path.split("/")[-1]  # e.g., post-sitemap.xml or sitemap_products_1.xml

    # Shopify internal sitemaps
    if "sitemap_products" in filename:
        return "products"
    if "sitemap_collections" in filename:
        return "categories"
    if "sitemap_pages" in filename:
        return "pages"
    if "sitemap_blogs" in filename:
        return "blog_posts"

    # WordPress/Yoast/Woo: use prefix before .xml to auto-categorize custom types
    if filename.endswith(".xml"):
        return filename.replace(".xml", "")  # e.g., post-sitemap, product_cat-sitemap

    # Generic fallback
    if "/blog" in path or "post" in path:
        return "blog_posts"
    if "/product" in path:
        return "products"
    if "/category" in path or "/collection" in path:
        return "categories"
    if "/page" in path:
        return "pages"
    return "others"

def parse_sitemap(sitemap_url: str):
    xml_content = fetch_xml(sitemap_url)
    root = ET.fromstring(xml_content)
    urls = []

    tag = root.tag.lower()
    if "sitemapindex" in tag:
        # Parse each child sitemap and propagate the inferred category from child sitemap filename
        for sitemap in root.findall("{*}sitemap"):
            loc_elem = sitemap.find("{*}loc")
            if loc_elem is not None and loc_elem.text:
                child_url = loc_elem.text.strip()
                try:
                    child_category = infer_category_from_url(child_url)
                    child_urls = parse_sitemap(child_url)
                    for u, _ in child_urls:
                        urls.append((u, child_category))
                except Exception:
                    pass

    elif "urlset" in tag:
        for url_elem in root.findall("{*}url"):
            loc_elem = url_elem.find("{*}loc")
            if loc_elem is not None and loc_elem.text:
                u = loc_elem.text.strip()
                urls.append((u, infer_category_from_url(u)))

    else:
        # Fallback: collect any <loc> nodes
        for loc_elem in root.findall(".//{*}loc"):
            if loc_elem.text:
                u = loc_elem.text.strip()
                urls.append((u, infer_category_from_url(u)))

    return urls

def categorize_urls(urls_with_category):
    categories = {}
    for url, cat in urls_with_category:
        categories.setdefault(cat, []).append(url)
    return categories

def find_sitemap(domain: str) -> Optional[str]:
    # Try base and www/non-www variants
    for base in domain_variants(domain):
        # 1) common paths
        for path in COMMON_SITEMAP_PATHS:
            candidate = urljoin(base, path)
            try:
                fetch_xml(candidate)
                return candidate
            except Exception:
                continue

        # 2) robots.txt discovery
        for candidate in robots_sitemaps(base):
            try:
                fetch_xml(candidate)
                return candidate
            except Exception:
                continue

    return None

# ---------- ENDPOINT (keeps your current behavior; domain optional) ----------

@app.get("/analyze")
def analyze_sitemap(
    sitemap_url: Optional[str] = Query(None, description="Direct sitemap URL (preferred if known)"),
    domain: Optional[str] = Query(None, description="Domain, used if sitemap_url not provided (e.g., example.com)"),
):
    if sitemap_url:
        sitemap_to_use = sitemap_url.strip()
    elif domain:
        sitemap_to_use = find_sitemap(domain.strip())
        if not sitemap_to_use:
            raise HTTPException(status_code=400, detail="Could not find a sitemap automatically. Provide sitemap_url.")
    else:
        raise HTTPException(status_code=400, detail="You must provide either sitemap_url or domain.")

    try:
        urls = parse_sitemap(sitemap_to_use)
        categories = categorize_urls(urls)
        return {
            "sitemap_used": sitemap_to_use,
            "total_urls": len(urls),
            "categories": {k: len(v) for k, v in categories.items()},
            "sample_urls": {k: v[:5] for k, v in categories.items()},
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not process sitemap: {e}")
