import datetime
import html
import json
import os
import re
import urllib.request
from zoneinfo import ZoneInfo

ROOT = "1RwbinTbdfT1ie58REFxF6DaayUyg7GH_"
CHANNELS = [("tjrclipsfun", "tjr", "BUFFER_TJR"), ("iguana.7220762", "gattouz", "BUFFER_IGUANA")]


def folder(folder_id):
    url = "https://drive.google.com/embeddedfolderview?id=" + folder_id
    with urllib.request.urlopen(url, timeout=30) as response:
        page = response.read().decode()
    if "flip-entry" not in page and "Sign-in" in page:
        raise RuntimeError("Drive requires sign-in")
    entries = re.findall(r'<a[^>]* href="([^"]+)"[^>]*>.*?<div class="flip-entry-title">(.*?)</div>', page, re.S)
    result = {}
    for link, title in entries:
        match = re.fullmatch(r"https://drive\.google\.com/(?:drive/folders|file/d)/([\w-]+)(?:/view)?(?:\?.*)?", html.unescape(link))
        if match:
            title = html.unescape(title)
            if title in result:
                raise ValueError("Duplicate Drive filename: " + title)
            result[title] = match[1]
    return result


def buffer(key, query, **variables):
    request = urllib.request.Request("https://api.buffer.com/graphql",
        data=json.dumps({"query": query, "variables": variables}).encode(),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.load(response)
    if result.get("errors"):
        raise RuntimeError("Buffer rejected the query: " + query.split("{")[0])
    return result["data"]


def queue(handle, prefix, key, folders):
    organizations = buffer(key, "{account{organizations{id}}}")["account"]["organizations"]
    matches = []
    for org in organizations:
        channels = buffer(key, "query($org:OrganizationId!){channels(input:{organizationId:$org}){id name service isDisconnected isQueuePaused}}", org=org["id"])
        matches.extend((org["id"], c) for c in channels["channels"] if c["name"] == handle and c["service"] == "instagram")
    if len(matches) != 1 or any(matches[0][1][flag] for flag in ("isDisconnected", "isQueuePaused")):
        raise RuntimeError("Unavailable channel: " + handle)
    org, channel = matches[0]
    seen = set()
    cursor = None
    while True:
        posts = buffer(key, "query($org:OrganizationId!,$cursor:String){posts(first:100,after:$cursor,input:{organizationId:$org}){edges{node{channelId assets{source}}}pageInfo{hasNextPage endCursor}}}", org=org, cursor=cursor)["posts"]
        for edge in posts["edges"]:
            post = edge["node"]
            if post["channelId"] == channel["id"]:
                for asset in post["assets"]:
                    seen.update(re.findall(r"(?:[?&]id=|/d/)([\w-]+)", asset["source"] or ""))
        if not posts["pageInfo"]["hasNextPage"]:
            break
        cursor = posts["pageInfo"]["endCursor"]
    files = folder(folders["@" + handle])
    clips = sorted((n, i) for n, i in files.items() if n.lower().startswith(prefix + "-") and n.lower().endswith(".mp4"))
    for name, file_id in clips[:3]:
        if file_id in seen:
            print("Already in Buffer:", name)
            continue
        url = "https://drive.usercontent.google.com/download?id=" + file_id + "&export=download&confirm=t"
        probe = urllib.request.Request(url, headers={"Range": "bytes=0-63"})
        with urllib.request.urlopen(probe, timeout=30) as response:
            if response.read(16)[4:8] != b"ftyp":
                raise RuntimeError("Video unavailable: " + name)
        if os.getenv("CHECK_ONLY") == "true":
            print("Verified", handle, name)
            continue
        item = dict(channelId=channel["id"], text=name[:-4].replace("-", " "), mode="addToQueue",
                    schedulingType="automatic", assets=[{"video": {"url": url}}],
                    metadata={"instagram": {"type": "reel", "shouldShareToFeed": True}})
        result = buffer(key, "mutation($input:CreatePostInput!){createPost(input:$input){__typename ... on PostActionSuccess{post{id status dueAt}}}}", input=item)["createPost"]
        if result.get("post", {}).get("status") != "scheduled":
            raise RuntimeError("Scheduling failed for " + name + ": " + result["__typename"])
        print(handle, name, result["post"]["dueAt"])


if __name__ == "__main__":
    tomorrow = datetime.datetime.now(ZoneInfo("America/New_York")).date() + datetime.timedelta(days=1)
    if os.getenv("CHECK_ONLY") == "true":
        tomorrow = datetime.date(2026, 12, 5)
    days = folder(ROOT)
    if str(tomorrow) not in days:
        raise SystemExit("Missing Drive folder: " + str(tomorrow))
    folders = folder(days[str(tomorrow)])
    for handle, prefix, secret in CHANNELS:
        queue(handle, prefix, os.environ[secret], folders)
