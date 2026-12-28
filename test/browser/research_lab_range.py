"""Run with PYTHONPATH=. CHROMIUM_PATH=/path/to/chromium python test/browser/research_lab_range.py."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from playwright.sync_api import sync_playwright
from dashboard.research_lab_preview import handler_for
from dashboard.research_lab_http import ResearchLabHTTP
from dashboard.research_lab_data import ResearchLabData, _parse_utc
from dashboard.research_lab_candles import build
from market_data.kraken.microstructure.collect import Sink


def run():
    with TemporaryDirectory() as d:
        root=Path(d)/"raw"; index=Path(d)/"index"
        s=Sink(root,0,50000000)
        base=_parse_utc("2026-12-03T00:00:00Z")*1000000
        for i in range(120):
            ns=base+i*1200*1000000000
            s.append("trade",ns,ns,session="test",symbol="BTC/EUR",price=str(100+i%7),
                     qty=".2",taker_side="buy" if i%2 else "sell",trade_id=i+1,wire_seq=None)
            s.append("quote",ns+10000000,ns+10000000,session="test",symbol="BTC/EUR",
                     bid="100",ask="102",bid_qty="1",ask_qty="2",wire_seq=None)
        s.close()
        build(root,index)
        with patch.dict(os.environ,{"NEO_RESEARCH_LAB_INDEX_DIR":str(index)}):
            with ThreadingHTTPServer(("127.0.0.1",0),handler_for(
                ResearchLabHTTP(ResearchLabData({"fixture":root}),preview=True))) as srv:
                th=Thread(target=srv.serve_forever,daemon=True); th.start()
                try:
                    with sync_playwright() as pw:
                        b=pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"),
                                             headless=True,args=["--no-sandbox"])
                        p=b.new_page(viewport={"width":1440,"height":920})
                        errors=[]
                        p.on("pageerror",lambda e: errors.append(str(e)))
                        p.goto(f"http://127.0.0.1:{srv.server_port}/research-lab")
                        p.wait_for_function("document.querySelector('#load').disabled === false")
                        p.locator("#full-range").click()
                        p.wait_for_function("document.querySelector('#overview-meta').textContent.includes('120 transactions') && !document.querySelector('#chart-stack').hidden")
                        assert p.locator("#overview-canvas").is_visible()
                        assert p.locator("#price-chart canvas").is_visible()
                        assert "transactions indexées" in p.locator("#price-title").inner_text()
                        assert p.locator('[data-axis=event]').is_disabled()
                        assert p.locator("#load-distribution").is_disabled()
                        assert "120 transactions individuelles" in p.locator("#detail-status").inner_text()
                        whole=(p.locator("#start").input_value(),p.locator("#end").input_value())
                        p.locator("#detail-start").fill("2026-12-03T08:00:00")
                        p.locator("#detail-go").click()
                        p.wait_for_function("document.querySelector('#detail-status').textContent.includes('08:00:00') && document.querySelector('#detail-status').textContent.includes('points tick affichés')")
                        assert p.locator("#overview-canvas").is_visible()
                        assert p.locator("#price-chart canvas").is_visible()
                        assert whole==(p.locator("#start").input_value(),p.locator("#end").input_value())
                        assert "120 transactions" in p.locator("#overview-meta").inner_text()
                        # A clicked candle changes only the detail request, not the overview.
                        box=p.locator("#overview-canvas").bounding_box()
                        with p.expect_response(lambda r: "/api/research-lab/explore?" in r.url) as response:
                            p.locator("#overview-canvas").click(position={"x":64+(box["width"]-79)*.5,"y":box["height"]*.5})
                        assert response.value.ok
                        p.wait_for_function("document.querySelector('#detail-status').textContent.includes('points tick affichés')")
                        assert whole==(p.locator("#start").input_value(),p.locator("#end").input_value())
                        assert p.locator("#overview-canvas").is_visible()
                        p.locator("#detail-full").click()
                        p.wait_for_function("document.querySelector('#price-title').textContent.includes('transactions indexées') && document.querySelector('#detail-status').textContent.includes('120 transactions individuelles')")
                        assert p.locator("#overview-canvas").is_visible()
                        p.locator("#view-mode").select_option("ticks")
                        p.locator("#full-range").click()
                        p.wait_for_function("document.querySelector('#lab-status').textContent.includes('transactions individuelles affichées')")
                        assert not p.locator("#overview-canvas").is_visible()
                        assert p.locator("#price-chart canvas").is_visible()
                        # Existing single-chart mode and zoom remain available.
                        p.locator("#view-mode").select_option("auto")
                        p.locator("#full-range").click()
                        p.wait_for_function("document.querySelector('#lab-status').textContent.includes('fragments indexés') && !document.querySelector('#chart-stack').hidden")
                        assert "Chandeliers" in p.locator("#price-title").inner_text()
                        assert p.locator("#price-chart canvas").is_visible()
                        assert p.locator('[data-axis=event]').is_disabled()
                        assert p.locator("#load-distribution").is_disabled()
                        assert "120 / 120 fragments indexés" in p.locator("#lab-status").inner_text()
                        p.locator("#view-mode").select_option("line")
                        p.locator("#load").click()
                        p.wait_for_function("document.querySelector('#price-title').textContent.includes('Clôtures agrégées')")
                        assert p.locator("#price-chart canvas").is_visible()
                        p.locator("#view-mode").select_option("candles")
                        p.locator("#load").click()
                        p.wait_for_function("document.querySelector('#price-title').textContent.includes('Chandeliers')")

                        for _ in range(12):
                            if not p.locator("#ticks-zoom").is_disabled():break
                            p.locator("#zoom-in").click()
                        assert not p.locator("#ticks-zoom").is_disabled()
                        p.locator("#ticks-zoom").click()
                        p.wait_for_function("document.querySelector('#price-title').textContent.includes('cotations') && !document.querySelector('#chart-stack').hidden")
                        assert not p.locator('[data-axis=event]').is_disabled()
                        assert p.locator("#price-chart canvas").is_visible()
                        assert not errors,errors
                        print("DUAL OVERVIEW + NATIVE DETAIL + SINGLE RANGE BROWSER PASS")
                        b.close()
                finally:
                    srv.shutdown(); th.join()

if __name__=="__main__":
    run()
