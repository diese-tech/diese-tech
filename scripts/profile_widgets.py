"""Generate accessible, theme-aware profile cards from public GitHub REST data.

No dependencies, no user PAT, no private endpoints. Network failure never
publishes a new snapshot. Public events are capped and are not contributions.
"""
import argparse
import collections
import datetime as dt
import html
import json
import os
from pathlib import Path
import tempfile
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

USER = "diese-tech"
ROOT = "https://api.github.com"
NAMES = ("github-stats", "top-languages", "activity-graph", "streak")
THEMES = {
    "light": ("#ffffff", "#d0d7de", "#24292f", "#57606a", "#0969da", "#eaeef2"),
    "dark": ("#0d1117", "#30363d", "#e6edf3", "#8b949e", "#58a6ff", "#21262d"),
}
TITLES = ("Public GitHub stats", "Top languages", "Recent public activity", "Public activity streak")


def get(path):
    assert path.startswith("/") and not path.startswith("//")
    headers = {"Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "diese-tech-profile"}
    if os.getenv("GITHUB_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    with urllib.request.urlopen(urllib.request.Request(ROOT + path, headers=headers), timeout=30) as response:
        return json.load(response)


def pages(path, cap=100):
    result = []
    for page in range(1, cap + 1):
        sep = "&" if "?" in path else "?"
        batch = get(f"{path}{sep}per_page=100&page={page}")
        if not isinstance(batch, list):
            raise ValueError("Expected a GitHub list")
        result.extend(batch)
        if len(batch) < 100:
            return result
    if cap == 3:
        return result
    raise ValueError("Repository pagination limit reached")


def collect():
    repos = [r for r in pages(f"/users/{USER}/repos?type=owner")
             if r.get("private") is False and r.get("visibility", "public") == "public"
             and r["owner"]["login"].lower() == USER]
    langs = collections.Counter()
    for r in repos:
        if not r["fork"] and not r["archived"]:
            name = urllib.parse.quote(r["name"], safe="")
            data = get(f"/repos/{USER}/{name}/languages")
            if not isinstance(data, dict) or any(type(v) is not int or v < 0 for v in data.values()):
                raise ValueError("Invalid language data")
            langs.update(data)
    events = pages(f"/users/{USER}/events/public", cap=3)
    return repos, langs, events


def summarize(repos, langs, events, today):
    counts = collections.Counter()
    for event in events:
        if event.get("public") is True:
            day = dt.datetime.fromisoformat(event["created_at"].replace("Z", "+00:00")).date()
            if today - dt.timedelta(days=29) <= day <= today:
                counts[day] += 1
    days = [today - dt.timedelta(days=i) for i in reversed(range(30))]
    values = [counts[d] for d in days]
    streak = 0
    cursor = today if counts[today] else today - dt.timedelta(days=1)
    while cursor in counts and counts[cursor] > 0:
        streak += 1
        cursor -= dt.timedelta(days=1)
    return {
        "repos": len(repos), "stars": sum(r["stargazers_count"] for r in repos),
        "forks": sum(r["forks_count"] for r in repos),
        "languages": langs, "days": values, "streak": streak,
        "active": sum(v > 0 for v in values), "capped": len(events) >= 300,
        "date": today.isoformat(),
    }


def txt(x, y, value, color, size=15, weight=400, anchor="start"):
    return (f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" '
            f'font-weight="{weight}" text-anchor="{anchor}">{html.escape(str(value))}</text>')


def svg(title, description, w, h, theme, body):
    bg, border, fg, muted, accent, track = THEMES[theme]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}" role="img" aria-labelledby="title desc">'
            f'<title id="title">{html.escape(title)}</title><desc id="desc">{html.escape(description)}</desc>'
            f'<rect x="0.5" y="0.5" width="{w-1}" height="{h-1}" rx="12" fill="{bg}" stroke="{border}"/>'
            '<g font-family="system-ui, -apple-system, Segoe UI, sans-serif">'
            + txt(22, 35, title, accent, 19, 650) + body + '</g></svg>\n')


def render(data, theme):
    bg, border, fg, muted, accent, track = THEMES[theme]
    footer = f'Public data · {data["date"]} UTC'
    body = ""
    for i, (label, number) in enumerate([
        ("Public repositories", data["repos"]), ("Repository stars", data["stars"]),
        ("Repository forks", data["forks"])
    ]):
        y = 76 + i * 38
        body += txt(22, y, label, fg, 15) + txt(398, y, f"{number:,}", fg, 20, 650, "end")
    body += txt(22, 204, footer, muted, 12)
    yield NAMES[0], svg(TITLES[0], "Public owned repository counts, stars and forks.", 420, 222, theme, body)

    langs = data["languages"]
    total = sum(langs.values())
    top = [(k, v) for k, v in sorted(langs.items(), key=lambda x: (-x[1], x[0])) if v > 0][:4]
    other = total - sum(v for _, v in top)
    if other:
        top.append(("Other", other))
    palette = ["#3178c6", "#d29922", "#2ea043", "#a371f7", "#8b949e"]
    body = f'<rect x="22" y="51" width="376" height="9" rx="4" fill="{track}"/>'
    x = 22.0
    for i, (lang, value) in enumerate(top):
        pct = value / total
        width = 376 * pct
        body += f'<rect x="{x:.2f}" y="51" width="{width:.2f}" height="9" fill="{palette[i]}"/>'
        x += width
        y = 84 + i * 23
        body += f'<circle cx="28" cy="{y-4}" r="4" fill="{palette[i]}"/>'
        body += txt(40, y, lang[:35], fg, 13) + txt(398, y, f"{pct:.1%}", muted, 13, anchor="end")
    if not top:
        body += txt(22, 90, "No language bytes reported.", muted)
    body += txt(22, 204, "Public, non-fork, non-archived repos · bytes", muted, 12)
    yield NAMES[1], svg(TITLES[1], "Language byte distribution; not proficiency.", 420, 222, theme, body)

    values = data["days"]
    peak = max(1, max(values))
    body = txt(22, 59, "30-day public event feed · UTC · today may be incomplete", muted, 13)
    for i, val in enumerate(values):
        x = 22 + i * 27
        h = 89 * val / peak
        body += f'<rect x="{x}" y="{155-h:.2f}" width="20" height="{max(2,h):.2f}" rx="3" fill="{accent if val else track}"><title>Day {i+1}: {val} observed events</title></rect>'
    body += txt(22, 181, "29 days ago", muted, 12) + txt(826, 181, "Today", muted, 12, anchor="end")
    body += txt(22, 205, "Feed capped at 300 events; older activity may be missing." if data["capped"]
                else "Observed public events only; not the full contribution calendar.", muted, 12)
    yield NAMES[2], svg(TITLES[2], "Daily observed public event counts.", 850, 222, theme, body)

    body = txt(22, 80, f'{data["streak"]} observed day(s)', fg, 29, 650)
    body += txt(22, 107, f'{data["active"]} active days in the 30-day feed', muted, 14)
    body += txt(22, 133, "Consecutive observed days through today/yesterday.", muted, 12)
    body += txt(22, 153, "Lower bound; not a full contribution streak.", muted, 12)
    yield NAMES[3], svg(TITLES[3], "Observed consecutive public event days, a lower bound.", 420, 170, theme, body)


def write_cards(data, output):
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as temp:
        stage = Path(temp)
        for theme in THEMES:
            for name, content in render(data, theme):
                ET.fromstring(content)
                (stage / f"{name}-{theme}.svg").write_text(content, encoding="utf-8")
        for path in stage.iterdir():
            os.replace(path, output / path.name)


def self_test():
    today = dt.date(2026, 12, 16)
    repo = {"stargazers_count": 3, "forks_count": 1}
    events = [{"public": True, "created_at": f"2026-12-{d}T12:00:00Z"} for d in (15, 16)]
    events.append({"public": False, "created_at": "2026-12-14T12:00:00Z"})
    data = summarize([repo], {"Python": 50, "TypeScript": 50}, events, today)
    assert data["repos"] == 1 and data["stars"] == 3 and data["forks"] == 1
    assert data["streak"] == 2 and data["active"] == 2 and sum(data["days"]) == 2
    assert summarize([], {}, [], today)["streak"] == 0
    assert summarize([], {}, events[:1], today)["streak"] == 1
    assert summarize([], {}, [events[0]] * 300, today)["capped"]
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        write_cards(data, path)
        assert len(list(path.glob("*.svg"))) == 8
        for p in path.glob("*.svg"):
            ET.parse(p)
            assert "<script" not in p.read_text()
        write_cards(summarize([], {"A&B": 1}, [], today), path)
        assert "A&amp;B" in (path / "top-languages-light.svg").read_text()
    print("Profile widget self-tests passed (privacy, counts, streak, XML, empty data, escaping).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("assets"))
    args = parser.parse_args()
    if args.self_test:
        self_test()
    else:
        write_cards(summarize(*collect(), dt.datetime.now(dt.timezone.utc).date()), args.output)
