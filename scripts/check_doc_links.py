"""Check local Markdown links and images in the Nexus overview and runbooks."""

import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
PAGES = ("README.md", "docs/EVIDENCE.md", "docs/OPERATIONS.md")


def headings(page: Path) -> set[str]:
    titles = re.findall(r"^#{1,6} +(.+)$", page.read_text(), re.MULTILINE)
    return {re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-") for title in titles}


def main() -> None:
    failures = []
    for name in PAGES:
        page = ROOT / name
        links = anchors = 0
        for href in re.findall(r"\]\(([^)]+)\)", page.read_text()):
            url = urlsplit(href)
            if url.scheme or url.netloc:
                continue
            links += 1
            target = page.parent / unquote(url.path) if url.path else page
            if not target.exists():
                failures.append(f"{name} missing target {href}")
            elif url.fragment:
                anchors += 1
                if unquote(url.fragment) not in headings(target):
                    failures.append(f"{name} missing anchor {href}")
        print(f"{name}  {links} relative links including {anchors} anchors")
    if failures:
        raise SystemExit("\n".join(failures))


if __name__ == "__main__":
    main()
