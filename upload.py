"""Uploads the videos in queue/*.json to YouTube and lets YouTube publish them at their time.

One queue file per video:
{"file": "name.mp4", "title": "...", "description": "...", "tags": [], "publishAt": "2027-01-02T10:00:00+01:00",
 "thumbnail": "name.png", "categoryId": "27", "aiContent": true}
Leave publishAt out to publish straight away. Videos are read from the "videos" branch.
Before each upload the queue file is marked "started" and pushed, so a crash can never post a video twice.
"""
import datetime as dt, json, os, pathlib, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
MAX_A_DAY = 10          # YouTube stops new channels at about 10 uploads in 24 hours
AHEAD = dt.timedelta(hours=20)   # upload at most this long before the publishing time
API = os.environ.get("YT_API", "https://www.googleapis.com")
TOKEN = os.environ.get("YT_TOKEN_URL", "https://oauth2.googleapis.com/token")
FILES = os.environ.get("FILES_URL", f"https://raw.githubusercontent.com/{os.environ.get('GITHUB_REPOSITORY','')}/videos/")
Q, D = pathlib.Path("queue"), pathlib.Path("done")
now = lambda: dt.datetime.now(dt.timezone.utc)

def git(*a): subprocess.run(["git", *a], check=True)
def save(msg):
    git("add", "-A", "queue", "done"); git("commit", "-qm", msg)
    for k in range(4):
        if subprocess.run(["git", "push", "-q"]).returncode == 0: return
        time.sleep(3); git("pull", "-q", "--rebase")
    raise SystemExit("Could not save the state, so nothing more is uploaded.")
def call(url, data=None, head=None, method=None):
    r = urllib.request.Request(url, data=data, headers=head or {}, method=method)
    return urllib.request.urlopen(r, timeout=600)
def why(e):
    try: return json.loads(e.read())["error"]["errors"][0]["reason"]
    except Exception: return f"HTTP {getattr(e, 'code', '?')}"
def access():
    b = urllib.parse.urlencode({"client_id": os.environ["YT_CLIENT_ID"].strip(), "client_secret": os.environ["YT_CLIENT_SECRET"].strip(),
                                "refresh_token": os.environ["YT_REFRESH_TOKEN"].strip(), "grant_type": "refresh_token"}).encode()
    try: return json.loads(call(TOKEN, b).read())["access_token"]
    except urllib.error.HTTPError as e: raise SystemExit(f"Google refused the sign-in keys ({e.code}). Check the three YT_ secrets.")
def load():
    o = []
    for p in sorted(Q.glob("*.json")):
        v = json.loads(p.read_text()); v["_p"] = p
        t = v.get("publishAt"); v["_t"] = dt.datetime.fromisoformat(t).astimezone(dt.timezone.utc) if t else None
        if not v.get("title") or len(v["title"]) > 100 or any(c in v["title"] for c in "<>"): raise SystemExit(f"{p}: title missing, over 100 characters or with < >")
        if len(v.get("description", "").encode()) > 5000: raise SystemExit(f"{p}: description over 5000 bytes")
        o.append(v)
    return sorted(o, key=lambda v: v["_t"] or now())
def upload(v, tok):
    base = v["file"] if v["file"].startswith("https://") else FILES + urllib.parse.quote(v["file"])
    data = call(base).read()
    st = {"privacyStatus": "public", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": v.get("aiContent", True)}
    if v.get("privacy"): st["privacyStatus"] = v["privacy"]
    elif v["_t"] and v["_t"] > now() + dt.timedelta(minutes=10):
        st.update(privacyStatus="private", publishAt=v["_t"].strftime("%Y-%m-%dT%H:%M:%SZ"))
    body = {"snippet": {"title": v["title"], "description": v.get("description", ""), "tags": v.get("tags", []), "categoryId": v.get("categoryId", "27")}, "status": st}
    h = {"Authorization": "Bearer " + tok, "Content-Type": "application/json; charset=UTF-8", "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(len(data))}
    loc = call(API + "/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status", json.dumps(body).encode(), h, "POST").headers["Location"]
    r = json.loads(call(loc, data, {"Authorization": "Bearer " + tok, "Content-Type": "video/mp4"}, "PUT").read())
    if v.get("thumbnail"):
        try:
            t = v["thumbnail"]; img = call(t if t.startswith("https://") else FILES + urllib.parse.quote(t)).read()
            call(API + f"/upload/youtube/v3/thumbnails/set?videoId={r['id']}", img, {"Authorization": "Bearer " + tok, "Content-Type": "image/png" if t.endswith("png") else "image/jpeg"}, "POST")
        except urllib.error.HTTPError as e: v["thumbnailError"] = why(e); print("::warning::thumbnail refused:", v["thumbnailError"])
    return r["id"]
def main():
    items = load(); bad = []
    recent = sum(1 for p in D.glob("*.json") if now() - dt.datetime.fromisoformat(json.loads(p.read_text())["uploadedAt"]) < dt.timedelta(hours=24))
    todo = [v for v in items if not v.get("started") and (not v["_t"] or v["_t"] - now() < AHEAD)]
    for v in items:
        if v.get("started"): bad.append(v["_p"].name); print(f"::error::{v['_p'].name} was started before but not finished. Check the channel before trying again.")
    print(f"{len(items)} in the queue, {len(todo)} due, {recent} uploaded in the last 24 hours")
    if "--check" in sys.argv: return
    tok = access() if todo or os.environ.get("TEST_KEYS") == "true" else None
    if tok: print("Google accepted the keys.")
    for v in todo:
        if recent >= MAX_A_DAY: print("::warning::Daily maximum reached, the rest waits."); break
        p = v["_p"]; clean = {k: x for k, x in v.items() if k[0] != "_"}
        p.write_text(json.dumps({**clean, "started": now().isoformat()}, indent=1, ensure_ascii=False)); save(f"Start {p.stem}")
        try: vid = upload(v, tok)
        except urllib.error.HTTPError as e:   # YouTube said no, so nothing was posted: put it back
            if e.code >= 500: raise   # unclear whether it arrived: keep the "started" mark
            r = why(e); p.write_text(json.dumps({**clean, "lastError": r, "lastTry": now().isoformat()}, indent=1, ensure_ascii=False)); save(f"Refused {p.stem}")
            print(f"::error::{p.name}: YouTube refused it ({r}). It stays in the queue."); bad.append(p.name); break
        clean.pop("lastError", None); clean.pop("lastTry", None)
        if v.get("thumbnailError"): clean["thumbnailError"] = v["thumbnailError"]
        (D / p.name).write_text(json.dumps({**clean, "videoId": vid, "url": f"https://www.youtube.com/watch?v={vid}", "uploadedAt": now().isoformat()}, indent=1, ensure_ascii=False))
        p.unlink(); save(f"Uploaded {p.stem}"); recent += 1; print(f"Uploaded {p.stem}: https://www.youtube.com/watch?v={vid}")
    if bad: sys.exit(1)
if __name__ == "__main__": main()
