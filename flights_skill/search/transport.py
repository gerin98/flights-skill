"""Retrieve Google Flights result pages and retry transient failures."""

from dataclasses import dataclass, replace
import logging
from urllib.parse import urlsplit

import primp
from fast_flights.fetcher import URL
from fast_flights.querying import Query
from selectolax.lexbor import LexborHTMLParser

from ..google import SEARCH_LOG, AccessError, ResponseError, check_response, page_signals
from ..session import RequestLimitError, wait_for_request
from .results import read_results

_LOG = logging.getLogger(__name__)


@dataclass
class _AlternateResultsQuery(Query):
    """Retry a query with a different Google Flights result view."""

    view: str | None = None

    def params(self):
        """Change the result view while keeping the selected flight and filters."""
        params = super().params()
        if self.view is None:
            del params["tfu"]
        else:
            params["tfu"] = self.view
        return params


def fetch_flights_html(query, client):
    """Check status before parsing the HTML."""
    wait_for_request()
    response = client.get(URL, params=query.params())
    if SEARCH_LOG.isEnabledFor(logging.DEBUG):
        path = urlsplit(response.url).path
        if path not in {"/travel/flights", "/travel/flights/search", "/sgsync"}:
            path = "other"
        SEARCH_LOG.debug("HTTP %d path=%s", response.status_code, path)
    check_response(response.url, response.status_code)
    return response.text


def _parse_page(html, selected, currency):
    parser = LexborHTMLParser(html)
    try:
        outbound, results = read_results(parser, selected, currency)
    except ResponseError as error:
        signals = page_signals(parser)
        if SEARCH_LOG.isEnabledFor(logging.DEBUG):
            scripts = parser.css(r"script.ds\:1")
            SEARCH_LOG.debug(
                "html_bytes=%d ds:1_scripts=%d signals=%s",
                len(html.encode("utf-8")), len(scripts), ", ".join(signals) or "none",
            )
        if "unusual traffic" in signals or "captcha" in signals:
            raise AccessError(
                "Google reported unusual traffic or a CAPTCHA. Retry later."
            ) from error
        if "consent" in signals:
            raise AccessError("Google requested consent. Open Google Flights manually.") from error
        raise
    SEARCH_LOG.debug("Itineraries before filtering=%d", len(results))
    return parser, outbound, results


def _search_client():
    return primp.Client(
        impersonate="chrome_145", impersonate_os="macos", cookie_store=True,
        referer=True, timeout=12,
    )


def fetch_page(query, selected=None):
    """Return the parsed page, confirmed outbound if selected, and raw/typed flight pairs."""
    # A tight native price cap can remove both result groups, indistinguishable
    # from a broken page. Fetch the uncapped inventory and filter quotes locally.
    # Keep the original query (including the cap) for public itinerary links.
    if query.max_price is not None:
        query = replace(query, max_price=None)
    client = _search_client()
    attempts = (query, _AlternateResultsQuery(**vars(query), view="CgIIAA"),
                _AlternateResultsQuery(**vars(query)))
    failures = []
    for candidate in attempts:
        # Google sometimes keeps returning /sgsync on the same connection.
        # Give the session one retry, then use a fresh client for the last view.
        if len(failures) == 2:
            client = _search_client()
        view = candidate.params().get("tfu", "default")
        SEARCH_LOG.debug("Attempt %d/%d view=%s", len(failures) + 1, len(attempts), view)
        try:
            html = fetch_flights_html(candidate, client)
            return _parse_page(html, selected, candidate.currency)
        except AccessError as error:
            SEARCH_LOG.debug("Stopped: %s", error)
            raise
        except RequestLimitError:
            raise
        except ResponseError as error:
            reason = str(error)
        except (primp.RequestError, primp.DecodeError, primp.BodyError) as error:
            reason = f"transport failure ({type(error).__name__})"
        SEARCH_LOG.debug("Attempt failed: %s", reason)
        failures.append(f"{view}: {reason}")
        _LOG.warning("Flights response failed for view %s: %s", view, reason)
    raise ResponseError("Google Flights search failed after 3 attempts. " + " | ".join(failures))
