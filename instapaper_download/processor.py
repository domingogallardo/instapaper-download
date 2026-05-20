"""Instapaper article download, HTML cleanup, and Markdown conversion."""

from __future__ import annotations

import html
import os
import re
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import IO
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from markdownify import markdownify as markdownify

from instapaper_download.metadata import build_instapaper_front_matter, utc_now_iso


class InstapaperDownloadRegistry:
    """Persistent registry to avoid repeated Instapaper downloads."""

    def __init__(self, path: Path):
        self.path = path
        self.entries: dict[str, dict[str, object]] = {}
        self._batch_depth = 0
        self._dirty = False
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return

        try:
            content = self.path.read_text(encoding="utf-8")
        except OSError:
            return

        for line in content.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            article_id = parts[0].strip()
            timestamp = parts[-1].strip() if len(parts) > 1 else ""
            if article_id:
                self.entries[article_id] = {"timestamp": timestamp}

    def should_skip(self, article_id: str) -> bool:
        return article_id in self.entries

    def mark_downloaded(self, article_id: str) -> None:
        timestamp = datetime.utcnow().isoformat(timespec="seconds") + "Z"
        self.entries[article_id] = {"timestamp": timestamp}
        if self._batch_depth:
            self._dirty = True
        else:
            self._persist()

    @contextmanager
    def batch(self):
        self._batch_depth += 1
        try:
            yield self
        finally:
            self._batch_depth -= 1
            if self._batch_depth == 0 and self._dirty:
                self._persist()
                self._dirty = False

    def _persist(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            f"{article_id}\t{data.get('timestamp') or ''}"
            for article_id, data in self.entries.items()
        ]
        payload = "\n".join(lines) + ("\n" if lines else "")
        self.path.write_text(payload, encoding="utf-8")


class InstapaperProcessor:
    """Download Instapaper HTML, clean it, and convert it to Markdown."""

    def __init__(
        self,
        output_dir: Path,
        *,
        username: str | None = None,
        password: str | None = None,
        registry_path: Path | None = None,
        request_timeout: int = 30,
    ):
        self.output_dir = Path(output_dir)
        self.username = username if username is not None else os.getenv("INSTAPAPER_USERNAME")
        self.password = password if password is not None else os.getenv("INSTAPAPER_PASSWORD")
        self.request_timeout = request_timeout
        self.session: requests.Session | None = None
        self.download_registry = InstapaperDownloadRegistry(
            registry_path or self.output_dir / ".instapaper_downloads.txt"
        )

    def run(self, *, download: bool = True, process: bool = True) -> list[Path]:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        downloaded: list[Path] = []
        if download:
            downloaded = self.download_from_instapaper()
        if process:
            self.process_existing_html()
        return downloaded

    def download_from_instapaper(self, failed_log_path: Path | None = None) -> list[Path]:
        """Download all currently listed Instapaper articles."""
        if not self.username or not self.password:
            raise ValueError("Instapaper credentials are not configured")

        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/605.1.15 (KHTML, like Gecko) "
                    "Version/17.0 Safari/605.1.15"
                ),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            }
        )
        login_response = self._login_instapaper()

        if not self._is_login_successful(login_response):
            raise RuntimeError("Instapaper login failed")

        first_articles, has_more = self._get_article_ids(1)
        if not first_articles:
            print("No Instapaper articles found")
            return []

        failed_log_path = failed_log_path or self.output_dir / "failed.txt"
        downloaded: list[Path] = []
        with failed_log_path.open("a+", encoding="utf-8") as failure_log, self.download_registry.batch():
            downloaded.extend(self._download_articles_pages(first_articles, has_more, failure_log))
        return downloaded

    def _login_instapaper(self):
        assert self.session is not None
        login_url = "https://www.instapaper.com/user/login"
        login_page = self.session.get(login_url, timeout=self.request_timeout)
        login_page.raise_for_status()

        soup = BeautifulSoup(login_page.text, "html.parser")
        login_form = self._find_login_form(soup)
        post_url = urljoin(login_url, login_form.get("action") or login_url)
        payload = self._form_payload(login_form)
        payload.update(
            {
                "username": self.username,
                "password": self.password,
                "keep_logged_in": "yes",
            }
        )

        return self.session.post(
            post_url,
            data=payload,
            headers={"Referer": login_url},
            timeout=self.request_timeout,
        )

    @staticmethod
    def _find_login_form(soup: BeautifulSoup):
        for form in soup.find_all("form"):
            if (form.get("method") or "").lower() != "post":
                continue
            if form.find("input", attrs={"name": "password"}):
                return form
        raise RuntimeError("Instapaper login form not found")

    @staticmethod
    def _form_payload(form) -> dict[str, str]:
        payload: dict[str, str] = {}
        for field in form.find_all("input"):
            name = field.get("name")
            if name:
                payload[name] = field.get("value", "")
        return payload

    def _is_login_successful(self, login_response) -> bool:
        if login_response.status_code >= 400:
            return False
        if "login" in login_response.url:
            return False

        soup = BeautifulSoup(login_response.text, "html.parser")
        if soup.find_all(class_="error"):
            return False
        login_form = soup.find("form")
        if login_form and "login" in login_form.get("action", ""):
            return False
        return True

    def _download_articles_pages(
        self,
        first_articles: list[str],
        has_more: bool,
        failure_log: IO[str],
    ) -> list[Path]:
        downloaded: list[Path] = []
        page = 1
        while has_more or page == 1:
            if page == 1:
                articles = first_articles
            else:
                articles, has_more = self._get_article_ids(page)
            downloaded.extend(self._download_article_batch(articles, failure_log))
            page += 1
        return downloaded

    def _download_article_batch(self, articles: list[str], failure_log: IO[str]) -> list[Path]:
        downloaded: list[Path] = []
        for article_id in articles:
            if self.download_registry.should_skip(article_id):
                print(f"{article_id}: already downloaded")
                continue

            start = time.time()
            try:
                path = self.download_article(article_id)
                self.download_registry.mark_downloaded(article_id)
                downloaded.append(path)
                duration = time.time() - start
                print(f"{article_id}: saved {path.name} in {round(duration, 2)} seconds")
            except Exception as exc:
                print(f"{article_id}: failed")
                failure_log.write(f"{article_id}\t{exc}\n")
                failure_log.flush()
        return downloaded

    def _get_article_ids(self, page: int = 1) -> tuple[list[str], bool]:
        assert self.session is not None
        response = self.session.get(f"https://www.instapaper.com/u/{page}", timeout=self.request_timeout)
        response.raise_for_status()

        soup = BeautifulSoup(response.text, "html.parser")
        container = soup.find(id="article_list")
        if not container:
            return [], False

        items: list[str] = []
        for article in container.find_all("article"):
            article_id = (article.get("id") or "").replace("article_", "").strip()
            if article_id:
                items.append(article_id)

        has_more = soup.find(class_="paginate_older") is not None
        return items, has_more

    def download_article(self, article_id: str) -> Path:
        """Download a single Instapaper reader page as standalone HTML."""
        assert self.session is not None
        response = self.session.get(
            f"https://www.instapaper.com/read/{article_id}",
            timeout=self.request_timeout,
        )
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")

        titlebar = soup.find(id="titlebar")
        title_el = titlebar.find("h1") if titlebar else None
        raw_title = (
            title_el.get_text(" ", strip=True)
            if title_el
            else (soup.title.string.strip() if soup.title and soup.title.string else f"Instapaper {article_id}")
        )
        origin = titlebar.find(class_="origin_line") if titlebar else None
        story = soup.find(id="story")
        content = story.decode_contents() if story else ""

        filename_stem = self._safe_filename_stem(raw_title) or f"Instapaper {article_id}"
        file_path = self._unique_path(self.output_dir / self._truncate_filename(filename_stem, ".html"))
        html_content = self.build_article_html(
            title=raw_title,
            origin_html=str(origin) if origin else "",
            article_id=article_id,
            html_generated_at=utc_now_iso(),
            content=content,
        )
        file_path.write_text(html_content, encoding="utf-8")
        return file_path

    def build_article_html(
        self,
        *,
        title: str,
        origin_html: str,
        article_id: str,
        html_generated_at: str,
        content: str,
    ) -> str:
        safe_article_id = html.escape(article_id, quote=True)
        safe_html_generated_at = html.escape(html_generated_at, quote=True)
        safe_title = html.escape(title)
        return (
            "<!DOCTYPE html>\n"
            "<html>\n"
            "<head>\n"
            '<meta charset="UTF-8">\n'
            '<meta name="docflow-source" content="instapaper">\n'
            f'<meta name="docflow-instapaper-id" content="{safe_article_id}">\n'
            f'<meta name="docflow-html-generated-at" content="{safe_html_generated_at}">\n'
            f"<title>{safe_title}</title>\n"
            "</head>\n"
            "<body>\n"
            f"<h1>{safe_title}</h1>\n"
            f"<div id=\"origin\">{origin_html} &middot; {safe_article_id}</div>\n"
            f"{content}\n"
            "</body>\n"
            "</html>"
        )

    def process_existing_html(self) -> list[Path]:
        """Clean HTML files and convert Instapaper HTML files to Markdown."""
        converted: list[Path] = []
        html_files = list(self.iter_html_files())
        if not html_files:
            print("No HTML files found")
            return converted

        for html_file in html_files:
            self.fix_html_encoding(html_file)
            self.reduce_image_widths(html_file)
            self.add_reader_css(html_file)
            if self.is_instapaper_html(html_file) and not html_file.with_suffix(".md").exists():
                converted.append(self.convert_html_to_markdown(html_file))
        return converted

    def iter_html_files(self):
        for path in self.output_dir.rglob("*"):
            if path.is_file() and path.suffix.lower() in {".html", ".htm"}:
                yield path

    def convert_html_to_markdown(self, html_file: Path) -> Path:
        html_content = html_file.read_text(encoding="utf-8", errors="replace")
        soup = BeautifulSoup(html_content, "html.parser")

        title = ""
        if soup.title and soup.title.string:
            title = soup.title.string.strip()
        h1 = soup.find("h1")
        if not title and h1:
            title = h1.get_text(" ", strip=True)

        instapaper_id = ""
        meta_id = soup.find("meta", attrs={"name": "docflow-instapaper-id"})
        if meta_id:
            instapaper_id = str(meta_id.get("content", "")).strip()

        html_generated_at = ""
        meta_generated = soup.find("meta", attrs={"name": "docflow-html-generated-at"})
        if meta_generated:
            html_generated_at = str(meta_generated.get("content", "")).strip()

        source_name = ""
        origin = soup.find(id="origin")
        if origin:
            source_name = origin.get_text(" ", strip=True).split("·", 1)[0].strip()

        markdown_body = markdownify(html_content, heading_style="ATX").strip() + "\n"
        markdown_content = build_instapaper_front_matter(
            title=title,
            instapaper_id=instapaper_id,
            source_name=source_name,
            html_generated_at=html_generated_at,
            markdown_body=markdown_body,
        ) + markdown_body

        md_file = html_file.with_suffix(".md")
        md_file.write_text(markdown_content, encoding="utf-8")
        print(f"Markdown saved: {md_file}")
        return md_file

    def fix_html_encoding(self, html_file: Path) -> None:
        content = html_file.read_text(encoding="utf-8", errors="replace")
        if self._has_charset_meta(content):
            return
        html_file.write_text(self._insert_charset_meta(content, "utf-8"), encoding="utf-8")

    def reduce_image_widths(self, html_file: Path, *, max_width: int = 300) -> None:
        soup = BeautifulSoup(html_file.read_text(encoding="utf-8", errors="replace"), "html.parser")
        modified = False
        for img in soup.find_all("img"):
            width_attr = img.get("width")
            if not width_attr:
                continue
            try:
                width = int(str(width_attr).strip())
            except ValueError:
                continue
            if width > max_width:
                img["width"] = str(max_width)
                img.attrs.pop("height", None)
                modified = True

        if modified:
            html_file.write_text(str(soup), encoding="utf-8")

    def add_reader_css(self, html_file: Path) -> None:
        soup = BeautifulSoup(html_file.read_text(encoding="utf-8", errors="replace"), "html.parser")
        if soup.html is None:
            html_tag = soup.new_tag("html")
            html_tag.extend(list(soup.contents))
            soup.clear()
            soup.append(html_tag)
        if soup.head is None:
            soup.html.insert(0, soup.new_tag("head"))

        css = (
            "body { margin-left: 6%; margin-right: 6%; background: #fff; color: #111; "
            "font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; "
            "line-height: 1.55; }\n"
            "img { max-width: 300px; height: auto; }\n"
            "pre { white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; max-width: 100%; }"
        )
        style_tag = soup.head.find("style", attrs={"data-instapaper-download": "reader"})
        if style_tag is None:
            style_tag = soup.new_tag("style")
            style_tag["data-instapaper-download"] = "reader"
            soup.head.append(style_tag)
        style_tag.string = css
        html_file.write_text(str(soup).replace("<br/>", "<br>").replace("<br />", "<br>"), encoding="utf-8")

    def is_instapaper_html(self, path: Path) -> bool:
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
            soup = BeautifulSoup(content, "html.parser")
        except OSError:
            return False
        meta = soup.find("meta", attrs={"name": "docflow-source"})
        return bool(meta and str(meta.get("content", "")).strip().lower() == "instapaper")

    @staticmethod
    def _has_charset_meta(content: str) -> bool:
        charset_regex = re.compile(
            r'<meta\s+[^>]*charset\s*=|<meta\s+[^>]*http-equiv=["\']Content-Type["\'][^>]*charset=',
            re.IGNORECASE,
        )
        return charset_regex.search(content) is not None

    @staticmethod
    def _insert_charset_meta(content: str, encoding: str) -> str:
        head_tag = re.search(r"<head[^>]*>", content, re.IGNORECASE)
        meta_tag = f'<meta charset="{encoding}">\n'
        if head_tag:
            insert_pos = head_tag.end()
            return content[:insert_pos] + "\n" + meta_tag + content[insert_pos:]
        return meta_tag + content

    @staticmethod
    def _safe_filename_stem(name: str) -> str:
        return "".join(c for c in name if c.isalpha() or c.isdigit() or c == " ").strip()

    @staticmethod
    def _truncate_filename(name: str, extension: str, max_length: int = 200) -> str:
        total_length = len(name) + len(extension) + 1
        if total_length > max_length:
            name = name[: max_length - len(extension) - 1]
        return name + extension

    @staticmethod
    def _unique_path(path: Path) -> Path:
        if not path.exists():
            return path
        stem = path.stem
        suffix = path.suffix
        parent = path.parent
        counter = 2
        while True:
            candidate = parent / f"{stem}-{counter}{suffix}"
            if not candidate.exists():
                return candidate
            counter += 1
