# -*- coding: utf-8 -*-
"""界面结构契约测试：侧栏布局、设置分页、按钮 ID 完整、版本回退一致。

这些断言防止重排 HTML 时漏掉 JS 依赖的 DOM 节点，或改版后忘记同步版本展示。
"""
import collections
import re
import unittest
from pathlib import Path

import server
from version import VERSION

ROOT = Path(__file__).resolve().parents[1]
HTML_PATH = ROOT / "static" / "index.html"
VERSION_INFO = ROOT / "tools" / "version_info.txt"


class UiContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = HTML_PATH.read_text(encoding="utf-8")
        cls.markup = cls.html.split("<script>", 1)[0]

    def test_light_workspace_layout_present(self):
        self.assertIn('class="sidebar"', self.markup)
        self.assertIn("--bg:#f4f2ed", self.markup)
        self.assertIn('id="navHome"', self.markup)
        self.assertIn('data-settings-tab="general"', self.markup)
        self.assertNotIn("--accent:#fe2c55", self.markup, "旧版霓虹配色不应回退")

    def test_no_duplicate_ids_in_markup(self):
        ids = re.findall(r'id="([^"]+)"', self.markup)
        dups = [k for k, v in collections.Counter(ids).items() if v > 1]
        self.assertEqual(dups, [], f"重复的 DOM id: {dups}")

    def test_js_referenced_ids_exist(self):
        refs = set(re.findall(r"\$\('#([A-Za-z0-9_-]+)'\)", self.html))
        refs |= set(re.findall(r"\$\$\('#([A-Za-z0-9_-]+)", self.html))
        missing = sorted(r for r in refs if f'id="{r}"' not in self.html)
        self.assertEqual(missing, [], f"JS 引用了不存在的 DOM id: {missing}")
        self.assertGreater(len(refs), 60)

    def test_settings_tabs_and_panes_match(self):
        tabs = re.findall(r'data-settings-tab="([^"]+)"', self.markup)
        panes = re.findall(r'data-settings-pane="([^"]+)"', self.markup)
        self.assertEqual(tabs, ["general", "account", "download", "about"])
        self.assertEqual(panes, tabs)
        self.assertIn("function switchSettingsTab(name)", self.html)
        self.assertIn("switchSettingsTab('account');", self.html)
        self.assertIn("switchSettingsTab('general');", self.html)

    def test_download_button_hint_does_not_repeat_label(self):
        self.assertIn('id="btnDownloadText"', self.markup)
        self.assertIn("var mainText = opt.kind === 'gallery' ? '打包下载' : '下载所选';", self.html)
        self.assertNotIn("(opt.kind === 'gallery' ? '打包下载' : '下载所选') + ' · ' + (opt.label", self.html)

    def test_version_fallbacks_match_single_source(self):
        short = ".".join(VERSION.split(".")[:2])
        self.assertIn(f'id="appVer">v{short}</span>', self.markup)
        self.assertIn(f'id="footerVer">闪下载 {VERSION}</b>', self.markup)
        self.assertEqual(server.VERSION, VERSION)
        parts = VERSION.split(".")
        info = VERSION_INFO.read_text(encoding="utf-8")
        self.assertIn(f"filevers=({int(parts[0])}, {int(parts[1])}, {int(parts[2])}, 0)", info)
        self.assertIn(f"StringStruct('ProductVersion', '{VERSION}.0')", info)
        self.assertIn(f"StringStruct('ProductName', '闪下载 {short}')", info)


if __name__ == "__main__":
    unittest.main()