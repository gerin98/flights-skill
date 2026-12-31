"""Parse Google Flights fare tiers, baggage descriptions and seat-selection terms."""

import re

from selectolax.lexbor import LexborHTMLParser

from ..currency import format_price, matches_currency


BOOK_BUTTON = 'button[aria-label^="Continue to book with "]'


def _fare_card(button):
    node = button.parent
    while node is not None:
        if len(node.css(BOOK_BUTTON)) > 1:
            break
        if node.css_first("h3.DllrY") is not None:
            return node
        node = node.parent
    return None


def _baggage_text(item):
    # The accessible label avoids duplicating the visible version of the same fee.
    accessible = item.css_first(".HeMQ4")
    return (accessible or item).text(separator=" ", strip=True)


def _seller_price(button, currency):
    label = " ".join(button.attributes.get("aria-label", "").split())
    match = re.fullmatch(
        r"Continue to book with (.+) for ([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?) (.+)", label,
    )
    if match is None or not matches_currency(match[3], currency):
        return None
    value = match[2].replace(",", "")
    return match[1], float(value) if "." in value else int(value)


def parse_booking_page(html, currency="USD"):
    """Read seller offers and published policies from one rendered page."""
    parser = LexborHTMLParser(html)
    fares = []
    for button in parser.css(BOOK_BUTTON):
        quote = _seller_price(button, currency)
        if quote is None:
            continue
        seller, price = quote
        card = _fare_card(button)
        fare_type, baggage, features = None, [], []
        if card is not None:
            fare_type = card.css_first("h3.DllrY").text(strip=True)
            seller = seller.removesuffix(", " + fare_type)
            baggage = [_baggage_text(item) for item in card.css('ul[jsname="vNB5le"] li')]
            features = [item.text(strip=True) for item in card.css(".hEkLUb")]
        seat_selection = next((s for s in features if "seat selection" in s.lower()), None)
        fares.append({
            "book_with": seller.removesuffix(" airline"),
            "fare_type": fare_type, "price": format_price(price, currency), "price_amount": price,
            "baggage": baggage, "seat_selection": seat_selection,
            "features": features, "details_available": card is not None,
        })
    policies = [{"name": a.text(strip=True), "url": a.attributes["href"]}
                for a in parser.css('a[href]') if "bag policy" in a.text().lower()]
    fee_notes = [node.text(separator=" ", strip=True) for node in parser.css("div.ML8Iie")
                 if "fees" in node.text().lower()]
    return fares, policies, fee_notes
