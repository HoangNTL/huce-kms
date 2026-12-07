import hashlib
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_QUERY_PARAMS: frozenset[str] = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "fbclid",
        "gclid",
        "_ga",
        "ref",
    }
)


def canonicalize_url(url: str) -> str:
    """Single source of truth for URL canonicalization across discovery, crawl, queue, and DB.

    Rules:
    - Lowercase scheme and hostname.
    - Strip default ports (:80 for http, :443 for https); preserve non-default ports.
    - Strip trailing slash unless path is root "/".
    - Remove known tracking query parameters (case-insensitive) and sort remaining params.
    - Drop URL fragment.
    """
    parsed = urlsplit(url.strip())
    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").lower()

    port = parsed.port
    is_default_port = (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    if hostname:
        host_part = f"[{hostname}]" if ":" in hostname else hostname
        netloc = f"{host_part}:{port}" if (port and not is_default_port) else host_part
    else:
        netloc = parsed.netloc.lower()

    path = parsed.path.rstrip("/")
    if not path:
        path = "/"

    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in TRACKING_QUERY_PARAMS
    ]
    sorted_query = urlencode(sorted(filtered_query)) if filtered_query else ""

    return urlunsplit((scheme, netloc, path, sorted_query, ""))


class Deduplicator:
    """Provides canonical URL hashing and content SHA-256 computation."""

    TRACKING_QUERY_PARAMS = TRACKING_QUERY_PARAMS

    @classmethod
    def canonicalize_url(cls, url: str) -> str:
        """Normalize URL using the shared canonicalize_url implementation."""
        return canonicalize_url(url)

    @classmethod
    def hash_url(cls, url: str) -> str:
        """Return 16-character SHA-256 hex digest of the canonicalized URL."""
        canonical = cls.canonicalize_url(url)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

    @classmethod
    def compute_content_hash(cls, content: str) -> str:
        """Return 'sha256:<digest>' for text content."""
        h = hashlib.sha256(content.encode("utf-8")).hexdigest()
        return f"sha256:{h}"
