import csv
import json
import re
import time
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse, parse_qs
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
HOMEPAGE_URL = "https://api.xiaoheihe.cn/wiki/get_homepage_info_for_app/?wiki_id=814380"
HOME_JSON = ROOT / "xhh_sekiro_home_content.json"
OUT_DIR = ROOT / "sekiro_kb"
DOCS_DIR = OUT_DIR / "docs"
RAW_DIR = OUT_DIR / "raw_articles"
MANIFEST = OUT_DIR / "manifest.json"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Referer": HOMEPAGE_URL,
}


def clean_filename(value: str, max_len: int = 80) -> str:
    value = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", value).strip(" ._")
    return value[:max_len] or "未命名"


def normalize_space(text: str) -> str:
    text = unescape(text)
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


class ArticleTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_article = False
        self.in_content = False
        self.skip_depth = 0
        self.parts: list[str] = []
        self.link_stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_dict = {k: v or "" for k, v in attrs}
        class_name = attrs_dict.get("class", "")
        if tag == "div" and "article-content" in class_name:
            self.in_content = True
            self.in_article = True
            self.parts.append("\n")
            return
        if not self.in_content:
            return
        if tag in {"script", "style", "svg", "noscript"}:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if tag in {"h1", "h2"}:
            self.parts.append("\n\n## ")
        elif tag in {"h3", "h4"}:
            self.parts.append("\n\n### ")
        elif tag in {"p", "div", "section", "article"}:
            self.parts.append("\n")
        elif tag == "br":
            self.parts.append("\n")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag == "tr":
            self.parts.append("\n")
        elif tag in {"td", "th"}:
            self.parts.append(" | ")
        elif tag == "a":
            href = attrs_dict.get("href", "").strip()
            self.link_stack.append(href)
        elif tag == "img":
            alt = attrs_dict.get("alt") or attrs_dict.get("title") or ""
            if alt and alt != "请输入图片描述":
                self.parts.append(f"[图片：{alt}]")

    def handle_endtag(self, tag: str) -> None:
        if not self.in_content:
            return
        if tag in {"script", "style", "svg", "noscript"} and self.skip_depth:
            self.skip_depth -= 1
            return
        if self.skip_depth:
            return
        if tag == "div" and self.in_article:
            # The parser cannot reliably know whether this closes article-content, so keep parsing;
            # trailing page chrome is removed later by text cleanup.
            pass
        if tag in {"h1", "h2", "h3", "h4", "p", "li", "tr"}:
            self.parts.append("\n")
        elif tag == "a" and self.link_stack:
            self.link_stack.pop()

    def handle_data(self, data: str) -> None:
        if self.in_content and not self.skip_depth:
            text = normalize_space(data)
            if text and text not in {"请输入图片描述", "目录"}:
                self.parts.append(text)

    def text(self) -> str:
        text = "".join(self.parts)
        text = re.sub(r"\n[ \t|]+\n", "\n", text)
        text = re.sub(r"[ \t]*\|[ \t]*\|[ \t]*", " | ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = re.sub(r"(?m)^##\s*$", "", text)
        text = re.sub(r"(?m)^###\s*$", "", text)
        return normalize_space(text)


def extract_title(html: str, fallback: str) -> str:
    match = re.search(r'<div class="title">\s*<span[^>]*></span>\s*<span>(.*?)</span>', html, re.S)
    if not match:
        match = re.search(r"<title>(.*?)</title>", html, re.S)
    if match:
        title = normalize_space(re.sub(r"<[^>]+>", "", match.group(1)))
        return title or fallback
    return fallback


def fetch(url: str, retries: int = 3) -> str:
    request = Request(url, headers=HEADERS)
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            with urlopen(request, timeout=40) as response:
                data = response.read()
                charset = response.headers.get_content_charset() or "utf-8"
                return data.decode(charset, errors="replace")
        except (HTTPError, URLError, TimeoutError) as exc:
            last_error = exc
            time.sleep(1.5 + attempt)
    raise RuntimeError(f"fetch failed: {url} ({last_error})")


def load_home_data() -> dict:
    if HOME_JSON.exists():
        payload = HOME_JSON.read_text(encoding="utf-8-sig")
    else:
        payload = fetch(HOMEPAGE_URL)
        HOME_JSON.write_text(payload, encoding="utf-8")
    return json.loads(payload)


def parse_entries() -> list[dict]:
    data = load_home_data()
    entries: list[dict] = []
    seen: set[str] = set()
    for chunk in data["result"]["chunk"]:
        for block in chunk.get("block", []):
            for tag in block.get("tag_list", []):
                for entry in tag.get("block_entries", []):
                    url = entry.get("entry_url") or ""
                    article_id = str(entry.get("article_id") or "")
                    if not article_id and url:
                        article_id = parse_qs(urlparse(url).query).get("article_id", [""])[0]
                    key = article_id or f"{block.get('block_title')}::{entry.get('entry_name')}"
                    if key in seen:
                        continue
                    seen.add(key)
                    entries.append(
                        {
                            "block": block.get("block_title") or "未分类",
                            "tag": tag.get("tag_name") or "未分类",
                            "name": entry.get("entry_name") or "未命名词条",
                            "desc": entry.get("entry_desc") or "",
                            "url": url,
                            "article_id": article_id,
                            "article_type": entry.get("article_type"),
                            "img": (entry.get("entry_img") or "").strip(),
                        }
                    )
    return entries


def write_doc(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def main() -> None:
    OUT_DIR.mkdir(exist_ok=True)
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)

    entries = parse_entries()
    grouped: dict[str, list[dict]] = {}
    manifest_entries: list[dict] = []

    for index, entry in enumerate(entries, 1):
        block = entry["block"]
        grouped.setdefault(block, [])
        raw_path = RAW_DIR / f"{index:03d}_{clean_filename(entry['name'])}.html"
        body_text = ""
        error = ""
        if entry["url"]:
            try:
                html = fetch(entry["url"])
                raw_path.write_text(html, encoding="utf-8")
                parser = ArticleTextParser()
                parser.feed(html)
                body_text = parser.text()
                entry["title"] = extract_title(html, entry["name"])
            except Exception as exc:
                error = str(exc)
                entry["title"] = entry["name"]
        else:
            entry["title"] = entry["name"]
            error = "missing url"

        if not body_text:
            body_text = normalize_space(entry.get("desc") or "")
        if not body_text:
            body_text = "该词条在目录中存在，但正文未能从页面中提取。"

        entry_doc = {
            **entry,
            "text": body_text,
            "error": error,
        }
        grouped[block].append(entry_doc)
        manifest_entries.append(
            {
                "index": index,
                "block": block,
                "tag": entry["tag"],
                "name": entry["name"],
                "title": entry["title"],
                "url": entry["url"],
                "article_id": entry["article_id"],
                "chars": len(body_text),
                "error": error,
            }
        )
        print(f"[{index:03d}/{len(entries)}] {block} / {entry['tag']} / {entry['name']} ({len(body_text)} chars)")
        time.sleep(0.12)

    index_lines = [
        "# 只狼：影逝二度 小黑盒百科知识库目录",
        "",
        "资料来源：小黑盒《只狼：影逝二度》百科（wiki_id=814380）。",
        "用途：本地 Dify 知识库问答机器人。",
        "",
        f"共整理词条：{len(manifest_entries)} 个。",
        "",
        "## 栏目统计",
        "",
    ]
    for block, items in sorted(grouped.items(), key=lambda item: (-len(item[1]), item[0])):
        index_lines.append(f"- {block}：{len(items)} 个词条")
    index_lines.extend(["", "## 词条清单", ""])
    for item in manifest_entries:
        index_lines.append(f"- [{item['block']} / {item['tag']}] {item['title']} - {item['url']}")
    write_doc(DOCS_DIR / "00_只狼百科目录.md", "\n".join(index_lines) + "\n")

    doc_files: list[str] = [str(DOCS_DIR / "00_只狼百科目录.md")]
    for block_index, (block, items) in enumerate(sorted(grouped.items()), 1):
        lines = [
            f"# 只狼：影逝二度 - {block}",
            "",
            "资料来源：小黑盒《只狼：影逝二度》百科（wiki_id=814380）。",
            "本文档为本地知识库整理文件，保留词条来源链接以便核对。",
            "",
        ]
        for item in items:
            lines.extend(
                [
                    f"## {item['title']}",
                    "",
                    f"- 原始词条名：{item['name']}",
                    f"- 栏目：{item['block']}",
                    f"- 标签：{item['tag']}",
                    f"- 来源链接：{item['url']}",
                    f"- 词条 ID：{item['article_id']}",
                    "",
                    item["text"],
                    "",
                    "---",
                    "",
                ]
            )
        doc_path = DOCS_DIR / f"{block_index:02d}_{clean_filename(block)}.md"
        write_doc(doc_path, "\n".join(lines))
        doc_files.append(str(doc_path))

    manifest = {
        "source": "小黑盒《只狼：影逝二度》百科",
        "wiki_id": "814380",
        "entry_count": len(manifest_entries),
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "docs": doc_files,
        "entries": manifest_entries,
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    with (OUT_DIR / "entries_manifest.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["index", "block", "tag", "name", "title", "article_id", "chars", "url", "error"],
        )
        writer.writeheader()
        writer.writerows(manifest_entries)

    print(f"\nDone. Docs: {DOCS_DIR}")
    print(f"Manifest: {MANIFEST}")


if __name__ == "__main__":
    main()
