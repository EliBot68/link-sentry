# Link Sentry

Check local documentation links before publishing or moving files. Scans Markdown documents, validates relative paths via the filesystem, and checks common Markdown heading anchors plus explicit HTML IDs. It never makes a network request or opens a resolved target outside the selected root.

Requires Python 3.10+ and no packages.

```sh
python main.py ./docs
python main.py . --exclude generated --json
python -m unittest -v test_cli
```

Try the sample docs: `python main.py example`. Both files should pass.

Includes ordinary inline links/images and reference destinations; reference definitions are checked even if unused. Works with percent-encoded paths and duplicate headings. It skips source symlinks, network URLs, absolute paths and paths in common dependency directories. Explicit links to excluded folders are still validated, within the root. Directory fragments resolve against `README.md`. Anchors are checked on Markdown and HTML; fragments on other file formats are ignored.

This is an offline static check, not a full CommonMark parser. Headings in common blocks, inline syntax on a single line, and ordinary GitHub-style slugging are supported; it does not simulate platform-specific Markdown extensions, template rendering, or HTML links in source documents. It ignores common fenced and indented code blocks.

**Exit status:** 0 no findings; 1 broken/unsafe local links; 2 input error.
