"""The dataset has more than 1000 files; Hugging Face lists them 1000 to a page."""
from openalbedo.engine.world_map import list_dataset


class _Resp:
    def __init__(self, items, nxt):
        self._items, self.links = items, ({"next": {"url": nxt}} if nxt else {})

    def raise_for_status(self):
        pass

    def json(self):
        return self._items


class _Sess:
    def __init__(self):
        self.urls = []

    def get(self, url, headers=None, timeout=None):
        self.urls.append(url)
        if "cursor" not in url:
            return _Resp([{"path": f"r{i}.pmtiles"} for i in range(1000)], url + "?cursor=2")
        return _Resp([{"path": "openalbedo-world-overview.pmtiles"}, "not a file"], None)


def test_every_page_is_read():
    s = _Sess()
    files = list_dataset("x/y", sess=s)
    assert len(s.urls) == 2
    assert len(files) == 1001
    assert files[-1]["path"] == "openalbedo-world-overview.pmtiles"
