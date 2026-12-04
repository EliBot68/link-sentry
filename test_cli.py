import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

CLI = pathlib.Path(__file__).resolve().parent / "main.py"


class LinkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name) / "docs"
        self.root.mkdir()

    def write(self, name, data):
        file = self.root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(data, encoding="utf-8")
        return file

    def run_check(self, *args):
        return subprocess.run([sys.executable, CLI, self.root, "--json", *args], capture_output=True, text=True, timeout=5)

    def test_fragment_duplicate_heading_and_fancy_path(self):
        self.write("README.md", "[section](Sub%20File.md#hello-1)")
        self.write("Sub File.md", "# Hello\n\nHello\n=====\n")
        self.assertEqual(self.run_check().returncode, 0)

    def test_relative_path_and_fragment_errors(self):
        self.write("README.md", "# Real\n[missing](a.md)\n[wrong](#absent)")
        r = self.run_check()
        self.assertEqual(r.returncode, 1)
        self.assertEqual([(i["line"], i["reason"]) for i in json.loads(r.stdout)["findings"]],
                         [(2, "target does not exist"), (3, "anchor not found")])

    def test_fenced_inline_code_and_external_links_are_skipped(self):
        self.write("README.md", "```sh\n[bad](missing.md)\n```\n`[bad](missing.md)`\n[remote](https://bad.invalid) [root](/missing)")
        self.assertEqual(self.run_check().returncode, 0)

    def test_encoded_traversal_is_refused(self):
        outer = pathlib.Path(self.temp.name) / "secret.md"
        outer.write_text("# Unrelated", encoding="utf-8")
        self.write("README.md", "[escape](%2e%2e/secret.md)")
        r = self.run_check()
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout)["findings"][0]["reason"], "target escapes scan root")

    def test_external_symlinks_are_refused(self):
        outer = pathlib.Path(self.temp.name) / "secret.md"
        outer.write_text("# Unrelated", encoding="utf-8")
        try:
            (self.root / "alias.md").symlink_to(outer)
        except (NotImplementedError, OSError):
            self.skipTest("filesystem or caller does not support symlinks")
        self.write("README.md", "[alias](alias.md#unrelated)")
        r = self.run_check()
        self.assertEqual(r.returncode, 1)
        report = json.loads(r.stdout)
        self.assertEqual(report["files"], 1)
        self.assertEqual(report["findings"][0]["reason"], "target escapes scan root")

    def test_reference_dest_and_html_id_and_exclusion(self):
        self.write("README.md", "[here][target]\n\n[target]: <page.html#my-id>")
        self.write("page.html", '<main id="my-id"><p>hello</p></main>')
        self.write("generated/bad.md", "[bad](missing.md)")
        r = self.run_check("--exclude", "generated")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)["files"], 1)

    def test_balanced_name(self):
        self.write("name (old).md", "# Heading")
        self.write("name(old).md", "# Heading")
        self.write("README.md", "[one](name(old).md#heading) [two](<name (old).md#heading>)")
        self.assertEqual(self.run_check().returncode, 0)


if __name__ == "__main__":
    unittest.main()
