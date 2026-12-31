"""Uploads the videos in queue/*.json to YouTube and lets YouTube publish them at their time.

One queue file per video:
{"file": "name.mp4", "title": "...", "description": "...", "tags": [], "publishAt": "2027-01-02T10:00:00+01:00",
 "thumbnail": "name.png", "categoryId": "27", "aiContent": true}
Leave publishAt out to publish straight away. Videos are read from the "videos" branch.
Before each upload the queue file is marked "started" and pushed, so a crash can never post a video twice.
"""
import datetime as dt, json, os, pathlib, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
MAX_A_DAY = 15          # our own brake; YouTube refuses by itself when its daily limit is reached
CHANNEL = os.environ.get("YT_CHANNEL", "UCL5k_X1vp90G6YmMuE71Fgw")   # uploads go to this channel only
AHEAD = dt.timedelta(hours=26)   # upload at most this long before the publishing time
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
def thumb(tok, vid, t):
    """Sets the picture of a video or Short. YouTube takes it for Shorts only after processing, so this waits for that (at most 5 minutes)."""
    img = call(t if t.startswith("https://") else FILES + urllib.parse.quote(t)).read()
    for k in range(30):
        i = yt(tok, f"videos?part=snippet,status,processingDetails&id={vid}")["items"][0]
        if i["snippet"]["channelId"] != CHANNEL: raise SystemExit("That video is not on this channel.")
        if i["status"].get("uploadStatus") == "processed" and i.get("processingDetails", {}).get("processingStatus") != "processing": break
        time.sleep(10)
    call(API + f"/upload/youtube/v3/thumbnails/set?videoId={vid}", img, {"Authorization": "Bearer " + tok, "Content-Type": "image/png" if t.endswith("png") else "image/jpeg"}, "POST")
def edit(tok, v):
    """{"edit": "videoId", "title"/"description"/"tags": new values, "thumbnail": "name.jpg", "playlist": "name"} changes a video that is already on the channel."""
    vid = v["edit"]
    if any(k in v for k in ("title", "description", "tags")):
        i = yt(tok, f"videos?part=snippet&id={vid}")["items"][0]
        if i["snippet"]["channelId"] != CHANNEL: raise SystemExit("That video is not on this channel.")
        sn = {k: i["snippet"][k] for k in ("title", "description", "tags", "categoryId", "defaultLanguage", "defaultAudioLanguage") if k in i["snippet"]}
        sn.update({k: v[k] for k in ("title", "description", "tags") if k in v})
        yt(tok, "videos?part=snippet", {"id": vid, "snippet": sn}, "PUT")
    if v.get("publishNow") or v.get("publishAt"):   # publishes or re-times a waiting video, without a new upload
        i = yt(tok, f"videos?part=snippet,status&id={vid}")["items"][0]
        if i["snippet"]["channelId"] != CHANNEL: raise SystemExit("That video is not on this channel.")
        st = {k: i["status"][k] for k in ("embeddable", "license", "publicStatsViewable", "selfDeclaredMadeForKids") if k in i["status"]}
        if v.get("publishAt"):
            if i["status"]["privacyStatus"] != "private": raise SystemExit("That video is already public, so its time can't change.")
            st.update(privacyStatus="private", publishAt=dt.datetime.fromisoformat(v["publishAt"]).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        else: st["privacyStatus"] = "public"
        yt(tok, "videos?part=status", {"id": vid, "status": {**st, "containsSyntheticMedia": True}}, "PUT")
    if v.get("keepPrivate"):   # takes a waiting video off the schedule; it stays on the channel as private
        i = yt(tok, f"videos?part=snippet,status&id={vid}")["items"][0]
        if i["snippet"]["channelId"] != CHANNEL: raise SystemExit("That video is not on this channel.")
        if i["status"]["privacyStatus"] != "private": raise SystemExit("That video is already public, so it is left alone.")
        st = {k: i["status"][k] for k in ("embeddable", "license", "publicStatsViewable", "selfDeclaredMadeForKids") if k in i["status"]}
        yt(tok, "videos?part=status", {"id": vid, "status": {**st, "privacyStatus": "private", "containsSyntheticMedia": True}}, "PUT")
    if v.get("thumbnail"): thumb(tok, vid, v["thumbnail"])
    if v.get("playlist"): playlist(tok, v["playlist"], vid)
def report(tok):
    c = yt(tok, "channels?part=statistics,contentDetails&mine=true")["items"][0]; s = c["statistics"]
    print("REPORT channel | views", s.get("viewCount"), "| subscribers", s.get("subscriberCount"), "| videos", s.get("videoCount"))
    up = yt(tok, "playlistItems?part=contentDetails&maxResults=50&playlistId=" + c["contentDetails"]["relatedPlaylists"]["uploads"])["items"]
    for i in yt(tok, "videos?part=snippet,status,statistics&id=" + ",".join(x["contentDetails"]["videoId"] for x in up))["items"]:
        t = i["statistics"]; st = i["status"]
        print("REPORT", i["id"], "|", st["privacyStatus"], st.get("publishAt", ""), "|", st.get("uploadStatus"), "| views", t.get("viewCount"), "| likes", t.get("likeCount"), "| comments", t.get("commentCount"), "|", i["snippet"]["title"], "| own Shorts picture:", i["snippet"].get("thumbnails", {}).get("shortsAspectRatio", {}).get("url", "no"))
    try:
        for i in yt(tok, f"commentThreads?part=snippet&maxResults=30&order=time&allThreadsRelatedToChannelId={CHANNEL}")["items"]:
            q = i["snippet"]["topLevelComment"]["snippet"]; print("REPORT comment |", i["snippet"].get("videoId"), "|", q["publishedAt"], "|", " ".join(q["textOriginal"].split())[:400])
    except urllib.error.HTTPError as e: print("REPORT comments not readable:", why(e))
def load():
    o = []
    for p in sorted(Q.glob("*.json")):
        v = json.loads(p.read_text()); v["_p"] = p
        t = v.get("publishAt"); v["_t"] = dt.datetime.fromisoformat(t).astimezone(dt.timezone.utc) if t else None
        if v.get("edit"): v.setdefault("title", "-")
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
    if v.get("thumbnail"):   # the video is posted by now, so a problem with the picture never stops the rest
        try: thumb(tok, r["id"], v["thumbnail"])
        except (urllib.error.URLError, KeyError, IndexError) as e: v["thumbnailError"] = why(e) if hasattr(e, "read") else repr(e); print("::warning::thumbnail refused:", v["thumbnailError"])
    return r["id"]
def main():
    items = load(); bad = []
    edits = [v for v in items if v.get("edit")]; items = [v for v in items if not v.get("edit")]
    recent = sum(1 for p in D.glob("*.json") if "uploadedAt" in p.read_text() and now() - dt.datetime.fromisoformat(json.loads(p.read_text())["uploadedAt"]) < dt.timedelta(hours=24))
    todo = [v for v in items if not v.get("started") and (not v["_t"] or v["_t"] - now() < AHEAD)]
    for v in items:
        if v.get("started"): bad.append(v["_p"].name); print(f"::error::{v['_p'].name} was started before but not finished. Check the channel before trying again.")
    print(f"{len(items)} in the queue, {len(todo)} due, {len(edits)} changes, {recent} uploaded in the last 24 hours")
    if "--check" in sys.argv: return
    tok = access() if todo or edits or os.environ.get("TEST_KEYS") == "true" else None
    if tok: print("Google accepted the keys."); right_channel(tok)
    for v in edits:
        p = v["_p"]; clean = {k: x for k, x in v.items() if k[0] != "_"}
        if clean.get("title") == "-": del clean["title"]
        try: edit(tok, clean)
        except (urllib.error.HTTPError, KeyError, IndexError) as e: print(f"::error::{p.name}: change refused ({why(e) if hasattr(e, 'read') else e!r}). It stays in the queue."); bad.append(p.name); continue
        (D / p.name).write_text(json.dumps({**clean, "changedAt": now().isoformat()}, indent=1, ensure_ascii=False)); p.unlink(); print("Changed", p.stem)
    if edits: save("Change videos on the channel") if subprocess.run(["git", "status", "--porcelain", "queue", "done"], capture_output=True).stdout else None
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
    if os.environ.get("TEST_KEYS") == "true": report(tok)
    if bad: sys.exit(1)
if __name__ == "__main__": main()
