"""Reading fields for new data issues. Old issues keep their original contract."""
from datetime import datetime, timezone
import re
from urllib.parse import parse_qs, urlsplit

import daily_site as site


VERSION = 1
TOPICS = {"技术", "产品", "设计", "行业", "财经", "其他"}
PRIVATE_FIELDS = {"task_followups", "context_ids", "personal_bindings", "context_snapshot"}


def enabled(issue):
    if "reading_contract_version" not in issue:
        return False
    version = issue["reading_contract_version"]
    site.require(type(version) is int and version == VERSION, "Unsupported reading_contract_version")
    return True


def check_public_fields(value):
    if isinstance(value, dict):
        site.require(PRIVATE_FIELDS.isdisjoint(value), "私有个人审阅证据不可出现在 issue 中")
        for child in value.values():
            check_public_fields(child)
    elif isinstance(value, list):
        for child in value:
            check_public_fields(child)


def episode_url(podcast):
    episode = site.source_url(podcast.get("episode_url"), "podcast.episode_url")
    site.require(any(link["url"] == episode for link in podcast["links"]), "单集 URL 必须属于节目来源 links")
    parts = urlsplit(episode)
    host = parts.hostname.lower()
    path = parts.path.strip("/")
    query = parse_qs(parts.query)
    single = bool(path)
    if host == "youtu.be":
        single = bool(re.fullmatch(r"[\w-]{11}", path, re.ASCII))
    elif host in {"youtube.com", "youtube-nocookie.com"} or host.endswith((".youtube.com", ".youtube-nocookie.com")):
        video = query.get("v", [""])[0] if path == "watch" else ""
        single = bool(re.fullmatch(r"[\w-]{11}", video, re.ASCII) or
                      (path != "embed/videoseries" and re.fullmatch(r"(?:shorts|live|embed)/[\w-]{11}", path, re.ASCII)))
    elif host == "podcasts.apple.com":
        single = bool(re.fullmatch(r"[0-9]+", query.get("i", [""])[0]))
    elif host == "open.spotify.com":
        single = bool(re.fullmatch(r"(?:intl-[^/]+/)?episode/[a-zA-Z0-9]+", path))
    site.require(single, "播客链接须定位到单集，频道或播放列表不能作为单集")
    return episode


def feed_episode_drafts(raw):
    """Use source order and source identity, including episodes with no transcript."""
    drafts = []
    seen = set()
    for item in site.array(raw.get("podcasts", []), "Follow Builders podcasts"):
        title = site.string(item.get("title"), "播客原标题")
        series = str(item.get("name") or "")
        url = item.get("url")
        date = item.get("publishedAt")
        key = (series, item.get("guid") or (title, url, date))
        if key in seen:
            continue
        seen.add(key)
        links = []
        if url:
            try:
                links.append({"url": site.source_url(url, "播客来源"), "text": "节目来源"})
            except site.ValidationError:
                pass  # The collector retains the malformed link in the private input.
        publication = None
        if date:
            try:
                parsed = datetime.fromisoformat(date.replace("Z", "+00:00"))
                if parsed.tzinfo is not None:
                    publication = {"published_at": date}
            except (ValueError, AttributeError):
                pass
        draft = {"title": title, "title_zh": "", "series": series, "lead": "", "paragraphs": [],
                 "links": links, "publication": publication}
        if links:
            try:
                draft["episode_url"] = episode_url({**draft, "episode_url": url})
            except site.ValidationError:
                pass  # A playlist remains a source link, without an episode title link.
        drafts.append((item, draft))
    return drafts


def validate(issue):
    """Check publication-ready display fields against their editorial identities."""
    if "interest_selection_version" in issue:
        version = issue["interest_selection_version"]
        site.require(type(version) is int and version == 1 and enabled(issue), "不支持的兴趣筛选版本")
    if "feed_content_version" in issue:
        version = issue["feed_content_version"]
        site.require(type(version) is int and version == 1 and enabled(issue), "不支持的 Feed 供稿版本")
        people = [*issue.get("builders", []), *(issue.get("designers") or {}).get("people", [])]
        site.require(all(not person.get("analysis") for person in people), "人物动态只保留作者原帖内容")
    if not enabled(issue):
        return
    check_public_fields(issue)
    for podcast in site.podcast_entries(issue):
        if podcast.get("image") is not None or "episode_url" in podcast:
            episode_url(podcast)
    product = site.obj(issue.get("product"), "product")
    featured = {site.string(item.get("candidate_id"), "featured.candidate_id"): item for item in product["featured"]}
    references = [site.string(item["candidate_ref"], "personal.candidate_ref")
                  for item in product["personal"] if item.get("candidate_ref")]
    matched = set(references)
    site.require(len(matched) == len(references), "每条精选仅允许一份关联解读")
    if issue.get("interest_selection_version") == 1:
        site.require(len(product["featured"]) + len(product["personal"]) - len(matched) <= 5,
                     "合并个人解读后兴趣线索最多五条")
        for item in [*product["featured"], *product["personal"]]:
            url = urlsplit(site.source_url(item.get("url"), "兴趣线索.url"))
            host = (url.hostname or "").lower()
            site.require(not (re.search(r"(?:^|\.)(?:x|twitter)\.com$", host) and
                              re.search(r"/status(?:es)?/\d+", url.path)), "X 原帖只进人物动态")
    candidates = {}
    for category in ("featured", "quick", "unselected", "personal"):
        for item in product[category]:
            identifier = site.string(item.get("candidate_id"), category + ".candidate_id")
            if category == "personal" and item.get("candidate_ref"):
                site.require(identifier == item["candidate_ref"] and identifier in featured and
                             item["url"] == featured[identifier]["url"], "个人解读必须引用对应的精选候选")
            else:
                site.require(identifier not in candidates, "重复的编辑候选 ID")
            candidates.setdefault(identifier, set()).add(item["url"])
            candidates[identifier].update(link["url"] for link in item.get("sources", []))
            needs_topic = category in ("quick", "unselected") or (category == "featured" and identifier not in matched)
            if needs_topic or "topic" in item:
                site.require(isinstance(item.get("topic"), str) and item["topic"] in TOPICS, "无效或缺少速览主题 topic")
            if category == "personal" and "estimated_minutes" in item:
                estimate = item["estimated_minutes"]
                site.validate_estimate(estimate, "personal.estimated_minutes")
                site.string(estimate.get("basis"), "personal.estimated_minutes.basis")

    headlines = site.array(site.obj(issue.get("overview"), "overview").get("highlights"), "overview.highlights")
    site.require(len(headlines) <= 3, "今日重点最多三条")
    used = set()
    for headline in headlines:
        site.obj(headline, "overview.highlights[]")
        key = site.string(headline.get("candidate_id"), "highlight.candidate_id")
        url = site.source_url(headline.get("url"), "highlight.url")
        site.require(key not in used and url in candidates.get(key, ()), "今日重点须指向当期唯一候选及其真实来源")
        used.add(key)
        for field in ("title", "summary", "source"):
            site.string(headline.get(field), "highlight." + field)

    for work in issue.get("design_inspiration", []):
        site.string(work.get("intro"), "inspiration.intro")
        observations = site.array(work.get("observations", []), "inspiration.observations")
        site.require(len(observations) <= 2, "每个作品最多保留两项设计观察")
        for observation in observations:
            site.obj(observation, "inspiration.observations[]")
            for field in ("label", "text"):
                site.string(observation.get(field), "observation." + field)
        paths = {work["image"]["path"]}
        sources = {work["image"]["source_url"]}
        for slide in site.array(work.get("gallery", []), "inspiration.gallery"):
            site.obj(slide, "gallery[]")
            site.source_url(slide.get("source_url"), "gallery.source_url")
            image = site.obj(slide.get("image"), "gallery.image")
            path = site.string(image.get("path"), "gallery.image.path")
            source = site.source_url(image.get("source_url"), "gallery.image.source_url")
            site.require(path not in paths and source not in sources, "精选图组不能重复主图或其他附图")
            paths.add(path)
            sources.add(source)

    for builder in issue["builders"]:
        for post in (builder.get("publication") or {}).get("posts", []):
            for motion in site.array(post.get("media", []), "builder post.media"):
                site.obj(motion, "builder motion")
                site.require(motion.get("kind") in ("video", "gif"), "无效的 Builder 视频类别")
                site.source_url(motion.get("url"), "builder motion.url")
                stamp = site.string(motion.get("verified_at"), "builder motion.verified_at")
                try:
                    checked = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                except ValueError as error:
                    raise site.ValidationError("无效的 Builder 视频核验时间") from error
                site.require(checked.tzinfo is not None and checked <= datetime.now(timezone.utc),
                             "视频核验时间需带时区且不能在未来")


def images(issue):
    """Yield cache identity, authorized source pages and image for every supplemental asset."""
    if not enabled(issue):
        return
    for podcast in site.podcast_entries(issue):
        if podcast.get("image") is not None:
            episode = episode_url(podcast)
            yield "podcast:" + episode, {episode}, site.obj(podcast["image"], "podcast.image")
    for builder in issue["builders"]:
        for post in (builder.get("publication") or {}).get("posts", []):
            for i, image in enumerate(site.array(post.get("images", []), "builder post.images")):
                url = site.source_url(post.get("url"), "builder post.url")
                yield f"builder:{url}:{i}", {url}, site.obj(image, "builder post image")
    for work in issue.get("design_inspiration", []):
        for i, slide in enumerate(work.get("gallery", [])):
            yield f"gallery:{work['id']}:{i}", {slide["source_url"]}, slide["image"]
