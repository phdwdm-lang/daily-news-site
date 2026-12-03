"""Exercise the new editorial fields through real local audit and packaging paths."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import daily_site as site
import design_fixtures
import output_contract
import run_audit
import workflow
import test_data_workflow as fixtures


class ReadingContractTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.DataWorkflowTests()
        self.f.setUp()
        self.addCleanup(self.f.tearDown)

    def test_interest_limit_counts_merged_cards_and_keeps_x_in_people(self):
        import reading_contract
        issue = copy.deepcopy(self.f.issue)
        issue["interest_selection_version"] = 1
        product = issue["product"]
        first = product["featured"][0]
        def item(index):
            return dict(first, candidate_id=str(index), url=f"https://example.org/article/{index}")
        product["featured"] += [item(i) for i in range(2, 6)]
        product["personal"] = [dict(first, candidate_ref=first["candidate_id"])]
        reading_contract.validate(issue)
        product["personal"].append(item(6))
        with self.assertRaisesRegex(site.ValidationError, "最多五条"):
            reading_contract.validate(issue)
        product["personal"].pop()
        product["featured"][-1]["url"] = "https://x.com/fixture/status/1"
        with self.assertRaisesRegex(site.ValidationError, "人物动态"):
            reading_contract.validate(issue)

    def test_reading_edition_requires_copy_bound_to_each_builder_post(self):
        issue = copy.deepcopy(self.f.issue)
        post = issue["builders"][0]["publication"]["posts"][0]
        post.pop("paragraphs", None)
        with self.assertRaisesRegex(site.ValidationError, "paragraphs"):
            site.validate_issue(issue, self.f.resources)

    def test_scaffold_carries_version_and_preserves_a_legacy_run(self):
        f = self.f
        self.assertEqual(f.state["run"]["reading_contract_version"], 1)
        self.assertEqual(f.state["run"]["people_posts_version"], 1)
        self.assertNotIn("submission_contract_version", f.state["run"])
        out = f.run / "new-draft"
        output_contract.scaffold(f.run, out)
        draft = site.load_json(out / "issue.template.json")
        self.assertEqual((draft["reading_contract_version"], draft["overview"]["highlights"]), (1, []))
        old = copy.deepcopy(f.issue)
        old.pop("reading_contract_version")
        old["overview"].pop("highlights")
        old["product"]["featured"][0].pop("topic")
        with self.assertRaisesRegex(site.ValidationError, "reading_contract_version"):
            output_contract.validate(old, f.state["run"], f.run)
        old_run = dict(f.state["run"])
        old_run.pop("reading_contract_version")
        output_contract.validate(old, old_run, f.run)
        site.validate_issue(old, f.resources)

    def test_cannot_publish_unmatched_headlines_topics_or_private_evidence(self):
        f = self.f
        for field, wrong in (("candidate_id", "unknown"), ("url", "https://example.org/unrelated")):
            with self.subTest(field=field):
                bad = copy.deepcopy(f.issue)
                bad["overview"]["highlights"][0][field] = wrong
                with self.assertRaisesRegex(site.ValidationError, "唯一候选"):
                    site.validate_issue(bad, f.resources)
        bad = copy.deepcopy(f.issue)
        bad["product"]["featured"][0]["topic"] = "bogus"
        with self.assertRaisesRegex(site.ValidationError, "topic"):
            site.validate_issue(bad, f.resources)
        bad = copy.deepcopy(f.issue)
        bad["overview"]["highlights"][0]["context_ids"] = ["private fixture"]
        with self.assertRaisesRegex(site.ValidationError, "私有"):
            site.validate_issue(bad, f.resources)
        f.issue["overview"]["highlights"] = []
        site.validate_issue(f.issue, f.resources)

    def test_feed_scaffold_and_audit_keep_all_episodes_without_personal_commentary(self):
        import personal_review
        f = self.f
        f.state["run"]["feed_content_version"] = 1
        f.write(f.run / "run.json", f.state["run"])
        episode = {"title": "Workflow", "name": "Show", "guid": "one", "url": "https://example.org/episode/1",
                   "publishedAt": "2026-10-19T12:00:00Z", "transcript": "The guest grouped interview feedback."}
        listing = {"title": "Second conversation", "name": "Show", "guid": "two",
                   "url": "https://www.youtube.com/playlist?list=episodes"}
        f.raw["podcasts"] = [episode, listing, dict(episode)]
        f.write(f.run / "builders/raw.json", f.raw)
        out = f.run / "episode-draft"
        output_contract.scaffold(f.run, out)
        draft = site.load_json(out / "issue.template.json")
        f.issue.update({key:draft[key] for key in ("podcast","additional_podcasts","feed_content_version")})
        first, second = site.podcast_entries(f.issue)
        first.update(title_zh="访谈反馈", lead="嘉宾谈整理访谈。", paragraphs=["嘉宾先按问题归类。"])
        second["title_zh"] = "第二集"
        self.assertNotIn("episode_url", second)
        self.assertEqual(second["links"][0]["url"], listing["url"])
        f.issue["builders"][0].pop("analysis")
        site.validate_issue(f.issue, f.resources)
        run_audit.validate_builders(f.issue, f.raw)
        self.assertEqual(set(personal_review.inventory(f.ledger, f.raw, f.issue)), {"candidate:one"})
        f.issue["additional_podcasts"] = []
        with self.assertRaisesRegex(site.ValidationError, "每一集"):
            run_audit.validate_builders(f.issue,f.raw)
        f.issue["additional_podcasts"] = [second]
        first["paragraphs"] = []
        with self.assertRaisesRegex(site.ValidationError, "简介和分点"):
            run_audit.validate_builders(f.issue,f.raw)
        first["paragraphs"] = ["嘉宾先按问题归类。"]
        second["paragraphs"] = ["无依据的分点"]
        with self.assertRaisesRegex(site.ValidationError, "来源缺正文"):
            run_audit.validate_builders(f.issue,f.raw)
        f.issue["builders"][0]["analysis"] = [{"text": "私人任务分析"}]
        with self.assertRaisesRegex(site.ValidationError,"作者原帖"):
            site.validate_issue(f.issue,f.resources)

    def test_selected_optional_assets_round_trip_and_detect_wrong_source(self):
        f = self.f
        design_fixtures.attach(f)
        work = f.issue["design_inspiration"][0]
        episode = "https://example.org/program/episode"
        f.raw["podcasts"] = [{"url": episode, "title": "Episode", "thumbnail": episode + "/episode.svg"}]
        picture = f.issue["product"]["featured"][0]["image"]
        def bound_picture(identity, page, name):
            data = {**picture, "path": "assets/" + name + ".svg", "source_url": page + "/" + name + ".svg"}
            (f.resources / data["path"]).write_bytes(f.image.read_bytes())
            f.index["items"][identity] = dict(f.index["items"]["product:fixture"], identity=identity,
                                               path=data["path"], source_page=page, asset_url=data["source_url"])
            return data
        f.issue["podcast"] = {
            "title": "Episode", "title_zh": "单集", "series": "Test", "lead": "节目讨论交互。",
            "episode_url": episode, "links": [{"text": "节目主页", "url": "https://example.org/"},
                                              {"text": "单集", "url": episode}], "paragraphs": ["具体看点。"],
            "publication": None, "image": bound_picture("podcast:" + episode, episode, "episode")
        }
        post_image = bound_picture("builder:" + f.post + ":0", f.post, "post")
        f.issue["builders"][0]["publication"]["posts"][0]["images"] = [post_image]
        f.raw["x"][0]["tweets"][0]["media"] = {"photo": [{"media_url_https": post_image["source_url"]}]}
        f.write(f.run / "builders/raw.json", f.raw)
        gallery_id = "gallery:" + work["id"] + ":0"
        work["gallery"] = [{"source_url": work["url"], "image": bound_picture(gallery_id, work["url"], "gallery")}]
        f.write(f.resources / "asset-index.json", f.index)
        f.create_audit()
        f.prepare()
        f.check()
        bundle = site.load_json(f.bundle / "payload.json")
        self.assertEqual({r["path"] for r in bundle["assets"]},
                         {"assets/product.svg", "assets/avatar.svg", "assets/post.svg", "assets/episode.svg", "assets/gallery.svg"})
        episode_record = f.raw["podcasts"][0]
        thumbnail = episode_record.pop("thumbnail")
        f.write(f.run / "builders/raw.json", f.raw)
        with self.assertRaisesRegex(site.ValidationError, "播客封面"):
            run_audit.validate_builders(f.issue, f.raw)
        episode_record["thumbnail"] = thumbnail
        f.write(f.run / "builders/raw.json", f.raw)
        f.index["items"][gallery_id]["source_page"] = "https://example.org/wrong-work"
        f.write(f.resources / "asset-index.json", f.index)
        with self.assertRaisesRegex(site.ValidationError, "来源不匹配"):
            f.check()
        wrong = copy.deepcopy(f.issue)
        wrong["design_inspiration"][0]["gallery"][0]["source_url"] = "https://example.org/unrelated-case"
        with self.assertRaisesRegex(site.ValidationError, "Gallery evidence"):
            output_contract.validate(wrong, f.state["run"], f.run)

    def test_checkpoint_detects_changed_optional_picture_verification(self):
        f = self.f
        url = "https://images.example/post-photo.svg"
        identity = "builder:" + f.post + ":0"
        picture = dict(f.issue["product"]["featured"][0]["image"], source_url=url)
        f.issue["builders"][0]["publication"]["posts"][0]["images"] = [picture]
        f.raw["x"][0]["tweets"][0]["media"] = [{"type": "photo", "media_url_https": url}]
        f.write(f.run / "builders/raw.json", f.raw)
        f.index["items"][identity] = dict(f.index["items"]["product:fixture"],
                                          identity=identity, asset_url=url, source_page=f.post)
        f.write(f.resources / "asset-index.json", f.index)
        f.prepare_resume()
        self.assertIsNone(workflow.reconcile(f.run, f.state))
        f.index["items"][identity]["visual_verified"] = False
        f.write(f.resources / "asset-index.json", f.index)
        self.assertEqual(workflow.reconcile(f.run, f.state), "media")

    def test_builder_picture_and_video_poster_belong_to_the_selected_post(self):
        f = self.f
        image_url = "https://images.example/post-one-photo.png"
        poster_url = "https://images.example/post-one-poster.jpg"
        builder = f.issue["builders"][0]
        first = builder["publication"]["posts"][0]
        second_url = "https://x.com/fixture/status/2"
        second = dict(first, url=second_url)
        builder["publication"]["posts"].append(second)
        builder["paragraphs"] = first["paragraphs"] + second["paragraphs"]
        builder["links"].append({"url": second_url, "text": "第二条原帖"})
        raw_first = f.raw["x"][0]["tweets"][0]
        f.raw["x"][0]["tweets"].append(dict(raw_first, url=second_url))
        f.raw["stats"]["totalTweets"] = 2
        raw_first["media"] = [
            {"type": "photo", "media_url_https": image_url},
            {"type": "video", "media_url_https": poster_url},
        ]
        first["images"] = [{"source_url": image_url}, {"source_url": poster_url}]
        run_audit.validate_builders(f.issue, f.raw)
        second["images"] = first.pop("images")
        with self.assertRaisesRegex(site.ValidationError, "Builder 配图"):
            run_audit.validate_builders(f.issue, f.raw)
        second.pop("images")
        raw_first.pop("media")
        run_audit.validate_builders(f.issue, f.raw)

    def test_podcast_cover_uses_verified_episode_not_channel_or_another_feed_item(self):
        f = self.f
        episode = "https://www.youtube.com/watch?v=_wLzJINt9iQ"
        channel = "https://www.youtube.com/@FixtureShow"
        playlist = "https://www.youtube.com/playlist?list=series"
        other = "https://www.youtube.com/watch?v=x0VSm6IjcDQ"
        f.raw["podcasts"] = [{"url": episode, "title": "First"}, {"url": other, "title": "Second"}]
        podcast = {"title": "First", "episode_url": episode,
                   "links": [{"url": url} for url in [channel, playlist, other, episode]]}
        f.issue["podcast"] = podcast
        run_audit.validate_builders(f.issue, f.raw)
        embedded_playlist = "https://www.youtube-nocookie.com/embed/videoseries?list=series"
        podcast["links"].append({"url": embedded_playlist})
        for bad in [channel, playlist, embedded_playlist]:
            podcast["episode_url"] = bad
            with self.assertRaisesRegex(site.ValidationError, "频道或播放列表"):
                run_audit.validate_builders(f.issue, f.raw)
        podcast["episode_url"] = other
        with self.assertRaisesRegex(site.ValidationError, "同集"):
            run_audit.validate_builders(f.issue, f.raw)
        podcast.pop("episode_url")
        run_audit.validate_builders(f.issue, f.raw)

    def test_explicit_personal_reference_can_share_url_and_use_estimate(self):
        f = self.f
        row = copy.deepcopy(f.issue["product"]["featured"][0])
        row.update(candidate_ref=row["candidate_id"], estimated_minutes=row["lead"]["estimated_minutes"],
                   relation="这项任务有具体交集", question="")
        f.issue["product"]["personal"].append(row)
        del f.issue["product"]["featured"][0]["topic"]
        site.validate_issue(f.issue, f.resources)
        row["estimated_minutes"]["min"] = False
        with self.assertRaises(site.ValidationError):
            site.validate_issue(f.issue, f.resources)

if __name__ == "__main__":
    unittest.main()
