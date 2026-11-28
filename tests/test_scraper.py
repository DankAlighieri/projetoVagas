import asyncio

from app import database as db
from app import scraper
from app.scraper import FetchedPage

HTML = """
<html><head><title>Estágio em Desenvolvimento Python | ACME</title>
<script>var x = 1;</script><style>.a{}</style></head>
<body><nav><a href="/login">Entrar</a></nav>
<h1>Estágio em Desenvolvimento Python</h1>
<p>A <b>ACME</b> busca estagiário para atuar com <a href="https://acme.com/stack">Python</a> e FastAPI.</p>
<ul><li>Python</li><li>SQL</li></ul>
<a href="/vagas/12345-estagio-dev">Outra vaga</a>
<a href="https://www.acme.com/vagas/9876/backend">Backend</a>
<a href="/privacidade">Privacidade</a>
<footer>Rodapé ignorado</footer>
</body></html>
"""


def test_html_to_markdown_strips_noise():
    md, title, links = scraper.html_to_markdown(HTML, "https://www.acme.com/busca/vagas")
    md = scraper.clean_markdown(md)
    assert title.startswith("Estágio em Desenvolvimento Python")
    assert "# Estágio em Desenvolvimento Python" in md
    assert "- Python" in md and "**ACME**" in md
    assert "var x" not in md and "Rodapé" not in md and "Entrar" not in md
    assert "https://www.acme.com/vagas/12345-estagio-dev" in links


def test_clean_markdown_removes_images_and_link_urls():
    md = "![logo](https://x/logo.png)\nVeja [a vaga](https://x/vaga?id=1) agora\n\n\n\n<div>fim</div>"
    assert scraper.clean_markdown(md) == "Veja a vaga agora\n\nfim"


def test_content_hash_ignores_layout_differences():
    a = scraper.content_hash("# Vaga\n\n**Python**  e SQL")
    b = scraper.content_hash("vaga python e sql")
    assert a == b and len(a) == 64
    assert a != scraper.content_hash("vaga java e sql")


def test_extract_job_links_filters_and_dedups():
    page = FetchedPage(
        url="s", final_url="https://www.acme.com/busca/vagas", title="", markdown="",
        links=[
            "https://www.acme.com/vagas/12345-estagio-dev",
            "https://www.acme.com/vagas/12345-estagio-dev#top",
            "https://www.acme.com/vagas/9876/backend",
            "https://www.acme.com/privacidade",
            "https://www.acme.com/login?next=/vagas/1",
            "https://outro-site.io/jobs/555/x",
            "https://empresa.gupy.io/jobs/4242",
            "https://www.acme.com/busca/vagas",
        ],
    )
    links = scraper.extract_job_links(page, page.final_url)
    assert links == [
        "https://www.acme.com/vagas/12345-estagio-dev",
        "https://www.acme.com/vagas/9876/backend",
        "https://empresa.gupy.io/jobs/4242",
    ]


def test_base_domain():
    assert scraper._base_domain("vagas.empresa.com.br") == "empresa.com.br"
    assert scraper._base_domain("www.gupy.io") == "gupy.io"


def test_ingest_dedup_by_url_and_hash(db_path, monkeypatch):
    body = "Vaga de estágio em Python com FastAPI e SQL. " * 10

    async def fake_fetch(url, prefer_browser=True):
        return FetchedPage(url=url, final_url=url, title="Estágio", markdown=body, engine="fake")

    monkeypatch.setattr(scraper, "fetch_page", fake_fetch)
    first = asyncio.run(scraper.ingest_url("https://a.com/vagas/1", db_path=db_path))
    same_url = asyncio.run(scraper.ingest_url("https://a.com/vagas/1/", db_path=db_path))
    same_content = asyncio.run(scraper.ingest_url("https://b.com/jobs/2", db_path=db_path))
    assert first.created and first.job_id
    assert same_url.skipped_reason == "URL já coletada"
    assert same_content.job_id == first.job_id and not same_content.created
    assert len(db.list_jobs(db_path=db_path)) == 1


def test_ingest_batch_with_search(db_path, monkeypatch):
    async def fake_fetch(url, prefer_browser=True):
        if "busca" in url:
            return FetchedPage(url=url, final_url=url, title="", markdown="x" * 300,
                               links=["https://acme.com/vagas/111/a", "https://acme.com/vagas/222/b"])
        return FetchedPage(url=url, final_url=url, title=url, markdown=f"Descrição única {url} " * 20)

    monkeypatch.setattr(scraper, "fetch_page", fake_fetch)
    events = []
    results = scraper.run_async(
        scraper.ingest_batch(
            ["https://acme.com/vagas/111/a"], ["https://acme.com/busca"],
            progress=lambda msg, res: events.append(msg), db_path=db_path,
        )
    )
    assert [r.created for r in results] == [True, True]  # 111 deduplicada entre lista e busca
    assert any("2 links encontrados" in e for e in events)
