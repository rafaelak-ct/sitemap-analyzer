from urllib.parse import urljoin, urlparse, parse_qs
import xml.etree.ElementTree as ET
import requests
from fastapi import FastAPI, HTTPException

app = FastAPI()

COMMON_SITEMAP_PATHS = [
    "/sitemap.xml",
    "/sitemap_index.xml",
    "/xmlsitemap.php"
]

def normalize_domain(domain: str) -> str:
    """Ensure domain has a scheme (https) and no trailing slash"""
    domain = domain.strip()
    if not domain.startswith("http://") and not domain.startswith("https://"):
        domain = "https://" + domain
    return domain.rstrip("/")

def fetch_xml(url):
    # Try to look like a real browser
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/115.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "Referer": url,  # Pretend we came from same site
        "Connection": "keep-alive",
    }

    try:
        response = requests.get(
            url,
            headers=headers,
            timeout=15,
            allow_redirects=True  # follow http→https or www→non-www redirects
        )
        response.raise_for_status()
        return response.text

    except requests.exceptions.HTTPError as e:
        # Retry with a different User-Agent if 403 Forbidden
        if response.status_code == 403:
            alt_headers = headers.copy()
            alt_headers["User-Agent"] = (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) "
                "Version/15.1 Safari/605.1.15"
            )
            try:
                alt_response = requests.get(url, headers=alt_headers, timeout=15)
                alt_response.raise_for_status()
                return alt_response.text
            except Exception as e2:
                raise HTTPException(status_code=403, detail=f"Access forbidden: {e2}")
        raise HTTPException(status_code=response.status_code, detail=str(e))

    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Fetch error: {e}")

def infer_category_from_url(url):
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)

    # BigCommerce style
    if "type" in qs:
        return qs["type"][0].lower()

    # Shopify or path-based guessing
    path = parsed.path.lower()

    # Remove query parameters and trailing slashes
    filename = path.rstrip("/").split("/")[-1]  # e.g., post-sitemap.xml
    if filename.endswith(".xml"):
        category_name = filename.replace(".xml", "")  # e.g., post-sitemap
        return category_name
    else:
        # fallback
        if "/blog" in path or "post" in path:
            return "blog_posts"
        elif "/product" in path:
            return "products"
        elif "/category" in path or "/collection" in path:
            return "categories"
        elif "/page" in path:
            return "pages"
        else:
            return "others"

def parse_sitemap(sitemap_url):
    xml_content = fetch_xml(sitemap_url)
    root = ET.fromstring(xml_content)
    urls = []

    if "sitemapindex" in root.tag.lower():
        # Recursive: parse each child sitemap
        for sitemap in root.findall("{*}sitemap"):
            loc_elem = sitemap.find("{*}loc")
            if loc_elem is not None and loc_elem.text:
                child_url = loc_elem.text
                try:
                    child_category = infer_category_from_url(child_url)
                    child_urls = parse_sitemap(child_url)
                    for u, _ in child_urls:
                        urls.append((u, child_category))
                except:
                    pass

    elif "urlset" in root.tag.lower():
        for url_elem in root.findall("{*}url"):
            loc_elem = url_elem.find("{*}loc")
            if loc_elem is not None and loc_elem.text:
                urls.append((loc_elem.text, infer_category_from_url(loc_elem.text)))

    else:
        # Fallback: any <loc> inside
        for loc_elem in root.findall(".//{*}loc"):
            if loc_elem.text:
                urls.append((loc_elem.text, infer_category_from_url(loc_elem.text)))

    return urls

def categorize_urls(urls_with_category):
    categories = {}
    for url, cat in urls_with_category:
        if cat not in categories:
            categories[cat] = []
        categories[cat].append(url)
    return categories

def find_sitemap(domain: str):
    domain = normalize_domain(domain)
    for path in COMMON_SITEMAP_PATHS:
        url = urljoin(domain, path)
        try:
            fetch_xml(url)
            return url
        except:
            continue
    return None

@app.get("/analyze")
def analyze_sitemap(domain: str, sitemap_url: str = None):
    if sitemap_url:
        sitemap_to_use = sitemap_url
    else:
        sitemap_to_use = find_sitemap(domain)
        if not sitemap_to_use:
            raise HTTPException(
                status_code=400,
                detail="Could not find a sitemap automatically. Provide sitemap_url."
            )

    try:
        urls = parse_sitemap(sitemap_to_use)
        categories = categorize_urls(urls)
        return {
            "sitemap_used": sitemap_to_use,
            "total_urls": len(urls),
            "categories": {k: len(v) for k, v in categories.items()},
            "sample_urls": {k: v[:5] for k, v in categories.items()}
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not process sitemap: {e}")

