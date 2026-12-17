"""RSS collection."""
from .parser import FEEDS, feed_items
from .database import record_feed


def sync(db, client):
    items = 0
    for kind, url in FEEDS.items():
        raw, _ = client.get(url, 8*1024*1024)
        record_feed(db, url, raw, kind)
        items += len(feed_items(raw, kind))
    print(f'RSS: {len(FEEDS)} feeds, {items} items', flush=True)
    print('Sync completed successfully.', flush=True)
