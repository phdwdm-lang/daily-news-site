"""Compare the current edition's actual records to their own rendered cards."""
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
import re
import sys
from urllib.parse import quote, urlsplit


class Node:
    def __init__(self, tag="", attrs=()):
        self.tag = tag
        self.attrs = dict(attrs)
        self.children = []

    def nodes(self, tag=None, *, cls=None, ident=None):
        for item in self.children:
            if isinstance(item, Node):
                if ((not tag or tag == item.tag) and (not ident or item.attrs.get("id") == ident)
                        and (not cls or cls in item.attrs.get("class", "").split())):
                    yield item
                yield from item.nodes(tag, cls=cls, ident=ident)

    def text(self):
        return "".join(x if isinstance(x, str) else x.text() for x in self.children)


class Document(HTMLParser):
    void = set("area base br col embed hr img input link meta param source track wbr".split())

    def __init__(self, html):
        super().__init__()
        self.root = Node()
        self.stack = [self.root]
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        item = Node(tag, attrs)
        self.stack[-1].children.append(item)
        if tag not in self.void:
            self.stack.append(item)

    def handle_endtag(self, tag):
        if len(self.stack) > 1 and self.stack[-1].tag == tag:
            self.stack.pop()

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def require(ok, label):
    if not ok:
        raise ValueError(label)


def pairs(items, elements, label):
    elements = list(elements)
    require(len(items) == len(elements), f"{label}: expected {len(items)}, rendered {len(elements)}")
    return zip(items, elements)


def compact(value):
    return "".join(re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", value).replace("**", "").split())


def copy(node, *values):
    actual = compact(node.text())
    for value in filter(None, values):
        require(compact(value) in actual, f"Missing copy in {node.tag}: {value[:90]}")


def url_key(value):
    url = urlsplit(value)
    return url.scheme, url.netloc.lower(), url.path or "/", url.query, url.fragment


def link(node, url):
    require(any(url_key(a.attrs.get("href", "")) == url_key(url) for a in node.nodes("a")), "Missing link " + url)


def check(issue, markup):
    root = Document(markup).root
    rows = {}
    day = issue["date"]

    def section(ident):
        return next(root.nodes(ident=ident), Node())

    def add(group, identity):
        rows.setdefault(group, []).append(identity)

    def image(card, media):
        if media:
            path = "/api/issues/" + day + "/" + quote(media["path"], safe="/-_.!~*'()")
            require(any(path in (n.attrs.get("src"), n.attrs.get("poster")) for n in card.nodes()), "Missing image " + path)

    product = issue["product"]
    highlights = issue["overview"].get("highlights", [])
    for item, card in pairs(highlights, root.nodes(cls="digest-link"), "今日重点"):
        require(url_key(card.attrs["href"]) == url_key(item["url"]), "Wrong headline target")
        copy(card, item["title"], item["summary"], item["source"])
        add("headlines", item["candidate_id"])

    features = {row["candidate_id"]: row for row in product["featured"]}
    relations = product["personal"] if issue.get("context_status", {}).get("state") not in {"unavailable", "forbidden", "none"} else []
    joined = [(row, features.get(row.get("candidate_ref") or row["candidate_id"], {})) for row in relations]
    related_ids = {row.get("candidate_ref") or row["candidate_id"] for row in relations}
    joined.extend((row, row) for key, row in features.items() if key not in related_ids)
    for (row, feature), card in pairs(joined, section("featured").nodes("article"), "兴趣线索"):
        lead = feature.get("lead", {})
        link(next(card.nodes("h3")), row["url"])
        copy(card, row.get("display_title") or row["title"], row.get("core") if row in relations else lead.get("what"),
             row.get("relation"), row.get("question"), lead.get("interest"))
        image(card, row.get("image") or feature.get("image"))
        add("interests", row.get("candidate_ref") or row["candidate_id"])

    for group, people in (("builders", issue["builders"]), ("designers", issue.get("designers", {}).get("people", []))):
        for person, panel in pairs(people, section("people-panel-" + group).nodes(cls="person-sheet"), group):
            require(panel.attrs["aria-label"] == person["author"] + " 的动态", "Wrong author " + person["author"])
            posts = person["publication"]["posts"] if group == "builders" else person["posts"]
            for post, entry in pairs(posts, panel.nodes(cls="person-entry"), person["author"]):
                link(next(entry.nodes(cls="person-entry-meta")), post["url"])
                instant = datetime.fromisoformat(post["published_at"].replace("Z", "+00:00")).astimezone(timezone.utc)
                require(next(entry.nodes("time")).attrs["datetime"] == instant.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                        "Wrong post time " + post["url"])
                paragraphs = list(entry.nodes("p"))
                for expected, actual in pairs(post["paragraphs"], paragraphs, post["url"]):
                    require(compact(expected) == compact(actual.text()), "Wrong post text " + post["url"])
                for media in post.get("images", []):
                    image(entry, media)
                for media in post.get("media", []):
                    if media.get("verified_at") and media["kind"] in {"video", "gif"}:
                        require(any(v.attrs.get("src") == media["url"] for v in entry.nodes("video")), "Missing video " + post["url"])
                for url in post.get("work_urls", []):
                    link(entry, url)
                add(group, {"author": person["author"], "post": post["url"]})

    episodes = ([issue["podcast"]] if issue.get("podcast") else []) + issue.get("additional_podcasts", [])
    for ep, card in pairs(episodes, section("podcast").nodes("article"), "播客精选"):
        copy(card, ep.get("display_title") or ep.get("title_zh") or ep["title"], ep.get("lead"), *ep["paragraphs"])
        if ep.get("episode_url"):
            link(next(card.nodes("h3")), ep["episode_url"])
        for source in ep["links"]:
            link(card, source["url"])
        image(card, ep.get("image"))
        add("podcasts", ep["title"])

    for work, card in pairs(issue.get("design_inspiration", []), section("design-inspiration").nodes("article"), "交互灵感"):
        link(next(card.nodes("h3")), work["url"])
        link(card, work["source"]["url"])
        copy(card, work.get("display_title") or work["title"], work.get("intro"))
        for note in work.get("observations", []):
            copy(card, note["label"], note["text"])
        for frame in [work, *work.get("gallery", [])]:
            image(card, frame.get("image"))
        add("works", work["url"])

    used = set(rows.get("headlines", []) + rows.get("interests", []))
    news = []
    for row in product["quick"] + product["featured"] + product["unselected"]:
        if row["candidate_id"] not in used:
            news.append(row)
            used.add(row["candidate_id"])
    for row, element in pairs(news, section("quick").nodes(cls="news-brief"), "资讯速览"):
        link(element, row["url"])
        copy(element, row.get("display_title") or row["title"], row.get("lead", {}).get("what") or row.get("core"), row.get("topic"))
        add("briefs", row["candidate_id"])
    return rows


if __name__ == "__main__":
    request = json.load(sys.stdin)
    print(json.dumps(check(request["issue"], request["markup"]), ensure_ascii=False))
