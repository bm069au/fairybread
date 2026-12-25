"""Fairybread external tool discovery.

This module distributes metadata only. Third-party software remains
separate from the Fairybread distribution.

Discovery never downloads, installs, imports or executes external tools.
"""

from __future__ import annotations

import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

@dataclass(frozen=True)
class ExternalTool:
    tool_id: str
    name: str
    category: str
    description: str
    repository: str
    homepage: str
    executables: tuple[str, ...]
    keywords: tuple[str, ...] = ()
    license_url: str = ""
    download_url: str = ""

    def searchable_text(self) -> str:
        return " ".join(
            (
                self.tool_id,
                self.name,
                self.category,
                self.description,
                *self.executables,
                *self.keywords,
            )
        ).casefold()

    def metadata(self) -> dict[str, Any]:
        result = asdict(self)
        result["bundled"] = False
        result["installation_scope"] = "user_managed"
        result["source_available"] = True
        result["license_review_required"] = True
        return result

CATALOGUE: tuple[ExternalTool, ...] = (
    ExternalTool(
        tool_id="git",
        name="Git",
        category="development",
        description="Source control, repository inspection and cloning.",
        repository="https://github.com/git/git",
        homepage="https://git-scm.com/",
        executables=("git",),
        keywords=("version control", "repository", "source code"),
        license_url="https://github.com/git/git/blob/master/COPYING",
        download_url="https://git-scm.com/downloads",
    ),
    ExternalTool(
        tool_id="ffmpeg",
        name="FFmpeg",
        category="media",
        description="Audio and video conversion, encoding and processing.",
        repository="https://github.com/FFmpeg/FFmpeg",
        homepage="https://ffmpeg.org/",
        executables=("ffmpeg",),
        keywords=("video", "audio", "transcode", "codec", "conversion"),
        license_url="https://ffmpeg.org/legal.html",
        download_url="https://ffmpeg.org/download.html",
    ),
    ExternalTool(
        tool_id="ffprobe",
        name="FFprobe",
        category="media",
        description="Inspect audio and video metadata, streams and codecs.",
        repository="https://github.com/FFmpeg/FFmpeg",
        homepage="https://ffmpeg.org/ffprobe.html",
        executables=("ffprobe",),
        keywords=("metadata", "inspection", "duration", "streams"),
        license_url="https://ffmpeg.org/legal.html",
        download_url="https://ffmpeg.org/download.html",
    ),
    ExternalTool(
        tool_id="imagemagick",
        name="ImageMagick",
        category="images",
        description="Image conversion, resizing and batch processing.",
        repository="https://github.com/ImageMagick/ImageMagick",
        homepage="https://imagemagick.org/",
        executables=("magick",),
        keywords=("image", "resize", "convert", "graphics"),
        license_url="https://imagemagick.org/script/license.php",
        download_url="https://imagemagick.org/script/download.php",
    ),
    ExternalTool(
        tool_id="tesseract",
        name="Tesseract OCR",
        category="documents",
        description="Extract text from scanned documents and images.",
        repository="https://github.com/tesseract-ocr/tesseract",
        homepage="https://tesseract-ocr.github.io/",
        executables=("tesseract",),
        keywords=("ocr", "recognition", "scan", "image", "text"),
        license_url=(
            "https://github.com/tesseract-ocr/tesseract/blob/main/LICENSE"
        ),
        download_url="https://github.com/tesseract-ocr/tesseract/releases",
    ),
    ExternalTool(
        tool_id="pandoc",
        name="Pandoc",
        category="documents",
        description="Convert documents between Markdown, HTML and other formats.",
        repository="https://github.com/jgm/pandoc",
        homepage="https://pandoc.org/",
        executables=("pandoc",),
        keywords=("markdown", "html", "docx", "document", "conversion"),
        license_url="https://github.com/jgm/pandoc/blob/main/COPYING.md",
        download_url="https://pandoc.org/installing.html",
    ),
    ExternalTool(
        tool_id="nodejs",
        name="Node.js",
        category="development",
        description="JavaScript runtime for development and web tooling.",
        repository="https://github.com/nodejs/node",
        homepage="https://nodejs.org/",
        executables=("node",),
        keywords=("javascript", "npm", "web", "runtime"),
        license_url="https://github.com/nodejs/node/blob/main/LICENSE",
        download_url="https://nodejs.org/en/download",
    ),
    ExternalTool(
        tool_id="ripgrep",
        name="ripgrep",
        category="development",
        description="Fast recursive text and source-code searching.",
        repository="https://github.com/BurntSushi/ripgrep",
        homepage="https://github.com/BurntSushi/ripgrep",
        executables=("rg",),
        keywords=("search", "grep", "regex", "files", "code"),
        license_url=(
            "https://github.com/BurntSushi/ripgrep/blob/master/LICENSE-MIT"
        ),
        download_url="https://github.com/BurntSushi/ripgrep/releases",
    ),
    ExternalTool(
        tool_id="blender",
        name="Blender",
        category="graphics",
        description="3D modelling, animation, rendering and compositing.",
        repository="https://projects.blender.org/blender/blender",
        homepage="https://www.blender.org/",
        executables=("blender",),
        keywords=("3d", "render", "animation", "model", "graphics"),
        license_url="https://www.blender.org/about/license/",
        download_url="https://www.blender.org/download/",
    ),
    ExternalTool(
        tool_id="inkscape",
        name="Inkscape",
        category="graphics",
        description="Vector graphics editing and SVG conversion.",
        repository="https://gitlab.com/inkscape/inkscape",
        homepage="https://inkscape.org/",
        executables=("inkscape",),
        keywords=("vector", "svg", "drawing", "illustration"),
        license_url="https://inkscape.org/about/license/",
        download_url="https://inkscape.org/release/",
    ),
    ExternalTool(
        tool_id="ollama",
        name="Ollama",
        category="local_ai",
        description="Local language model management and inference.",
        repository="https://github.com/ollama/ollama",
        homepage="https://ollama.com/",
        executables=("ollama",),
        keywords=("llm", "ai", "inference", "local", "models"),
        license_url="https://github.com/ollama/ollama/blob/main/LICENSE",
        download_url="https://ollama.com/download",
    ),
    ExternalTool(
        tool_id="llama_cpp",
        name="llama.cpp",
        category="local_ai",
        description="Local language model inference using native binaries.",
        repository="https://github.com/ggml-org/llama.cpp",
        homepage="https://github.com/ggml-org/llama.cpp",
        executables=("llama-cli", "llama-server"),
        keywords=("llm", "gguf", "inference", "local", "models"),
        license_url="https://github.com/ggml-org/llama.cpp/blob/master/LICENSE",
        download_url="https://github.com/ggml-org/llama.cpp/releases",
    ),
)

def get_tool(tool_id: str) -> ExternalTool | None:
    """Return catalogue metadata by stable identifier."""
    key = str(tool_id or "").strip().casefold()
    return next(
        (tool for tool in CATALOGUE if tool.tool_id == key),
        None,
    )

def list_categories() -> tuple[str, ...]:
    """Return deterministic category names for menu construction."""
    return tuple(sorted({tool.category for tool in CATALOGUE}))

def search_tools(
    query: str = "",
    *,
    category: str = "",
) -> list[ExternalTool]:
    """Search local metadata without contacting external services."""
    words = str(query or "").casefold().split()
    category_key = str(category or "").strip().casefold()
    matches: list[ExternalTool] = []

    for tool in CATALOGUE:
        if category_key and tool.category != category_key:
            continue
        text = tool.searchable_text()
        if all(word in text for word in words):
            matches.append(tool)

    return sorted(matches, key=lambda item: item.name.casefold())

def detect_local_tool(
    tool: ExternalTool,
    *,
    finder: Callable[[str], str | None] | None = None,
) -> dict[str, Any]:
    """Report PATH candidates without executing or approving them."""
    lookup = finder if finder is not None else shutil.which
    candidates: list[dict[str, str]] = []

    for executable in tool.executables:
        try:
            location = lookup(executable)
            if not location:
                continue
            path = Path(location)
            if not path.is_absolute():
                continue
            candidates.append(
                {
                    "executable": executable,
                    "path": str(path),
                }
            )
        except (OSError, ValueError, TypeError):
            continue

    return {
        "tool_id": tool.tool_id,
        "detected": bool(candidates),
        "candidates": candidates,
        "trusted": False,
        "execution_approved": False,
        "detection_method": "path_lookup",
    }

def discover_tools(
    query: str = "",
    *,
    category: str = "",
    include_local: bool = True,
    finder: Callable[[str], str | None] | None = None,
) -> list[dict[str, Any]]:
    """Return serializable results for GUI, CLI and registry adapters."""
    results: list[dict[str, Any]] = []

    for tool in search_tools(query, category=category):
        entry = tool.metadata()
        if include_local:
            entry["local"] = detect_local_tool(tool, finder=finder)
        results.append(entry)

    return results

def format_discovery_summary(
    query: str = "",
    *,
    category: str = "",
) -> str:
    """Generate a compact, on-demand discovery response."""
    entries = discover_tools(query, category=category)
    if not entries:
        return "No matching external tools in the local catalogue."

    lines = [
        "External tools - user-managed, not bundled with Fairybread:"
    ]
    for entry in entries:
        detected = entry["local"]["detected"]
        status = "found on PATH" if detected else "not found on PATH"
        lines.append(
            f"- {entry['name']} [{entry['category']}] "
            f"({status}): {entry['description']}"
        )
        lines.append(f"  Source: {entry['repository']}")
        lines.append(f"  Download: {entry['download_url']}")
        lines.append(f"  Licence: {entry['license_url']}")

    lines.append(
        "Discovery does not authorize installation or execution. "
        "Upstream licence terms apply."
    )
    return "\n".join(lines)

def discover_github_sources(
    capability: str,
    *,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Search upstream source only when explicitly requested.

    Keep the network implementation out of ordinary catalogue startup
    and return compact metadata rather than repository contents.
    """
    from github_tool_source import search_github

    return [
        candidate.compact()
        for candidate in search_github(capability, limit=limit)
    ]

def main() -> int:
    """Standalone discovery interface requiring no extra dependencies."""
    import argparse
    import json

    parser = argparse.ArgumentParser(
        description="Discover external tools supported by Fairybread."
    )
    parser.add_argument("query", nargs="*", help="Search terms")
    parser.add_argument("--category", default="")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--no-local", action="store_true")
    parser.add_argument("--categories", action="store_true")
    parser.add_argument(
        "--github",
        action="store_true",
        help="Search public GitHub source repositories on demand.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=5,
        help="Maximum GitHub candidates, capped at eight.",
    )
    args = parser.parse_args()

    if args.github:
        from github_tool_source import SourceDiscoveryError

        try:
            results = discover_github_sources(
                " ".join(args.query),
                limit=args.limit,
            )
        except SourceDiscoveryError as exc:
            parser.error(str(exc))
        print(json.dumps(results, indent=2, ensure_ascii=False))
        return 0

    if args.categories:
        print("\n".join(list_categories()))
        return 0

    query = " ".join(args.query)
    if args.json or args.no_local:
        results = discover_tools(
            query,
            category=args.category,
            include_local=not args.no_local,
        )
        print(json.dumps(results, indent=2, ensure_ascii=False))
    else:
        print(format_discovery_summary(query, category=args.category))

    return 0

if __name__ == "__main__":
    raise SystemExit(main())