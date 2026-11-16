"""Download the public Transfermarkt dataset (~210 MB, CC0)."""
import shutil
import urllib.request

from agent.data import DB, DB_URL

if __name__ == "__main__":
    DB.parent.mkdir(exist_ok=True)
    print(f"Downloading {DB_URL} -> {DB}")
    # the bucket rejects urllib's default User-Agent (HTTP 403)
    req = urllib.request.Request(DB_URL, headers={"User-Agent": "soccersolver-decision-agent/1.0"})
    tmp = DB.with_suffix(".part")
    with urllib.request.urlopen(req) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f, length=1 << 20)
    tmp.replace(DB)  # never leave a half-written database behind
    print(f"done ({DB.stat().st_size / 1e6:.0f} MB)")
