
import requests
import re
import html
import time
import hashlib
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse, urlunparse
from email.utils import formatdate
from datetime import datetime, timezone

CATEGORY_URL = "https://udn.com/news/cate/6643"
FEED_URL = "https://raw.githubusercontent.com/alcaid77/udn-comment-rss/main/feed.xml"

RSS_TITLE = "联合新闻网 - 评论"
MAX_ITEMS = 60

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8"
}

session = requests.Session()
session.headers.update(HEADERS)


def clean_text(value):
    if not value:
        return ""
    value = html.unescape(str(value))
    value = BeautifulSoup(value, "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", value).strip()


def normalize_url(url):
    url = urljoin(CATEGORY_URL, url)
    parsed = urlparse(url)

    if "udn.com" not in parsed.netloc:
        return ""

    return urlunparse((
        parsed.scheme,
        parsed.netloc,
        parsed.path,
        "",
        "",
        ""
    ))


def get_page(url):
    response = session.get(url, timeout=25)
    response.raise_for_status()
    response.encoding = response.apparent_encoding
    return BeautifulSoup(response.text, "html.parser")


def get_news_links():
    print("正在读取联合新闻网评论栏目...")

    soup = get_page(CATEGORY_URL)
    news = []
    seen = set()

    for a in soup.find_all("a", href=True):
        title = clean_text(a.get_text(" ", strip=True))
        url = normalize_url(a["href"])

        if not url or not title:
            continue

        if "/news/story/" not in url:
            continue

        if url in seen:
            continue

        if len(title) < 4:
            continue

        seen.add(url)

        # 尝试从新闻卡片附近取得现成摘要
        card_summary = ""
        parent = a

        for _ in range(4):
            if parent.parent:
                parent = parent.parent

            text = clean_text(parent.get_text(" ", strip=True))

            if text and len(text) > len(title) + 20:
                candidate = text.replace(title, "", 1).strip()

                if len(candidate) >= 25:
                    card_summary = candidate
                    break

        news.append({
            "title": title,
            "link": url,
            "card_summary": card_summary
        })

    print(f"栏目中找到 {len(news)} 篇新闻")
    return news[:MAX_ITEMS]


def get_meta(soup, *names):
    for name in names:
        tag = soup.find("meta", attrs={"property": name})

        if not tag:
            tag = soup.find("meta", attrs={"name": name})

        if tag and tag.get("content"):
            value = clean_text(tag["content"])
            if value:
                return value

    return ""


def get_jsonld_description(soup):
    import json

    for script in soup.find_all(
        "script", type="application/ld+json"
    ):
        try:
            data = json.loads(script.string or script.get_text())

            objects = data if isinstance(data, list) else [data]

            for obj in objects:
                if not isinstance(obj, dict):
                    continue

                if obj.get("description"):
                    return clean_text(obj["description"])

                graph = obj.get("@graph", [])

                for item in graph:
                    if isinstance(item, dict) and item.get("description"):
                        return clean_text(item["description"])

        except Exception:
            continue

    return ""


def get_article_date(soup):
    date_text = (
        get_meta(
            soup,
            "article:published_time",
            "datePublished",
            "publish_date"
        )
    )

    if not date_text:
        return datetime.now(timezone.utc)

    try:
        date_text = date_text.replace("Z", "+00:00")
        result = datetime.fromisoformat(date_text)

        if result.tzinfo is None:
            result = result.replace(tzinfo=timezone.utc)

        return result.astimezone(timezone.utc)

    except Exception:
        return datetime.now(timezone.utc)


def get_article_body(soup):
    selectors = [
        "section.article-content__editor",
        "div.article-content__editor",
        "section.article-content",
        "div.article-content",
        "article"
    ]

    for selector in selectors:
        container = soup.select_one(selector)

        if not container:
            continue

        paragraphs = []

        for p in container.find_all("p"):
            text = clean_text(p.get_text(" ", strip=True))

            if len(text) >= 15:
                paragraphs.append(text)

        if paragraphs:
            return paragraphs

    return []


def summarize_body(paragraphs):
    text = " ".join(paragraphs)
    text = clean_text(text)

    if not text:
        return ""

    # 按句子切分，综合全文前、中、后部内容
    sentences = re.split(r"(?<=[。！？；])", text)
    sentences = [
        s.strip() for s in sentences
        if len(s.strip()) >= 10
    ]

    if not sentences:
        return text[:260]

    if len(sentences) <= 3:
        return " ".join(sentences)[:320]

    selected = [
        sentences[0],
        sentences[len(sentences) // 2],
        sentences[-1]
    ]

    result = " ".join(selected)

    return result[:320]


def get_summary(soup, card_summary, paragraphs):
    # 第一优先：新闻网页自带的摘要
    summary = get_meta(
        soup,
        "og:description",
        "description",
        "twitter:description"
    )

    if summary and len(summary) > 20:
        return summary

    # 第二优先：JSON-LD 摘要
    summary = get_jsonld_description(soup)

    if summary and len(summary) > 20:
        return summary

    # 第三优先：栏目页面现成摘要
    if card_summary and len(card_summary) > 20:
        return card_summary[:500]

    # 最后才从正文综合概括
    return summarize_body(paragraphs)


def create_rss(items):
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")

    ET.SubElement(channel, "title").text = RSS_TITLE
    ET.SubElement(channel, "link").text = CATEGORY_URL
    ET.SubElement(channel, "description").text = (
        "联合新闻网评论栏目 RSS，包含社论、快评、"
        "专家观点、民意论坛及名家评论等内容。"
    )
    ET.SubElement(channel, "language").text = "zh-TW"
    ET.SubElement(channel, "lastBuildDate").text = formatdate(
        time.time(), usegmt=True
    )

    for item in items:
        node = ET.SubElement(channel, "item")

        ET.SubElement(node, "title").text = item["title"]
        ET.SubElement(node, "link").text = item["link"]
        ET.SubElement(node, "description").text = item["summary"]
        ET.SubElement(node, "guid", isPermaLink="false").text = (
            item["link"]
        )
        ET.SubElement(node, "pubDate").text = formatdate(
            item["date"].timestamp(), usegmt=True
        )

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ")

    tree.write(
        "feed.xml",
        encoding="utf-8",
        xml_declaration=True
    )


def main():
    news_list = get_news_links()
    results = []

    for index, news in enumerate(news_list, 1):
        print(
            f"[{index}/{len(news_list)}] 正在处理："
            f"{news['title']}"
        )

        try:
            soup = get_page(news["link"])

            paragraphs = get_article_body(soup)

            summary = get_summary(
                soup,
                news["card_summary"],
                paragraphs
            )

            if not summary:
                summary = news["title"]

            date = get_article_date(soup)

            results.append({
                "title": news["title"],
                "link": news["link"],
                "summary": summary,
                "date": date
            })

            print(f"  摘要成功：{summary[:65]}")

        except Exception as e:
            print(f"  处理失败：{e}")

        time.sleep(0.3)

    results.sort(
        key=lambda x: x["date"],
        reverse=True
    )

    results = results[:MAX_ITEMS]

    create_rss(results)

    print("--------------------------------")
    print(f"RSS 生成成功，共 {len(results)} 篇文章")
    print("文件：feed.xml")


if __name__ == "__main__":
    main()
