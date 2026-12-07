from dataclasses import dataclass

import trafilatura
from bs4 import BeautifulSoup, Tag


@dataclass
class CleanedHtmlResult:
    """Output of HTML boilerplate cleaning and main content isolation."""

    main_content_html: str
    soup: BeautifulSoup


class HtmlCleaner:
    """Removes headers, footers, sidebars, navigation, ads and isolates main article content."""

    NOISE_TAGS = [
        "script",
        "style",
        "noscript",
        "header",
        "nav",
        "footer",
        "aside",
        "iframe",
        "form",
        "button",
        "svg",
    ]

    NOISE_SELECTORS = [
        ".sidebar",
        ".widget",
        ".menu",
        ".main-menu",
        ".site-navigation",
        ".nav",
        ".navigation",
        ".navbar",
        ".footer",
        ".footer-area",
        ".footer-top",
        ".footer-bottom",
        "#footer",
        ".header",
        ".header-area",
        ".top-bar",
        ".social",
        ".social-share",
        ".social-media",
        ".share",
        ".banner",
        ".ads",
        ".advertisement",
        ".breadcrumb",
        ".comments",
        "#comments",
        ".related-posts",
        ".related-news",
        ".post-tags",
    ]

    CONTENT_CANDIDATE_SELECTORS = [
        ".bodytext",
        ".post-content-area",
        ".entry-content",
        ".post-content",
        ".article-content",
        ".detail-content",
        ".content-detail",
        ".post-body",
        ".news-detail",
        ".post-detail",
        "article",
        "main",
        "#main-content",
        "#content",
        ".main-content",
    ]

    @classmethod
    def clean_and_isolate_content(cls, html: str, url: str) -> CleanedHtmlResult:
        """Strip boilerplate and return isolated main content DOM."""
        soup = BeautifulSoup(html, "lxml")

        # 1. Remove explicit noise tags (preserving document preview iframes)
        for tag_name in cls.NOISE_TAGS:
            for elem in soup.find_all(tag_name):
                if tag_name == "iframe":
                    src = elem.get("src", "").lower()
                    if "drive.google.com" in src or "docs.google.com" in src:
                        continue
                elem.decompose()

        # 2. Remove noise by selectors
        for selector in cls.NOISE_SELECTORS:
            for elem in soup.select(selector):
                elem.decompose()

        # 3. Locate primary article container via known selectors
        content_element: Tag | None = None
        for selector in cls.CONTENT_CANDIDATE_SELECTORS:
            found = soup.select_one(selector)
            if found:
                content_element = found
                break

        if content_element is not None:
            for attachment_section in soup.select(".news-download-file"):
                if attachment_section not in content_element.descendants:
                    content_element.append(attachment_section)
            cleaned_html = str(content_element)
            return CleanedHtmlResult(
                main_content_html=cleaned_html,
                soup=BeautifulSoup(cleaned_html, "lxml"),
            )

        # 4. Fallback to trafilatura main-content extraction when site layout uses unknown CSS classes
        extracted_html: str | None = None
        try:
            extracted_html = trafilatura.extract(
                html,
                url=url,
                output_format="html",
                include_links=True,
                include_tables=True,
                include_images=True,
            )
        except Exception:
            extracted_html = None

        if extracted_html and len(BeautifulSoup(extracted_html, "lxml").get_text(" ", strip=True)) >= 40:
            isolated_soup = BeautifulSoup(extracted_html, "lxml")
            # Preserve any Google Drive/Docs preview iframes that trafilatura strips
            body_tag = isolated_soup.body or isolated_soup
            for iframe in soup.find_all("iframe"):
                src = str(iframe.get("src", "")).lower()
                if "drive.google.com" in src or "docs.google.com" in src:
                    body_tag.append(iframe)
            cleaned_html = str(body_tag)
            return CleanedHtmlResult(
                main_content_html=cleaned_html,
                soup=BeautifulSoup(cleaned_html, "lxml"),
            )

        fallback_element = soup.body or soup
        cleaned_html = str(fallback_element)
        isolated_soup = BeautifulSoup(cleaned_html, "lxml")

        return CleanedHtmlResult(
            main_content_html=cleaned_html,
            soup=isolated_soup,
        )
