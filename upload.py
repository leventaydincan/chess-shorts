"""Uploads the videos in queue/*.json to YouTube and lets YouTube publish them at their time.

One queue file per video:
{"file": "name.mp4", "title": "...", "description": "...", "tags": [], "publishAt": "2027-01-02T10:00:00+01:00",
 "thumbnail": "name.png", "categoryId": "27", "aiContent": true}
Leave publishAt out to publish straight away. Videos are read from the "videos" branch.
Before each upload the queue file is marked "started" and pushed, so a crash can never post a video twice.
"""
import datetime as dt, json, os, pathlib, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
MAX_A_DAY = 10          # YouTube stops new channels at about 10 uploads in 24 hours
CHANNEL = os.environ.get("YT_CHANNEL", "UCL5k_X1vp90G6YmMuE71Fgw")   # uploads go to this channel only
AHEAD = dt.timedelta(hours=48)   # upload at most this long before the publishing time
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
    except urllib.error.HTTPError as e:
        try: r = json.loads(e.read()); r = f"{r.get('error')}: {r.get('error_description')}"
        except Exception: r = "no reason given"
        i, c, t = (os.environ[k].strip() for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"))
        print("Do the keys look right? id:", i.endswith(".apps.googleusercontent.com"), "| secret:", c.startswith("GOCSPX-"), "| refresh token:", t.startswith("1//"), "| access token pasted instead:", t.startswith("ya29."), "| authorization code pasted instead:", t.startswith("4/"))
        raise SystemExit(f"Google refused the sign-in keys ({e.code}, {r}). Check the three YT_ secrets.")
def yt(tok, path, body=None, method=None):
    h = {"Authorization": "Bearer " + tok, "Content-Type": "application/json; charset=UTF-8"}
    x = call(API + "/youtube/v3/" + path, json.dumps(body).encode() if body is not None else None, h, method or ("POST" if body is not None else "GET")).read()
    return json.loads(x) if x else {}
def right_channel(tok):
    try: i = yt(tok, "channels?part=snippet,status&mine=true").get("items", [])
    except urllib.error.HTTPError as e:
        try: m = json.loads(e.read())["error"]; m = f"{m['errors'][0]['reason']}: {m['message']}"
        except Exception: m = f"HTTP {e.code}"
        raise SystemExit(f"YouTube refused the channel check ({m}).")
    if not i or i[0]["id"] != CHANNEL: raise SystemExit("The keys belong to another channel, so nothing is uploaded.")
    print("Connected to the right channel:", i[0]["snippet"]["title"], "| long uploads:", i[0].get("status", {}).get("longUploadsStatus"))
def playlist(tok, name, vid):
    """Adds a video to a playlist of this channel once, and makes the playlist if it isn't there."""
    ls, page = {}, ""
    while True:
        a = yt(tok, "playlists?part=snippet&mine=true&maxResults=50" + page)
        ls.update({p["snippet"]["title"]: p["id"] for p in a["items"]})
        if not a.get("nextPageToken"): break
        page = "&pageToken=" + a["nextPageToken"]
    pid = ls.get(name) or yt(tok, "playlists?part=snippet,status", {"snippet": {"title": name}, "status": {"privacyStatus": "public"}})["id"]
    try:
        if yt(tok, f"playlistItems?part=id&playlistId={pid}&videoId={vid}")["items"]: return
    except urllib.error.HTTPError as e:
        if e.code != 404: raise
    for k in range(4):   # a new playlist can need a moment
        try: return yt(tok, "playlistItems?part=snippet", {"snippet": {"playlistId": pid, "resourceId": {"kind": "youtube#video", "videoId": vid}}})
        except urllib.error.HTTPError as e:
            if e.code not in (404, 409) or k == 3: raise
            time.sleep(5)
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
    if tok: print("Google accepted the keys."); right_channel(tok)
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
        if v.get("playlist"):
            try: playlist(tok, v["playlist"], vid)
            except (urllib.error.HTTPError, KeyError) as e: clean["playlistError"] = why(e) if hasattr(e, "read") else str(e); print("::warning::playlist refused:", clean["playlistError"])
        (D / p.name).write_text(json.dumps({**clean, "videoId": vid, "url": f"https://www.youtube.com/watch?v={vid}", "uploadedAt": now().isoformat()}, indent=1, ensure_ascii=False))
        p.unlink(); save(f"Uploaded {p.stem}"); recent += 1; print(f"Uploaded {p.stem}: https://www.youtube.com/watch?v={vid}")
    if bad: sys.exit(1)
if __name__ == "__main__": main()
