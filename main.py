# --- NEW/UPDATED IMPORTS ---
from typing import Optional, List
from urllib.parse import urljoin, urlparse, parse_qs
import xml.etree.ElementTree as ET
import requests
from fastapi import FastAPI, HTTPException, Query
import urllib3
import gzip
import brotli
import time
import random

app = FastAPI()

COMMON_SITEMAP_PATHS = [
    "/sitemap.xml",
    "/sitemap_index.xml",
    "/xmlsitemap.php",
]

# ---------- Porting over NODE.JS STYLE FETCHER  ----------

def fetch_url_nodejs_style(url: str) -> str:
    import urllib3

    # Using urllib3 PoolManager to create request
    http = urllib3.PoolManager()

    # EXACT headers from working Node.js fetcher
    headers = {
        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,image/apng,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.9',
        'Accept-Encoding': 'gzip, deflate, br',
        'Cache-Control': 'no-cache',
        'Pragma': 'no-cache',
        'Sec-Fetch-Dest': 'document',
        'Sec-Fetch-Mode': 'navigate',
        'Sec-Fetch-Site': 'none',
        'Sec-Fetch-User': '?1',
        'Upgrade-Insecure-Requests': '1',
        'Connection': 'keep-alive'
    }

    try:
        response = http.request('GET', url, headers=headers, timeout=15.0)

        if response.status == 200:
            content = response.data.decode('utf-8')

            # the next few lines might be unnecessary but I noticed we sometimes have gzipped responses-
            content_encoding = response.headers.get('content-encoding', '').lower()

            if content_encoding == 'gzip':
                content = gzip.decompress(response.data).decode('utf-8')
            elif content_encoding == 'br':
                content = brotli.decompress(response.data).decode('utf-8')
            elif content_encoding == 'deflate':
                import zlib
                content = zlib.decompress(response.data).decode('utf-8')

            return content
        else:
            raise Exception(f"HTTP {response.status}")

    except Exception as e:
        raise Exception(f"Node.js style fetch failed: {e}")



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
    """
    Fetch any URL using hardened methods (requests, cloudscraper, curl_cffi).
    Shopify sitemaps are handled separately in fetch_xml.
    """
    import time
    import random

    # Adding random delay here to mimic human behavior
    time.sleep(random.uniform(1, 3))

    # FIRST: Try the Node.js style approach
    try:
        print(f"🔄 Trying Node.js style fetch for: {url}")
        return fetch_url_nodejs_style(url)
    except Exception as e:
        print(f"❌ Node.js style failed: {e}")

    last_err = None
    uas = [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Version/17.0 Safari/605.1.15",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36 Edg/125.0.0.0",
        # Adding extra browsers used in the Node.js code
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:109.0) Gecko/20100101 Firefox/125.0"
    ]

    # Extra Enhanced headers for Cloudflare bypass
    enhanced_headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "DNT": "1",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Cache-Control": "max-age=0",
        "sec-ch-ua": '"Chromium";v="125", "Google Chrome";v="125", "Not.A/Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
    }

    for ua in uas:
        try:
            # Adding session to maintain cookies - just to trick bots detector
            session = requests.Session()

            # Set realistic cookies - to trick bots detector as well
            session.cookies.set("cf_clearance", "placeholder", domain=urlparse(url).netloc)

            # Making an initial request to homepage to establish session and mimic a real user
            try:
                base_url = f"{urlparse(url).scheme}://{urlparse(url).netloc}"
                session.get(base_url, headers=enhanced_headers, timeout=15)
                time.sleep(random.uniform(0.5, 1.5))  # Mimic human browsing
            except:
                pass

            # Now try the actual URL
            headers = enhanced_headers.copy()
            headers["User-Agent"] = ua
            headers["Referer"] = base_url

            resp = session.get(url, headers=headers, timeout=30)
            resp.raise_for_status()
            return resp.text
        except requests.exceptions.HTTPError as e:
            status = getattr(e.response, "status_code", 0)
            if status and status not in (403, 429, 503):
                raise HTTPException(status_code=status, detail=f"Fetch error: {e}")
            last_err = e
        except Exception as e:
            last_err = e

    # Enhanced cloudscraper fallback with extra configuration
    try:
        import cloudscraper
        scraper = cloudscraper.create_scraper(
            browser={
                "browser": "chrome",
                "platform": "windows",
                "mobile": False
            },
            delay=5  # Add delay between requests - we can keep reducing this but when it gets too low, it fails
        )
        # Set additional headers
        scraper.headers.update(enhanced_headers)
        r = scraper.get(url, timeout=45)
        r.raise_for_status()
        return r.text
    except Exception as e:
        last_err = e

    # Enhanced curl_cffi fallback with extra impersonation
    try:
        from curl_cffi import requests as curlreq
        # Try other browser profiles, just in case
        for profile in ["chrome124", "chrome125", "edge125"]:
            try:
                r = curlreq.get(url, impersonate=profile, timeout=45)
                if r.status_code < 400:
                    return r.text
            except:
                continue
        last_err = Exception(f"curl_cffi failed with all profiles")
    except Exception as e:
        last_err = e

    # Trying with Selenium
    try:
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait
        from selenium.webdriver.support import expected_conditions as EC

        options = Options()
        options.add_argument("--headless")
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--disable-blink-features=AutomationControlled")
        options.add_experimental_option("excludeSwitches", ["enable-automation"])
        options.add_experimental_option('useAutomationExtension', False)

        driver = webdriver.Chrome(options=options)
        try:

            driver.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")

            driver.get(url)

            WebDriverWait(driver, 10).until(
                EC.presence_of_element_located((By.TAG_NAME, "body"))
            )
            time.sleep(2)
            return driver.page_source
        finally:
            driver.quit()
    except Exception as e:
        last_err = e

    raise HTTPException(
        status_code=403,
        detail=f"Access forbidden or blocked by anti-bot. Last error: {last_err}",
    )


def fetch_xml(url: str) -> str:
    """
    Fetch XML content, handling Shopify quirks.
    Shopify sitemaps must use plain requests to avoid XML parsing errors.
    """
    # Detect Shopify sitemap
    is_shopify = any(keyword in url for keyword in [
        "sitemap_products", "sitemap_pages", "sitemap_collections", "sitemap_blogs"
    ])

    if is_shopify:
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
        # decode UTF-8 + remove BOM if present
        return resp.content.decode("utf-8-sig").strip()
    else:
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

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
