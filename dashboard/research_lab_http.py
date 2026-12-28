"""Loopback, read-only HTTP surface for the Research Lab (dashboard and preview)."""

import logging
from threading import BoundedSemaphore, Lock
from urllib.parse import parse_qs

from dashboard.research_lab_data import ResearchLabData


class ResearchLabHTTP:
    def __init__(self, data=None, *, preview=False):
        self.data = data
        self.configuration = Lock()
        self.preview = preview
        self.slots = BoundedSemaphore(2)

    def serve(self, handler, parsed):
        if not parsed.path.startswith("/api/research-lab/"):
            return False
        actions = {
            "/api/research-lab/inventory": "inventory",
            "/api/research-lab/explore": "explore",
            "/api/research-lab/candles": "candles",
            "/api/research-lab/trade-ticks": "trade_ticks",
            "/api/research-lab/quality": "quality",
            "/api/research-lab/distribution": "distribution",
        }
        action = actions.get(parsed.path)
        if action is None:
            handler.send(404, {"error": "Fonction de recherche indisponible."})
            return True
        host = handler.headers.get("Host", "").partition(":")[0]
        if host not in {"127.0.0.1", "localhost"} or handler.headers.get(
            "Sec-Fetch-Site"
        ) in {"cross-site", "same-site"}:
            handler.send(403, {"error": "Accès réservé au navigateur local ou au tunnel SSH."})
            return True
        if not self.slots.acquire(blocking=False):
            handler.send(429, {"error": "Deux lectures sont déjà en cours. Réessaye dans un instant."})
            return True
        try:
            if len(parsed.query) > 2048:
                raise ValueError("Paramètres trop longs.")
            query = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=12)
            if any(len(values) != 1 for values in query.values()):
                raise ValueError("Paramètre répété.")
            params = {name: values[0] for name, values in query.items()}
            if self.data is None:
                try:
                    with self.configuration:
                        if self.data is None:
                            self.data = ResearchLabData()
                except (ValueError, KeyError, TypeError):
                    logging.getLogger(__name__).exception("Invalid Research Lab source configuration")
                    handler.send(503, {"error": "Configuration des sources de recherche invalide."})
                    return True
            if not hasattr(self.data, action):
                handler.send(404, {"error": "Fonction de recherche indisponible."})
                return True
            if action == "inventory":
                value = self.data.inventory()
                value = {**value, "preview": self.preview}
            else:
                value = getattr(self.data, action)(params)
            handler.send(200, value)
        except (ValueError, KeyError) as error:
            handler.send(400, {"error": str(error)})
        except OSError:
            logging.getLogger(__name__).exception("Research data unavailable")
            handler.send(503, {"error": "Source locale indisponible ou illisible."})
        finally:
            self.slots.release()
        return True
