"""Contract tests over real loopback HTTP; legacy trading paths are not used."""

from contextlib import contextmanager
from http.server import ThreadingHTTPServer
import json
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from dashboard.__main__ import BacktestApp, handler_for as dashboard_handler
from dashboard.research_lab_http import ResearchLabHTTP
from dashboard.research_lab_preview import handler_for as preview_handler


class StubResearch:
    def inventory(self):
        return {"sources": [{"id": "sample", "pairs": ["BTC/EUR"]}]}

    def explore(self, params):
        if params.get("source") != "sample":
            raise ValueError("Source inconnue.")
        return {"points": [{"t": 163_000, "i": 0, "mid": 42.0}], "quality": {}}

    def quality(self, params):
        return {"quality": {"status": "incomplete"}}


@contextmanager
def local_server(handler):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize("preview", [False, True])
def test_read_only_lab_dashboard_entry_point(tmp_path, preview):
    data = StubResearch()
    handler = (
        preview_handler(ResearchLabHTTP(data, preview=True))
        if preview else dashboard_handler(BacktestApp(tmp_path, tmp_path, data))
    )
    with local_server(handler) as base:
        with urlopen(base + "/research-lab") as response:
            assert b"Research Lab" in response.read()
        with urlopen(base + "/research-lab.js") as response:
            assert response.headers["Content-Type"].startswith("text/javascript")
        if not preview:
            with urlopen(base) as response:
                assert b'href="/research-lab"' in response.read()
        with urlopen(base + "/api/research-lab/inventory") as response:
            assert response.headers["Cache-Control"] == "no-store"
            assert json.load(response) == {**data.inventory(), "preview": preview}
        with urlopen(base + "/api/research-lab/explore?source=sample") as response:
            assert json.load(response)["points"][0]["mid"] == 42
        with urlopen(base + "/api/research-lab/quality?source=sample") as response:
            assert json.load(response)["quality"]["status"] == "incomplete"
        for path, code in [
            ("/explore?source=../", 400),
            ("/quality?pair=BTC&pair=ETH", 400),
            ("/orders", 404),
        ]:
            with pytest.raises(HTTPError) as error:
                urlopen(base + "/api/research-lab" + path)
            assert error.value.code == code
        for headers in [{"Host": "otherwise.invalid"}, {"Sec-Fetch-Site": "cross-site"}]:
            with pytest.raises(HTTPError) as error:
                urlopen(Request(base + "/api/research-lab/inventory", headers=headers))
            assert error.value.code == 403
        with pytest.raises(HTTPError) as error:
            urlopen(Request(base + "/api/research-lab/explore", data=b"{}"))
        assert error.value.code in {404, 501}
