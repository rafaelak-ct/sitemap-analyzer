from fastapi import FastAPI, HTTPException
import requests
import xml.etree.ElementTree as ET
from urllib.parse import urljoin, urlparse

app = FastAPI()

def fetch_xml(url):
    try:
        response = requests.get(url, timeout=10)
        response.raise_for_status()
        return response.text
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

def parse_sitemap(sitemap_url):
    xml_content = fetch_xml(sitemap_url)
    root = ET.fromstring(xml_content)
    urls = []

    if "sitemapindex" in root.tag.lower():
        for sitemap in root.findall("{*}sitemap"):
            loc = sitemap.find("{*}loc").text
            try:
                # Try parsing as another sitemap
                urls.extend(parse_sitemap(loc))
            except:
                # If not XML, just ignore
                pass

    elif "urlset" in root.tag.lower():
        for url in root.findall("{*}url"):
            loc = url.find("{*}loc").text
            urls.append(loc)

    return urls

def categorize_urls(urls):
    categories = {"pages": [], "blog_posts": [], "products": [], "categories": [], "others": []}
    for url in urls:
        path = urlparse(url).path.lower()
        if "/blog" in path:
            categories["blog_posts"].append(url)
        elif "/product" in path:
            categories["products"].append(url)
        elif "/category" in path:
            categories["categories"].append(url)
        else:
            categories["pages"].append(url)
    return categories

@app.get("/analyze")
def analyze_sitemap(domain: str):
    sitemap_url = urljoin(domain, "/sitemap.xml")
    try:
        urls = parse_sitemap(sitemap_url)
        categories = categorize_urls(urls)
        return {
            "total_urls": len(urls),
            "categories": {k: len(v) for k, v in categories.items()},
            "sample_urls": {k: v[:5] for k, v in categories.items()}
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not process sitemap: {e}")
