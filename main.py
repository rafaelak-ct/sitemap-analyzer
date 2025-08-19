from fastapi import FastAPI, HTTPException
import requests
import xml.etree.ElementTree as ET
from urllib.parse import urljoin, urlparse

app = FastAPI()

COMMON_SITEMAP_PATHS = [
    "/sitemap.xml",            # default WordPress / Magento / Shopify fallback
    "/sitemap_index.xml",      # WordPress Yoast / All-in-One SEO
    "/xmlsitemap.php"          # BigCommerce
]

def fetch_xml(url):
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/115.0 Safari/537.36"
    }
    try:
        response = requests.get(url, headers=headers, timeout=10)
        response.raise_for_status()
        return response.text
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

def parse_sitemap(sitemap_url):
    xml_content = fetch_xml(sitemap_url)
    root = ET.fromstring(xml_content)
    urls = []
    sitemap_category = "others"

    # Infer category from sitemap URL
    path = urlparse(sitemap_url).path.lower()
    if "post" in path or "blog" in path:
        sitemap_category = "blog_posts"
    elif "product" in path:
        sitemap_category = "products"
    elif "category" in path or "collection" in path:
        sitemap_category = "categories"
    elif "page" in path:
        sitemap_category = "pages"

    # If this is a sitemap index (multiple sitemaps)
    if "sitemapindex" in root.tag.lower():
        for sitemap in root.findall("{*}sitemap"):
            loc = sitemap.find("{*}loc").text
            try:
                urls.extend(parse_sitemap(loc))  # recursive call
            except:
                pass

    # If this is a regular URL set
    elif "urlset" in root.tag.lower():
        for url in root.findall("{*}url"):
            loc_elem = url.find("{*}loc")
            if loc_elem is not None and loc_elem.text:
                urls.append((loc_elem.text, sitemap_category))  # keep category info

    else:
        # Fallback: try to treat any <loc> inside as URL
        for loc in root.findall(".//{*}loc"):
            if loc.text:
                urls.append((loc.text, sitemap_category))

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
        raise HTTPException(status_code=400, detail=f"Could not process sitemap: {e}")
