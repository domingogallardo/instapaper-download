from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from instapaper_download import InstapaperDownloadRegistry, InstapaperProcessor


def test_download_article_writes_instapaper_html_and_convert_markdown(tmp_path: Path):
    read_html = """<!DOCTYPE html>
    <html>
    <head><title>Sample</title></head>
    <body>
      <div id="titlebar">
        <h1>Sample Article</h1>
        <div class="origin_line">Example.com</div>
      </div>
      <div id="story"><p>Body text</p></div>
    </body>
    </html>"""

    processor = InstapaperProcessor(tmp_path, username="user", password="pass")
    response = Mock()
    response.text = read_html
    response.raise_for_status = Mock()
    processor.session = Mock()
    processor.session.get.return_value = response

    html_path = processor.download_article("12345")
    html_text = html_path.read_text(encoding="utf-8")

    assert '<meta name="docflow-source" content="instapaper">' in html_text
    assert '<meta name="docflow-instapaper-id" content="12345">' in html_text
    assert "<title>Sample Article</title>" in html_text

    md_path = processor.convert_html_to_markdown(html_path)
    md_text = md_path.read_text(encoding="utf-8")

    assert md_text.startswith("---\nsource: instapaper\n")
    assert "title: Sample Article" in md_text
    assert "instapaper_id: 12345" in md_text
    assert "source_name: Example.com" in md_text
    assert "instapaper_html_generated_at:" in md_text
    assert "Body text" in md_text
    assert "summary" not in md_text.lower()


def test_download_registry_persistence(tmp_path: Path):
    registry_path = tmp_path / ".instapaper_downloads.txt"
    registry = InstapaperDownloadRegistry(registry_path)

    assert registry.should_skip("abc") is False

    registry.mark_downloaded("abc")
    assert registry.should_skip("abc") is True

    registry_again = InstapaperDownloadRegistry(registry_path)
    assert registry_again.should_skip("abc") is True


def test_download_registry_batch_persists_on_exit(tmp_path: Path):
    registry_path = tmp_path / ".instapaper_downloads.txt"
    registry = InstapaperDownloadRegistry(registry_path)

    with registry.batch():
        registry.mark_downloaded("abc")
        assert not registry_path.exists()

    assert "abc\t" in registry_path.read_text(encoding="utf-8")


def test_download_skips_articles_on_registry(tmp_path: Path):
    processor = InstapaperProcessor(tmp_path, username="user", password="pass")
    processor.download_registry.mark_downloaded("123")

    mock_session = Mock()
    login_response = Mock()
    login_response.status_code = 200
    login_response.url = "https://www.instapaper.com/u/1"
    login_response.text = "<html><body>ok</body></html>"
    mock_session.post.return_value = login_response
    login_page = Mock()
    login_page.text = (
        '<html><body><form method="post" action="/user/login">'
        '<input type="hidden" name="_xsrf" value="token">'
        '<input type="text" name="username">'
        '<input type="password" name="password">'
        "</form></body></html>"
    )
    login_page.raise_for_status = Mock()
    mock_session.get.return_value = login_page

    with patch("instapaper_download.processor.requests.Session", return_value=mock_session):
        processor._get_article_ids = Mock(return_value=(["123"], False))
        processor.download_article = Mock()
        assert processor.download_from_instapaper() == []

    processor.download_article.assert_not_called()


def test_missing_credentials_raise(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("INSTAPAPER_USERNAME", raising=False)
    monkeypatch.delenv("INSTAPAPER_PASSWORD", raising=False)
    processor = InstapaperProcessor(tmp_path)

    with pytest.raises(ValueError, match="credentials"):
        processor.download_from_instapaper()


def test_process_existing_html_cleans_and_converts_instapaper_only(tmp_path: Path):
    instapaper_html = tmp_path / "article.html"
    instapaper_html.write_text(
        """<html>
        <head>
          <meta name="docflow-source" content="instapaper">
          <meta name="docflow-instapaper-id" content="123">
          <title>Article</title>
        </head>
        <body>
          <h1>Article</h1>
          <div id="origin">Example.com &middot; 123</div>
          <p><img src="http://example.com/big.jpg" width="800" height="600"></p>
        </body>
        </html>""",
        encoding="utf-8",
    )
    other_html = tmp_path / "other.html"
    other_html.write_text("<html><head><title>Other</title></head><body>Other</body></html>", encoding="utf-8")

    processor = InstapaperProcessor(tmp_path)
    converted = processor.process_existing_html()

    assert converted == [instapaper_html.with_suffix(".md")]
    updated_html = instapaper_html.read_text(encoding="utf-8")
    assert 'charset="utf-8"' in updated_html
    assert 'width="300"' in updated_html
    assert 'height="600"' not in updated_html
    assert "data-instapaper-download" in updated_html
    assert instapaper_html.with_suffix(".md").exists()
    assert not other_html.with_suffix(".md").exists()


def test_build_article_html_escapes_title(tmp_path: Path):
    processor = InstapaperProcessor(tmp_path)

    html = processor.build_article_html(
        title='A "quoted" <title>',
        origin_html="",
        article_id="123",
        html_generated_at="2026-01-01T00:00:00Z",
        content="<p>Body</p>",
    )

    assert "<title>A &quot;quoted&quot; &lt;title&gt;</title>" in html
    assert "<h1>A &quot;quoted&quot; &lt;title&gt;</h1>" in html
