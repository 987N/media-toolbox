import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from . import service as d


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.patches = [patch.object(d, "DB", root / "queue.sqlite3"),
                        patch.object(d, "ROOT", root / "downloads")]
        for p in self.patches:
            p.start()
        d.initialize()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def test_queue_dedup_and_delete(self):
        result = asyncio.run(d.create_tasks(d.CreateTasks(urls=[
            "https://pornhub.com/view?a=1#fragment", "https://pornhub.com/view?a=1"])))
        self.assertEqual(len(result["created"]), 1)
        task = result["created"][0]
        self.assertEqual(task["source"], "Pornhub")
        self.assertEqual(len(result["skipped"]), 1)
        with self.assertRaises(HTTPException):
            d.delete_task(task["id"])
        asyncio.run(d.cancel_task(task["id"]))
        d.delete_task(task["id"])
        self.assertEqual(d.list_tasks(), {"tasks": []})

    def test_restart_and_media_dedup(self):
        task_id = d.enqueue_media(1, 2, "example")
        task = d.get_task(task_id)
        task["status"] = "running"
        d.save(task)
        d.initialize()
        self.assertEqual(d.get_task(task_id)["status"], "queued")
        self.assertEqual(d.enqueue_media(1, 2, "example"), task_id)

    def test_validation_and_log_redaction(self):
        for url in ("file:///etc/passwd", "https://user:pass@example.com"):
            with self.assertRaises(HTTPException):
                d.clean_url(url)
        with self.assertRaises(HTTPException):
            asyncio.run(d.create_tasks(d.CreateTasks(url="https://example.com", outputTemplate="../test")))
        task = {"log": []}
        d.log_line(task, "https://example.com/?token=secret password=secret")
        self.assertNotIn("secret", json.dumps(task))

    def test_worker_executes_and_persists_progress(self):
        executable = Path(self.tmp.name) / "fake-yt-dlp"
        executable.write_text("#!/bin/sh\nprintf '[download] 50.0%% at 1MiB/s ETA 00:01\\n'\nprintf '[download] Destination: sample.mp4\\n'\n")
        executable.chmod(0o700)

        async def exercise():
            await d.start()
            try:
                result = await d.create_tasks(d.CreateTasks(url="https://example.com/video"))
                key = result["created"][0]["id"]
                for _ in range(100):
                    if d.get_task(key)["status"] == "completed":
                        return d.get_task(key)
                    await asyncio.sleep(0.02)
                self.fail("队列未完成")
            finally:
                await d.stop()

        with patch.object(d, "YTDLP", str(executable)):
            task = asyncio.run(exercise())
        self.assertEqual(task["progress"], 100)
        self.assertEqual(task["filename"], "sample.mp4")
        self.assertTrue(task["log"])

    def test_legacy_import_is_idempotent(self):
        path = Path(self.tmp.name) / "tasks.json"
        path.write_text(json.dumps([{"id": "old", "url": "https://example.com", "status": "running"}]))
        d.import_legacy(path)
        d.import_legacy(path)
        self.assertEqual(len(d.all_tasks()), 1)
        self.assertEqual(d.get_task("old")["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
