"""The public website's own files, copied from its repo into website/site/. While that copy is
there, the public domain shows it instead of the panel's built-in pages."""
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "website" / "site"
# Addresses the panel always answers itself.
PANEL_ANSWERS = ("/api/", "/mortar/", "/workshop/", "/static/", "/brand/", "/ranks/insignia/")


def find(path, root=SITE):
    """The file a page address opens (/players is players.html), or None when the website has none."""
    if not (root / "index.html").is_file() or path.startswith(PANEL_ANSWERS):
        return None
    parts = [p for p in path.split("/") if p]
    if any(p.startswith(".") or "\\" in p or "\0" in p for p in parts):
        return None
    if not parts:
        parts = ["index.html"]
    elif parts[0] == "servers" and len(parts) == 2:
        parts = ["server.html"]
    target = root.joinpath(*parts)
    for found in (target, target.with_name(target.name + ".html")):
        if found.is_file() and found.resolve().is_relative_to(root.resolve()):
            return found
    return None
