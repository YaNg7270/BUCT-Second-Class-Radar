# -*- coding: utf-8 -*-
"""config.py 单元测试。"""

import json
import unittest
import tempfile
from pathlib import Path

from helpers import SRC_DIR  # noqa: F401  (sys.path 引导)

from radar import RadarError
from radar.config import (
    MIN_FEEDWE_POLL_SECONDS,
    MAX_FEEDWE_POLL_SECONDS,
    MAX_HISTORY_BACKFILL,
    ensure_config,
    load_config,
)
from radar.config import EXAMPLE_CONFIG_PATH


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, config: dict) -> Path:
        path = self.tmp_path / "config.json"
        path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
        return path

    def test_host_must_be_loopback(self):
        path = self._write(
            {"host": "0.0.0.0", "sources": [{"name": "北化生物圈"}]}
        )
        with self.assertRaisesRegex(RadarError, "127.0.0.1"):
            load_config(path)

    def test_sources_required(self):
        path = self._write({"host": "127.0.0.1", "sources": []})
        with self.assertRaisesRegex(RadarError, "sources"):
            load_config(path)

    def test_provider_only_feedwe(self):
        path = self._write(
            {
                "host": "127.0.0.1",
                "sources": [{"name": "旧RSS源", "provider": "rss"}],
            }
        )
        with self.assertRaisesRegex(RadarError, "provider"):
            load_config(path)

    def test_poll_interval_clamped(self):
        path = self._write(
            {
                "host": "127.0.0.1",
                "feedwe": {"poll_interval_seconds": 3, "history_backfill_size": 999},
                "sources": [{"name": "北化生物圈"}],
            }
        )
        config = load_config(path)
        self.assertEqual(config["feedwe"]["poll_interval_seconds"], MIN_FEEDWE_POLL_SECONDS)
        self.assertEqual(config["feedwe"]["history_backfill_size"], MAX_HISTORY_BACKFILL)

    def test_poll_interval_upper_cap(self):
        path = self._write(
            {
                "host": "127.0.0.1",
                "feedwe": {"poll_interval_seconds": 7200},
                "sources": [{"name": "北化生物圈"}],
            }
        )
        config = load_config(path)
        self.assertEqual(config["feedwe"]["poll_interval_seconds"], MAX_FEEDWE_POLL_SECONDS)

    def test_ensure_config_copies_example(self):
        target = self.tmp_path / "config.json"
        self.assertTrue(ensure_config(target))
        self.assertTrue(target.exists())
        self.assertFalse(ensure_config(target))  # 已存在不再复制

    def test_missing_config_raises(self):
        with self.assertRaises(RadarError):
            load_config(self.tmp_path / "nope.json")

    def test_bad_json_raises(self):
        path = self.tmp_path / "config.json"
        path.write_text("{bad json", encoding="utf-8")
        with self.assertRaises(RadarError):
            load_config(path)

    def test_example_config_is_valid(self):
        config = load_config(EXAMPLE_CONFIG_PATH)
        self.assertEqual(config["host"], "127.0.0.1")
        self.assertEqual(
            [source["name"] for source in config["sources"]],
            ["北化生物圈", "北化化工", "学在材院", "央视新闻"],
        )
        self.assertTrue(all(source["enabled"] for source in config["sources"][:3]))
        self.assertFalse(config["sources"][3]["enabled"])
        self.assertFalse(config["sources"][3]["alert"])


if __name__ == "__main__":
    unittest.main()
