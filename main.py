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

def infer_category_from_url(url):
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)

    # BigCommerce / query param style
    if "type" in qs:
        return qs["type"][0].lower()

    path = parsed.path.lower()

    # Shopify / other common keywords
    if "/blog" in path or "post" in path:
        return "blog_posts"
    elif "/product" in path:
        return "products"
    elif "/category" in path or "/collection" in path:
        return "categories"
    elif "/page" in path:
        return "pages"

    # WordPress sitemap types
    elif "post-sitemap" in path:
        return "blog_posts"
    elif "page-sitemap" in path:
        return "pages"
    elif "product-sitemap" in path:
        return "products"
    elif "category-sitemap" in path or "product_cat-sitemap" in path:
        return "categories"
    elif "post_tag-sitemap" in path:
        return "tags"
    elif "brand-sitemap" in path or "product_brand-sitemap" in path:
        return "brands"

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
    categories = {
        "pages": [],
        "blog_posts": [],
        "products": [],
        "categories": [],
        "tags": [],
        "brands": [],
        "others": []
    }
    for url, cat in urls_with_category:
        if cat in categories:
            categories[cat].append(url)
        else:
            categories["others"].append(url)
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

