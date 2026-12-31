#!/usr/bin/env python3
"""Protogen Systems plugin status board.

Compares, for every plugin in plugins.json:
  Live       - the commit PluginHub ships (CometWorks/se1-pulsar-hub/Plugins/<file>.xml)
  Submitted  - open PluginHub pull requests by our authors that change that file
  Dev        - commits in the plugin's own repo newer than what is live
  Announced  - the last version recorded in announced.json (what Discord was told)

and keeps ONE Discord message up to date through a webhook (edited in place).

Environment:
  DISCORD_WEBHOOK  the #plugin-status webhook URL (a secret; never commit it)
  GITHUB_TOKEN     provided automatically inside GitHub Actions

Run with --dry-run to print the message instead of posting it.
Standard library only.
"""
import json, os, re, sys, time, urllib.error, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "plugins.json")
ANNOUNCED = os.path.join(HERE, "announced.json")
STATE = os.path.join(HERE, "state.json")
TOKEN = os.environ.get("GITHUB_TOKEN", "")
UA = "protogen-status"

GREEN, YELLOW, BLUE, ORANGE, GREY = 0x3BA55D, 0xF2B233, 0x33C6F2, 0xE67E22, 0x747F8D

# ------------------------------------------------------------------ http
def http(url, method="GET", body=None, headers=None, allow_404=False):
    h = {"User-Agent": UA}
    if headers: h.update(headers)
    data = None
    if body is not None:
        data = json.dumps(body).encode(); h["Content-Type"] = "application/json"
    for attempt in range(3):
        req = urllib.request.Request(url, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return r.status, raw
        except urllib.error.HTTPError as e:
            if e.code == 404 and allow_404:
                return 404, b""
            if e.code == 429 or e.code >= 500:  # rate limited or flaky: wait and retry
                wait = float(e.headers.get("Retry-After", "2") or 2)
                time.sleep(min(wait, 30)); continue
            raise RuntimeError(f"{method} {url.split('?')[0]} -> HTTP {e.code}: {e.read()[:300]!r}")
        except urllib.error.URLError:
            time.sleep(2)
    raise RuntimeError(f"{method} {url} failed after retries")

def gh(path):
    h = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if TOKEN: h["Authorization"] = f"Bearer {TOKEN}"
    _, raw = http("https://api.github.com" + path, headers=h)
    return json.loads(raw)

def gh_paged(path):
    out, page = [], 1
    while True:
        sep = "&" if "?" in path else "?"
        items = gh(f"{path}{sep}per_page=100&page={page}")
        out += items
        if len(items) < 100: return out
        page += 1

def raw_file(repo, ref, path):
    code, raw = http(f"https://raw.githubusercontent.com/{repo}/{ref}/{path}", allow_404=True)
    return None if code == 404 else raw.decode("utf-8", "replace")

# ------------------------------------------------------------------ data
def parse_manifest(text):
    """PluginHub XML -> {commit, repo, name}."""
    root = ET.fromstring(text.encode())
    def get(tag):
        el = root.find(tag)
        return el.text.strip() if el is not None and el.text else None
    return {"commit": get("Commit"), "repo": get("RepoId"), "name": get("FriendlyName")}

VERSION_SOURCES = [
    ("Directory.Build.props", re.compile(r"<Version>\s*([0-9][^<\s]*)\s*</Version>")),
    ("ClientPlugin/BuildVersion.cs", re.compile(r'const\s+string\s+Version\s*=\s*"([^"]+)"')),
    ("Version.Build.props", re.compile(r"<Version>\s*([0-9][^<\s]*)\s*</Version>")),
]

_version_cache = {}
def version_at(repo, ref):
    """The plugin's version at a commit, read from the files the Protogen repos use."""
    if not ref: return None
    key = (repo, ref)
    if key not in _version_cache:
        found = None
        for path, rx in VERSION_SOURCES:
            text = raw_file(repo, ref, path)
            m = rx.search(text or "")
            if m: found = m.group(1); break
        _version_cache[key] = found
    return _version_cache[key]

def open_prs(cfg):
    """Open PluginHub PRs by our authors -> {hub_file: [pr info, ...]}."""
    hub, authors = cfg["hub_repo"], {a.lower() for a in cfg["authors"]}
    wanted = {p["hub_file"] for p in cfg["plugins"]}
    found = {}
    for pr in gh_paged(f"/repos/{hub}/pulls?state=open"):
        if pr["user"]["login"].lower() not in authors: continue
        head_repo = (pr.get("head") or {}).get("repo") or {}
        head_sha = pr["head"]["sha"]
        for f in gh_paged(f"/repos/{hub}/pulls/{pr['number']}/files"):
            name = f["filename"].split("/")[-1]
            if not f["filename"].startswith("Plugins/") or name not in wanted: continue
            if f.get("status") == "removed": continue
            text = raw_file(head_repo.get("full_name", hub), head_sha, f["filename"])
            man = parse_manifest(text) if text else {}
            found.setdefault(name, []).append({
                "number": pr["number"], "url": pr["html_url"], "title": pr["title"],
                "created": pr["created_at"], "draft": pr.get("draft", False),
                "commit": man.get("commit"),
            })
    return found

def compare(repo, base, head):
    """How far `head` (a branch or sha) is ahead of `base`."""
    try:
        c = gh(f"/repos/{repo}/compare/{base}...{head}")
    except RuntimeError as e:
        return {"error": str(e)}
    commits = c.get("commits") or []
    last = commits[-1] if commits else None
    return {
        "ahead": c.get("ahead_by", 0), "behind": c.get("behind_by", 0),
        "last_date": last["commit"]["committer"]["date"] if last else None,
        "last_msg": last["commit"]["message"].splitlines()[0] if last else None,
        "head_sha": c.get("merge_base_commit", {}).get("sha") if not commits else last["sha"],
    }

def repo_head(repo):
    info = gh(f"/repos/{repo}")
    br = info["default_branch"]
    head = gh(f"/repos/{repo}/commits/{br}")
    return br, head["sha"], head["commit"]["committer"]["date"], head["commit"]["message"].splitlines()[0]

def commit_date(repo, sha):
    try: return gh(f"/repos/{repo}/commits/{sha}")["commit"]["committer"]["date"]
    except RuntimeError: return None

# ------------------------------------------------------------------ build
def collect(cfg, announced):
    prs = open_prs(cfg)
    rows = []
    for p in cfg["plugins"]:
        repo = p["repo"]
        row = {"name": p["name"], "repo": repo, "errors": []}
        try:
            text = raw_file(cfg["hub_repo"], cfg["hub_branch"], f"Plugins/{p['hub_file']}")
            live = parse_manifest(text) if text else None
            row["live"] = live and {"commit": live["commit"], "version": version_at(repo, live["commit"]),
                                    "date": commit_date(repo, live["commit"])}
            br, head_sha, head_date, head_msg = repo_head(repo)
            row["head"] = {"branch": br, "commit": head_sha, "date": head_date, "msg": head_msg,
                           "version": version_at(repo, head_sha)}
            row["dev"] = compare(repo, live["commit"], br) if live else None
            subs = []
            for pr in prs.get(p["hub_file"], []):
                pr["version"] = version_at(repo, pr["commit"])
                pr["beyond"] = compare(repo, pr["commit"], br)["ahead"] if pr["commit"] else None
                subs.append(pr)
            row["submitted"] = subs
            row["announced"] = announced.get(p["name"])
        except Exception as e:  # one broken plugin must not blank the whole board
            row["errors"].append(str(e)[:200])
        rows.append(row)
    return rows

def short(sha): return f"`{sha[:7]}`" if sha else "`-------`"

def ts(iso, style="R"):
    if not iso: return "?"
    t = int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())
    return f"<t:{t}:{style}>"

def ver(v): return f"v{v}" if v else "version ?"

def state_of(row):
    if row["errors"]: return "error"
    live = row.get("live")
    if live and row.get("announced") and live.get("version") and row["announced"] != live["version"]:
        return "announce"
    if row.get("submitted"): return "submitted"
    if not live: return "unlisted"
    if row.get("dev") and row["dev"].get("ahead", 0) > 0: return "dev"
    return "current"

STATE_LOOK = {
    "announce": (ORANGE, "📢 Needs announcement"),
    "submitted": (YELLOW, "🟡 Update submitted"),
    "dev": (BLUE, "🔵 Unreleased changes"),
    "current": (GREEN, "🟢 Up to date"),
    "unlisted": (GREY, "⚪ Not on PluginHub"),
    "error": (GREY, "⚠️ Check failed"),
}

def embed_for(row):
    st = state_of(row)
    color, label = STATE_LOOK[st]
    lines = []
    if row["errors"]:
        lines.append("⚠️ " + "; ".join(row["errors"]))
    live = row.get("live")
    if live:
        lines.append(f"🟢 **Live** {ver(live['version'])} · {short(live['commit'])} · since {ts(live.get('date'), 'D')}")
    elif not row["errors"]:
        lines.append("🟢 **Live** not on PluginHub yet")
    for pr in row.get("submitted") or []:
        draft = " (draft)" if pr["draft"] else ""
        extra = f" · {pr['beyond']} newer commits since" if pr.get("beyond") else ""
        lines.append(f"🟡 **Submitted** {ver(pr['version'])} · [PR #{pr['number']}]({pr['url']}){draft} · waiting {ts(pr['created'])}{extra}")
    dev, head = row.get("dev"), row.get("head")
    if head:
        if dev and dev.get("error"):
            lines.append("🔵 **In development** couldn't compare with the live commit")
        elif dev and dev["ahead"]:
            lines.append(f"🔵 **In development** {ver(head['version'])} · **{dev['ahead']}** commits since live · latest {ts(head['date'])}")
            lines.append(f"\u2003↳ *{head['msg'][:90]}*")
        elif live:
            lines.append("🔵 **In development** nothing newer than live")
        else:
            lines.append(f"🔵 **In development** {ver(head['version'])} · latest {ts(head['date'])}")
    if row.get("announced"):
        mark = " ← announce the new version" if st == "announce" else ""
        lines.append(f"📢 **Announced** v{row['announced']}{mark}")
    else:
        lines.append("📢 **Announced** not recorded in announced.json")
    return {"title": f"{row['name']}  ·  {label}", "url": f"https://github.com/{row['repo']}",
            "description": "\n".join(lines)[:4000], "color": color}

def build_message(rows):
    counts = {}
    for r in rows: counts[state_of(r)] = counts.get(state_of(r), 0) + 1
    order = ["announce", "submitted", "dev", "current", "unlisted", "error"]
    summary = "  ·  ".join(f"{STATE_LOOK[s][1]}: **{counts[s]}**" for s in order if counts.get(s))
    now = datetime.now(timezone.utc)
    header = {
        "title": "🛰️ Protogen Systems · Plugin Status",
        "description": f"{summary}\n\nUpdated {ts(now.isoformat(), 'R')}. Checks run every 30 minutes.\n"
                       "**Live** = what players get from PluginHub · **Submitted** = PluginHub PR awaiting review · "
                       "**In development** = commits in the repo newer than live · **Announced** = last version in announced.json",
        "color": BLUE, "timestamp": now.isoformat(),
        "footer": {"text": "Edit announced.json after posting a release in #announcements"},
    }
    # Discord allows 10 embeds and 6000 characters per message
    embeds = [header] + [embed_for(r) for r in rows]
    if len(embeds) > 10:
        embeds = embeds[:9] + [{"description": f"…and {len(embeds) - 9} more plugins", "color": GREY}]
    while sum(len(json.dumps(e)) for e in embeds) > 5800:
        for e in embeds[1:]: e["description"] = e["description"][: max(200, len(e["description"]) - 150)]
    return {"username": "Plugin Status", "embeds": embeds, "allowed_mentions": {"parse": []}}

def change_notes(rows, prev):
    """Short notes for things that changed since the last run (went live, new PR)."""
    notes, now_state = [], {}
    for r in rows:
        live = (r.get("live") or {}).get("commit")
        prs = sorted(pr["number"] for pr in r.get("submitted") or [])
        now_state[r["name"]] = {"live": live, "prs": prs}
        old = prev.get(r["name"])
        if not old or r["errors"]: continue
        if live and old.get("live") and live != old["live"]:
            notes.append(f"🚀 **{r['name']}** {ver(r['live']['version'])} is now **live on PluginHub**. Remember to announce it!")
        for n in prs:
            if n not in old.get("prs", []):
                notes.append(f"📤 **{r['name']}** update submitted to PluginHub (PR #{n}).")
    return notes, now_state

# ------------------------------------------------------------------ discord
def webhook_send(url, payload, message_id=None):
    base = url.split("?")[0]
    if message_id:
        code, _ = http(f"{base}/messages/{message_id}", "PATCH", payload, allow_404=True)
        if code != 404: return message_id
    _, raw = http(f"{base}?wait=true", "POST", payload)
    return json.loads(raw)["id"]

def load(path, default):
    try:
        with open(path, encoding="utf-8") as f: return json.load(f)
    except FileNotFoundError:
        return default

def main():
    dry = "--dry-run" in sys.argv
    cfg = load(CONFIG, None)
    announced = load(ANNOUNCED, {})
    state = load(STATE, {})
    rows = collect(cfg, announced)
    msg = build_message(rows)
    notes, now_state = change_notes(rows, state.get("plugins", {}))

    if dry:
        print(json.dumps(msg, indent=2, ensure_ascii=False))
        for n in notes: print("NOTE:", n)
        return

    hook = os.environ.get("DISCORD_WEBHOOK")
    if not hook:
        sys.exit("DISCORD_WEBHOOK is not set. Add it under the repo's Settings > Secrets and variables > Actions.")
    if cfg.get("post_changes", True) and state.get("plugins"):
        for n in notes:
            webhook_send(hook, {"username": "Plugin Status", "content": n, "allowed_mentions": {"parse": []}})
    state["message_id"] = webhook_send(hook, msg, state.get("message_id"))
    state["plugins"] = now_state
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2); f.write("\n")
    print(f"Status message {state['message_id']} updated; {len(notes)} change notes.")

if __name__ == "__main__":
    main()
