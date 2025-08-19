from fastapi import FastAPI, HTTPException
import requests
from lxml import etree
from urllib.parse import urljoin, urlparse
import logging

app = FastAPI()

logging.basicConfig(level=logging.INFO)

COMMON_SITEMAP_PATHS = [
    "/sitemap.xml",            # default WP / Magento / Shopify fallback
    "/sitemap_index.xml",      # WordPress Yoast / All-in-One SEO
    "/xmlsitemap.php"          # BigCommerce
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/115.0 Safari/537.36"
}

def fetch_xml(url):
    logging.info(f"Fetching URL: {url}")
    try:
        response = requests.get(url, headers=HEADERS, timeout=10)
        response.raise_for_status()
        return response.text
    except Exception as e:
        logging.error(f"Error fetching {url}: {e}")
        raise HTTPException(status_code=400, detail=f"Error fetching {url}: {e}")

def parse_sitemap(sitemap_url):
    """Fetch and parse a sitemap (or sitemap index), recursively."""
    xml_content = fetch_xml(sitemap_url)
    try:
        root = etree.fromstring(xml_content.encode("utf-8"))
    except etree.XMLSyntaxError as e:
        logging.error(f"Failed to parse XML at {sitemap_url}: {e}")
        raise HTTPException(status_code=400, detail=f"Invalid XML at {sitemap_url}: {e}")

    urls = []
    sitemap_category = "others"

    # Infer category from sitemap URL path
    path = urlparse(sitemap_url).path.lower()
    if "post" in path or "blog" in path:
        sitemap_category = "blog_posts"
    elif "product" in path:
        sitemap_category = "products"
    elif "category" in path or "collection" in path:
        sitemap_category = "categories"
    elif "page" in path:
        sitemap_category = "pages"

    # Sitemap index (multiple sitemaps)
    if "sitemapindex" in root.tag.lower():
        for sitemap in root.findall(".//{*}sitemap"):
            loc_elem = sitemap.find("{*}loc")
            if loc_elem is not None and loc_elem.text:
                child_sitemap = loc_elem.text.strip()
                logging.info(f"Found child sitemap: {child_sitemap}")
                urls.extend(parse_sitemap(child_sitemap))  # recursive
    # Regular URL set
    elif "urlset" in root.tag.lower():
        for url_elem in root.findall(".//{*}url"):
            loc_elem = url_elem.find("{*}loc")
            if loc_elem is not None and loc_elem.text:
                urls.append((loc_elem.text.strip(), sitemap_category))
    else:
        # Fallback: grab any <loc> tags
        for loc_elem in root.findall(".//{*}loc"):
            if loc_elem.text:
                urls.append((loc_elem.text.strip(), sitemap_category))

    return urls

def categorize_urls(urls_with_category):
    categories = {"pages": [], "blog_posts": [], "products": [], "categories": [], "others": []}
    for url, cat in urls_with_category:
        if cat in categories:
            categories[cat].append(url)
        else:
            categories["others"].append(url)
    return categories

def find_sitemap(domain: str):
    for path in COMMON_SITEMAP_PATHS:
        url = urljoin(domain.rstrip("/"), path)
        try:
            fetch_xml(url)
            logging.info(f"Found sitemap at: {url}")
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
            "total_urls": len(urls),
            "categories": {k: len(v) for k, v in categories.items()},
            "sample_urls": {k: v[:5] for k, v in categories.items()}
        }
    except Exception as e:
        logging.error(f"Error analyzing sitemap: {e}")
        raise HTTPException(status_code=400, detail=f"Could not process sitemap: {e}")
