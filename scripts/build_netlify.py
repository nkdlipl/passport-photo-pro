from __future__ import annotations

import os
from pathlib import Path

from jinja2 import Template


BASE_DIR = Path(__file__).resolve().parents[1]
TEMPLATE_PATH = BASE_DIR / "templates" / "index.html"
OUTPUT_DIR = BASE_DIR / "dist"
OUTPUT_PATH = OUTPUT_DIR / "index.html"


def main() -> None:
    api_base_url = os.getenv("API_BASE_URL", "").strip()
    template_source = TEMPLATE_PATH.read_text(encoding="utf-8")
    rendered_html = Template(template_source).render(api_base_url=api_base_url)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(rendered_html, encoding="utf-8")

    if not api_base_url:
        print(
            "API_BASE_URL is empty. The Netlify front end will need a deployed "
            "backend URL to function."
        )

    print(f"Built {OUTPUT_PATH}")


if __name__ == "__main__":
    main()