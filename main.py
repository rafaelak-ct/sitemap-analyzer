# --- NEW/UPDATED IMPORTS ---
from typing import Optional, List
import re
from html import escape
from urllib.parse import urljoin, urlparse, parse_qs
import xml.etree.ElementTree as ET
import requests
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse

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
    """
    Fetch any URL using hardened methods (requests, cloudscraper, curl_cffi).
    Shopify sitemaps are handled separately in fetch_xml.
    """
    last_err = None
    uas = [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Version/17.0 Safari/605.1.15",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36 Edg/125.0.0.0",
    ]

    for ua in uas:
        try:
            headers = {
                "User-Agent": ua,
                "Accept": "application/xml,text/xml,application/xhtml+xml,text/html;q=0.9,*/*;q=0.8",
            }
            resp = requests.get(url, headers=headers, timeout=30)
            resp.raise_for_status()
            return resp.text
        except requests.exceptions.HTTPError as e:
            status = getattr(e.response, "status_code", 0)
            if status and status not in (403, 429, 503):
                raise HTTPException(status_code=status, detail=f"Fetch error: {e}")
            last_err = e
        except Exception as e:
            last_err = e

    # cloudscraper fallback
    try:
        import cloudscraper
        scraper = cloudscraper.create_scraper(
            browser={"browser": "chrome", "platform": "windows", "mobile": False}
        )
        r = scraper.get(url, timeout=45)
        r.raise_for_status()
        return r.text
    except Exception as e:
        last_err = e

    # curl_cffi fallback
    try:
        from curl_cffi import requests as curlreq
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

def group_summary_counts(counts: dict[str, int]) -> dict[str, dict[str, int]]:
    sections: dict[str, dict[str, int]] = {
        "Pages": {},
        "Custom Post Types": {},
        "Taxonomies (Categories)": {},
        "Other URL Groups": {},
    }
    post_type_labels = {
        "post": "Blog Posts",
        "blog-posts": "Blog Posts",
        "job": "Jobs",
        "news-release": "News Releases",
        "staff-directory": "Staff Directory",
        "calendar-event": "Calendar Events",
        "faq": "FAQs",
        "faqs": "FAQs",
        "alert": "Alerts",
        "product": "Products",
    }
    taxonomy_labels = {
        "category": "Blog Categories",
        "blog-category": "Blog Categories",
        "job-category": "Job Categories",
        "job-cat": "Job Categories",
        "news-release-category": "News Release Categories",
        "news-release-cat": "News Release Categories",
        "post-tag": "Blog Tags",
        "product-cat": "Product Categories",
        "product-tag": "Product Tags",
    }

    for category, count in counts.items():
        slug = category.replace("_", "-").lower()
        core = re.fullmatch(r"wp-sitemap-(posts|taxonomies)-(.+?)-\d+", slug)
        named = re.fullmatch(r"(.+)-sitemap\d*", slug)
        if core:
            slug = core[2]
        elif named:
            slug = named[1]

        if slug in {"page", "pages"}:
            section, label = "Pages", "Pages"
        elif (core and core[1] == "taxonomies") or (
            not core and (
                slug in taxonomy_labels
                or slug.endswith(("-category", "-categories", "-cat", "-tag", "-tags"))
                or slug in {"categories", "tags"}
            )
        ):
            section = "Taxonomies (Categories)"
            label = taxonomy_labels.get(slug, slug.replace("-", " ").title())
            if slug.endswith("-category") and slug not in taxonomy_labels:
                label = label.removesuffix("Category") + "Categories"
        elif core or named or slug in post_type_labels or slug == "products":
            section = "Custom Post Types"
            label = post_type_labels.get(slug, slug.replace("-", " ").title())
        else:
            section = "Other URL Groups"
            label = slug.replace("-", " ").title()

        rows = sections[section]
        rows[label] = rows.get(label, 0) + count

    return {heading: rows for heading, rows in sections.items() if rows}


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
    request: Request,
    sitemap_url: Optional[str] = Query(None, description="Direct sitemap URL (preferred if known)"),
    domain: Optional[str] = Query(None, description="Domain, used if sitemap_url not provided (e.g., example.com)"),
):
    analysis = analyze(sitemap_url, domain)
    summary_url = request.url_for("sitemap_summary").include_query_params(
        sitemap_url=analysis["sitemap_used"]
    )
    return {
        "sitemap_used": analysis["sitemap_used"],
        "total_urls": analysis["total_urls"],
        "categories": analysis["categories"],
        "summary_url": str(summary_url),
        "urls": analysis["urls"],
    }


def analyze(sitemap_url: Optional[str], domain: Optional[str]):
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
        counts = {category: len(group) for category, group in categories.items()}
        return {
            "sitemap_used": sitemap_to_use,
            "total_urls": len(urls),
            "categories": counts,
            "urls": categories,
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not process sitemap: {e}")


@app.get("/summary", response_class=HTMLResponse, include_in_schema=False)
def sitemap_summary(request: Request, domain: str = "", sitemap_url: str = "") -> HTMLResponse:
    domain = domain.strip()
    sitemap_url = sitemap_url.strip()
    result_html = ""
    status_code = 200
    if domain or sitemap_url:
        try:
            analysis = analyze(sitemap_url=sitemap_url, domain=domain)
        except HTTPException as error:
            status_code = error.status_code
            result_html = f'<p role="alert">{escape(str(error.detail))}</p>'
        else:
            sections = group_summary_counts(analysis["categories"])
            if sections:
                summary_html = "".join(
                    f"<h2>{escape(heading)}</h2><ul>"
                    + "".join(f"<li>{escape(label)}: {count:,}</li>" for label, count in rows.items())
                    + "</ul>"
                    for heading, rows in sections.items()
                )
                result_html = f"""
                    <button type="button" id="copy">Copy summary</button>
                    <span id="status" role="status"></span>
                    <article id="summary">
                        <p><strong>Total URLs: {analysis["total_urls"]:,}</strong></p>
                        {summary_html}
                    </article>
                """
            else:
                result_html = '<p><strong>Total URLs: 0</strong></p><p>No URLs found in the sitemap.</p>'
            json_url = request.url_for("analyze_sitemap").include_query_params(
                sitemap_url=analysis["sitemap_used"]
            )
            result_html += f'<p><a href="{escape(str(json_url))}">View JSON results</a></p>'

    return HTMLResponse(
        f"""<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Sitemap Analyzer</title>
    <style>
        body {{ font: 1rem/1.5 system-ui, sans-serif; margin: 3rem auto; padding: 0 1rem; max-width: 42rem; }}
        h2 {{ font-size: 1.15rem; }}
        label, input {{ display: block; }}
        input {{ box-sizing: border-box; width: 100%; margin: .4rem 0 .75rem; padding: .55rem; font: inherit; }}
        button {{ font: inherit; padding: .35rem .8rem; cursor: pointer; }}
        form {{ margin-bottom: 1.5rem; }}
        #status {{ margin-left: .5rem; }}
    </style>
</head>
<body>
<main>
    <h1>Sitemap Analyzer</h1>
    <form action="summary" method="get">
        <label for="domain">Site URL</label>
        <input id="domain" name="domain" type="text" inputmode="url"
               placeholder="example.com" value="{escape(domain)}">
        <label for="sitemap-url">Sitemap URL (optional, overrides site URL)</label>
        <input id="sitemap-url" name="sitemap_url" type="url"
               placeholder="https://example.com/sitemap_index.xml" value="{escape(sitemap_url)}">
        <button type="submit">Analyze site</button>
    </form>
    {result_html}
</main>
<script>
    document.getElementById("copy")?.addEventListener("click", async () => {{
        const summary = document.getElementById("summary");
        const status = document.getElementById("status");
        const text = Array.from(summary.children, element => element.tagName === "UL"
            ? Array.from(element.children, row => "- " + row.textContent).join("\\n")
            : element.textContent
        ).join("\\n\\n").replace(/(\\S)\\n\\n- /g, "$1\\n- ");
        try {{
            await navigator.clipboard.writeText(text);
            status.textContent = "Copied.";
        }} catch {{
            const range = document.createRange();
            range.selectNodeContents(summary);
            const selection = window.getSelection();
            selection.removeAllRanges();
            selection.addRange(range);
            status.textContent = "Summary selected. Press Command+C or Ctrl+C to copy.";
        }}
    }});
</script>
</body>
</html>""",
        status_code=status_code,
    )
