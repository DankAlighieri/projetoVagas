"""Coleta de vagas: página -> Markdown limpo + hash SHA-256 para deduplicação.

Motor principal: ``Crawl4AI`` (Chromium via Playwright, renderiza JavaScript).
Fallback automático: ``httpx`` + conversor HTML->Markdown da stdlib, usado
quando o Crawl4AI não está instalado, o navegador do Playwright não foi
baixado (``python -m playwright install chromium``) ou a renderização falha.

O LLM nunca recebe HTML bruto: só o Markdown normalizado por
``clean_markdown``.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import sys
import unicodedata
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urldefrag, urljoin, urlparse

import httpx

from app import database as db

os.environ.setdefault("CRAWL4AI_NO_CLOUD_NOTICE", "1")

logger = logging.getLogger(__name__)

MAX_MARKDOWN_CHARS = 30_000
MIN_MARKDOWN_CHARS = 200
HTTP_TIMEOUT = 30.0
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

JOB_LINK_KEYWORDS = (
    "vaga", "vagas", "job", "jobs", "estagio", "estágio", "internship", "intern",
    "career", "careers", "carreira", "carreiras", "oportunidade", "oportunidades",
    "position", "positions", "opening", "openings", "trabalhe", "jobs/view",
)
EXCLUDED_LINK_PARTS = (
    "login", "signin", "sign-in", "signup", "sign-up", "cadastro", "register",
    "privacy", "privacidade", "termos", "terms", "cookie", "politica", "policy",
    "help", "ajuda", "faq", "blog", "facebook.com", "twitter.com", "x.com/",
    "instagram.com", "youtube.com", "mailto:", "tel:", "javascript:", "whatsapp",
)
SKIP_EXTENSIONS = (".pdf", ".jpg", ".jpeg", ".png", ".gif", ".svg", ".zip", ".doc", ".docx")


class ScrapeError(RuntimeError):
    """Falha ao obter conteúdo utilizável de uma URL."""


@dataclass
class FetchedPage:
    url: str
    final_url: str
    title: str
    markdown: str
    links: list[str] = field(default_factory=list)
    engine: str = "crawl4ai"


@dataclass
class IngestResult:
    url: str
    job_id: int | None = None
    created: bool = False
    skipped_reason: str | None = None
    error: str | None = None
    source: str = "manual"

    def as_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "job_id": self.job_id,
            "created": self.created,
            "skipped_reason": self.skipped_reason,
            "error": self.error,
            "source": self.source,
        }


ProgressCallback = Callable[[str, IngestResult | None], None]


# --------------------------------------------------------------------------- #
# Normalização e hash
# --------------------------------------------------------------------------- #
_IMG_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK_RE = re.compile(r"\[([^\]]*)\]\((?:[^()]|\([^)]*\))*\)")
_BARE_ANGLE_URL_RE = re.compile(r"<https?://[^>]+>")
_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")
_MULTI_BLANK_RE = re.compile(r"\n{3,}")


def clean_markdown(markdown: str, max_chars: int = MAX_MARKDOWN_CHARS) -> str:
    """Remove imagens, URLs de links, tags HTML residuais e linhas vazias em excesso."""
    text = unicodedata.normalize("NFC", markdown or "")
    text = _IMG_RE.sub("", text)
    text = _LINK_RE.sub(lambda m: m.group(1), text)
    text = _BARE_ANGLE_URL_RE.sub("", text)
    text = _HTML_TAG_RE.sub("", text)
    lines: list[str] = []
    previous = None
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.rstrip()
        stripped = line.strip()
        if stripped in {"*", "-", "|", "#"}:
            continue
        if stripped and stripped == previous:
            continue  # remove linhas repetidas consecutivas (menus duplicados)
        lines.append(line)
        previous = stripped or previous
    text = _MULTI_BLANK_RE.sub("\n\n", "\n".join(lines)).strip()
    if len(text) > max_chars:
        cut = text.rfind("\n", 0, max_chars)
        text = text[: cut if cut > max_chars * 0.8 else max_chars].rstrip() + "\n\n[...conteúdo truncado...]"
    return text


def content_hash(markdown: str) -> str:
    """SHA-256 do conteúdo normalizado (insensível a caixa, espaços e pontuação de layout)."""
    normalized = unicodedata.normalize("NFKC", markdown).casefold()
    normalized = re.sub(r"[\s​]+", " ", normalized)
    normalized = re.sub(r"[*_#>`|]+", "", normalized).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def normalize_url(url: str) -> str:
    url, _ = urldefrag(url.strip())
    parsed = urlparse(url)
    path = parsed.path.rstrip("/") or "/"
    return parsed._replace(scheme=parsed.scheme.lower(), netloc=parsed.netloc.lower(), path=path).geturl()


# --------------------------------------------------------------------------- #
# Fallback: HTML -> Markdown com a stdlib
# --------------------------------------------------------------------------- #
class _HTMLToMarkdown(HTMLParser):
    SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "iframe", "template"}
    BLOCK_TAGS = {"p", "div", "section", "article", "main", "br", "tr", "table", "ul", "ol", "dl", "dd", "dt"}
    VOID_TAGS = {"br", "img", "hr", "meta", "link", "input", "source", "area", "base", "col", "embed", "wbr"}

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.parts: list[str] = []
        self.links: list[str] = []
        self.title = ""
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP_TAGS:
            if tag not in self.VOID_TAGS:
                self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "title":
            self._in_title = True
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.parts.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in {"strong", "b"}:
            self.parts.append("**")
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(urljoin(self.base_url, href))

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if tag == "title":
            self._in_title = False
        elif tag in {"strong", "b"}:
            self.parts.append("**")
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"} or tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
            return
        if self._skip_depth:
            return
        text = re.sub(r"\s+", " ", data)
        if text.strip():
            self.parts.append(text)

    def markdown(self) -> str:
        text = "".join(self.parts)
        text = re.sub(r"[ \t]+\n", "\n", text)
        text = re.sub(r"\*\*\s*\*\*", "", text)
        return text


def html_to_markdown(html: str, base_url: str) -> tuple[str, str, list[str]]:
    parser = _HTMLToMarkdown(base_url)
    parser.feed(html)
    parser.close()
    return parser.markdown(), " ".join(parser.title.split()), parser.links


async def _fetch_with_httpx(url: str) -> FetchedPage:
    headers = {"User-Agent": USER_AGENT, "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8"}
    async with httpx.AsyncClient(follow_redirects=True, timeout=HTTP_TIMEOUT, headers=headers) as client:
        response = await client.get(url)
    if response.status_code >= 400:
        raise ScrapeError(f"HTTP {response.status_code} ao acessar {url}")
    content_type = response.headers.get("content-type", "")
    if "html" not in content_type and "text" not in content_type:
        raise ScrapeError(f"Conteúdo não suportado ({content_type or 'desconhecido'}) em {url}")
    final_url = str(response.url)
    markdown, title, links = html_to_markdown(response.text, final_url)
    return FetchedPage(url=url, final_url=final_url, title=title, markdown=markdown, links=links, engine="httpx")


# --------------------------------------------------------------------------- #
# Motor principal: Crawl4AI
# --------------------------------------------------------------------------- #
def _extract_crawl4ai_markdown(result: Any) -> str:
    md = getattr(result, "markdown", None)
    if md is None:
        return ""
    if isinstance(md, str):
        return md
    fit = getattr(md, "fit_markdown", "") or ""
    raw = getattr(md, "raw_markdown", "") or ""
    # fit_markdown remove boilerplate, mas pode cortar demais em páginas curtas
    return fit if len(fit) >= max(MIN_MARKDOWN_CHARS, len(raw) * 0.25) else raw


def _extract_crawl4ai_links(result: Any, base_url: str) -> list[str]:
    links = getattr(result, "links", None) or {}
    hrefs: list[str] = []
    for group in ("internal", "external"):
        for item in links.get(group, []) or []:
            href = item.get("href") if isinstance(item, dict) else str(item)
            if href:
                hrefs.append(urljoin(base_url, href))
    return hrefs


async def _fetch_with_crawl4ai(url: str) -> FetchedPage:
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig
    from crawl4ai import DefaultMarkdownGenerator

    try:
        from crawl4ai import PruningContentFilterLXML as PruningFilter
    except ImportError:  # versões antigas do Crawl4AI
        from crawl4ai import PruningContentFilter as PruningFilter

    browser_config = BrowserConfig(headless=True, verbose=False, user_agent=USER_AGENT)
    run_config = CrawlerRunConfig(
        cache_mode=CacheMode.BYPASS,
        excluded_tags=["script", "style", "nav", "footer", "header", "form", "noscript", "svg"],
        remove_overlay_elements=True,
        page_timeout=45_000,
        markdown_generator=DefaultMarkdownGenerator(
            content_filter=PruningFilter(threshold=0.45, threshold_type="dynamic"),
            options={"ignore_images": True},
        ),
        verbose=False,
    )
    async with AsyncWebCrawler(config=browser_config) as crawler:
        result = await crawler.arun(url=url, config=run_config)
    if not getattr(result, "success", False):
        raise ScrapeError(getattr(result, "error_message", "") or f"Crawl4AI falhou em {url}")
    final_url = getattr(result, "redirected_url", None) or url
    metadata = getattr(result, "metadata", None) or {}
    return FetchedPage(
        url=url,
        final_url=final_url,
        title=str(metadata.get("title") or "").strip(),
        markdown=_extract_crawl4ai_markdown(result),
        links=_extract_crawl4ai_links(result, final_url),
        engine="crawl4ai",
    )


async def fetch_page(url: str, prefer_browser: bool = True) -> FetchedPage:
    """Busca uma página e devolve Markdown limpo. Tenta Crawl4AI e cai para httpx."""
    errors: list[str] = []
    page: FetchedPage | None = None
    if prefer_browser:
        try:
            page = await _fetch_with_crawl4ai(url)
        except ImportError:
            errors.append("crawl4ai não instalado")
        except Exception as exc:  # navegador ausente, timeout, bloqueio...
            errors.append(f"crawl4ai: {exc}")
            logger.warning("Crawl4AI falhou para %s: %s", url, exc)
        if page is not None and len(page.markdown.strip()) < MIN_MARKDOWN_CHARS:
            errors.append("crawl4ai: conteúdo insuficiente")
            page = None
    if page is None:
        try:
            page = await _fetch_with_httpx(url)
        except ScrapeError as exc:
            errors.append(str(exc))
        except httpx.HTTPError as exc:
            errors.append(f"httpx: {exc.__class__.__name__}: {exc}")
    if page is None:
        raise ScrapeError("; ".join(errors) or f"Falha ao coletar {url}")
    page.markdown = clean_markdown(page.markdown)
    if len(page.markdown) < MIN_MARKDOWN_CHARS:
        raise ScrapeError(
            f"Conteúdo insuficiente em {url} ({len(page.markdown)} caracteres). "
            "A página pode exigir login ou bloquear robôs."
        )
    return page


# --------------------------------------------------------------------------- #
# Ingestão (com deduplicação no SQLite)
# --------------------------------------------------------------------------- #
async def ingest_url(url: str, source: str = "manual", *, db_path=None) -> IngestResult:
    """Coleta uma vaga e grava no SQLite, pulando URLs e conteúdos já conhecidos."""
    normalized = normalize_url(url)
    result = IngestResult(url=normalized, source=source)
    existing = db.get_job_by_url(normalized, db_path=db_path)
    if existing:
        result.job_id = existing["id"]
        result.skipped_reason = "URL já coletada"
        return result
    try:
        page = await fetch_page(normalized)
    except ScrapeError as exc:
        result.error = str(exc)
        return result
    digest = content_hash(page.markdown)
    job_id, created = db.insert_job(
        content_hash=digest,
        markdown=page.markdown,
        url=normalized,
        source=source,
        title=page.title or None,
        db_path=db_path,
    )
    result.job_id = job_id
    result.created = created
    if not created:
        result.skipped_reason = "Conteúdo duplicado (hash SHA-256 já existente)"
    return result


_SECOND_LEVEL = {"com", "org", "net", "gov", "edu", "co", "ac"}


def _base_domain(netloc: str) -> str:
    """Domínio registrável aproximado: ``vagas.empresa.com.br`` -> ``empresa.com.br``."""
    labels = netloc.split(":")[0].lower().split(".")
    if len(labels) >= 3 and labels[-2] in _SECOND_LEVEL and len(labels[-1]) == 2:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def _looks_like_job_link(link: str, search_url: str) -> bool:
    lowered = link.lower()
    if not lowered.startswith(("http://", "https://")):
        return False
    if any(part in lowered for part in EXCLUDED_LINK_PARTS):
        return False
    parsed, origin = urlparse(lowered), urlparse(search_url.lower())
    if parsed.path.endswith(SKIP_EXTENSIONS):
        return False
    if normalize_url(link) == normalize_url(search_url):
        return False
    path_and_query = f"{parsed.path}?{parsed.query}"
    if not any(keyword in path_and_query for keyword in JOB_LINK_KEYWORDS):
        return False
    same_site = _base_domain(parsed.netloc) == _base_domain(origin.netloc)
    # links para portais de vagas conhecidos são aceitos mesmo fora do domínio
    known_board = any(
        board in parsed.netloc
        for board in ("gupy.io", "linkedin.com", "indeed.", "catho.", "vagas.com", "ciee.org",
                      "nube.com", "greenhouse.io", "lever.co", "workable.com", "programathor", "infojobs")
    )
    # caminho deve ser mais específico que a própria página de busca
    deeper = len([p for p in parsed.path.split("/") if p]) >= 2 or bool(re.search(r"\d{3,}", path_and_query))
    return (same_site or known_board) and deeper


def extract_job_links(page: FetchedPage, search_url: str, max_links: int = 15) -> list[str]:
    seen: set[str] = set()
    selected: list[str] = []
    for link in page.links:
        if not _looks_like_job_link(link, search_url):
            continue
        normalized = normalize_url(link)
        if normalized in seen:
            continue
        seen.add(normalized)
        selected.append(normalized)
        if len(selected) >= max_links:
            break
    return selected


async def discover_from_search(search_url: str, max_links: int = 15) -> list[str]:
    """Abre uma página de busca/listagem e retorna links que parecem vagas individuais."""
    page = await fetch_page(search_url)
    return extract_job_links(page, page.final_url or search_url, max_links=max_links)


async def ingest_batch(
    urls: Iterable[str] = (),
    search_urls: Iterable[str] = (),
    *,
    max_links_per_search: int = 15,
    progress: ProgressCallback | None = None,
    should_stop: Callable[[], bool] | None = None,
    db_path=None,
) -> list[IngestResult]:
    """Ingestão em lote: URLs diretas + links descobertos em páginas de busca."""
    notify = progress or (lambda message, result: None)
    targets: list[tuple[str, str]] = [(u, "manual") for u in urls]
    for search_url in search_urls:
        if should_stop and should_stop():
            break
        notify(f"Buscando links em {search_url}", None)
        try:
            found = await discover_from_search(search_url, max_links=max_links_per_search)
        except ScrapeError as exc:
            failed = IngestResult(url=search_url, source="busca", error=f"Busca falhou: {exc}")
            notify(f"Falha na busca {search_url}", failed)
            continue
        notify(f"{len(found)} links encontrados em {search_url}", None)
        targets.extend((link, f"busca:{urlparse(search_url).netloc}") for link in found)

    results: list[IngestResult] = []
    seen: set[str] = set()
    for index, (url, source) in enumerate(targets, start=1):
        if should_stop and should_stop():
            notify("Coleta interrompida pelo usuário", None)
            break
        key = normalize_url(url)
        if key in seen:
            continue
        seen.add(key)
        notify(f"[{index}/{len(targets)}] Coletando {url}", None)
        result = await ingest_url(url, source=source, db_path=db_path)
        results.append(result)
        notify(f"[{index}/{len(targets)}] {_describe(result)}", result)
    return results


def _describe(result: IngestResult) -> str:
    if result.error:
        return f"Erro: {result.error}"
    if result.skipped_reason:
        return f"Ignorada ({result.skipped_reason}) — vaga #{result.job_id}"
    return f"Nova vaga #{result.job_id}"


def run_async(coro: Awaitable[Any]) -> Any:
    """Executa uma corrotina em um loop novo (seguro para threads de background).

    No Windows força o ``ProactorEventLoop``, exigido pelo Playwright para
    criar subprocessos do navegador.
    """
    if sys.platform == "win32":
        loop = asyncio.ProactorEventLoop()
    else:
        loop = asyncio.new_event_loop()
    try:
        asyncio.set_event_loop(loop)
        return loop.run_until_complete(coro)
    finally:
        try:
            loop.run_until_complete(loop.shutdown_asyncgens())
        finally:
            asyncio.set_event_loop(None)
            loop.close()
