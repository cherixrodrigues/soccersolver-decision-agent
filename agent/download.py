"""Download the public Transfermarkt dataset (~210 MB, CC0)."""
import urllib.request

from agent.data import DB, DB_URL

if __name__ == "__main__":
    DB.parent.mkdir(exist_ok=True)
    print(f"Downloading {DB_URL} -> {DB}")
    urllib.request.urlretrieve(DB_URL, DB)
    print("done")
