"""Turns the form of the "Add a video" workflow into a queue file."""
import datetime as dt, json, os, re
from zoneinfo import ZoneInfo
e = os.environ; t = e["WHEN"].strip()
v = {"file": e["FILE"].strip(), "title": e["TITLE"].strip(), "description": e.get("DESCRIPTION", "").replace("\\n", "\n"), "tags": [x.strip() for x in e.get("TAGS", "").split(",") if x.strip()], "aiContent": e.get("AI", "true") == "true"}
if e.get("THUMBNAIL", "").strip(): v["thumbnail"] = e["THUMBNAIL"].strip()
if t and t.lower() != "now":
    d = dt.datetime.strptime(t, "%Y-%m-%d %H:%M").replace(tzinfo=ZoneInfo("Europe/Amsterdam"))
    if d < dt.datetime.now(d.tzinfo): raise SystemExit("That time is in the past.")
    v["publishAt"] = d.isoformat()
n = re.sub(r"[^a-z0-9]+", "-", v["title"].lower()).strip("-")[:50] or "video"
p = f"queue/{dt.datetime.now(dt.timezone.utc):%Y%m%d%H%M%S}-{n}.json"
os.makedirs("queue", exist_ok=True); open(p, "w").write(json.dumps(v, indent=1, ensure_ascii=False)); print("Added", p)
