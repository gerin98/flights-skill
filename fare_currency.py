"""Keep search prices and English Google fare labels in the requested currency."""

from base64 import b64decode
import math
from typing import get_args

from fast_flights.pb.flights_pb2 import ItinerarySummary  # pylint: disable=no-name-in-module
from fast_flights.types import Currency
from google.protobuf.message import DecodeError

from google_flights import ResponseError


CURRENCIES = tuple(sorted(get_args(Currency)))

# English CLDR currency names for the fast-flights currency list (Intl.NumberFormat).
# Do not silently relabel a fare if Google falls back to another currency.
_LABELS = {
    "AED": ("uae dirham", "uae dirhams",),
    "ALL": ("albanian lek", "albanian lekë",),
    "AMD": ("armenian dram", "armenian drams",),
    "ARS": ("argentine peso", "argentine pesos",),
    "AUD": ("australian dollar", "australian dollars",),
    "AWG": ("aruban florin",),
    "AZN": ("azerbaijani manat", "azerbaijani manats",),
    "BAM": ("bosnia-herzegovina convertible mark", "bosnia-herzegovina convertible marks",),
    "BGN": ("bulgarian lev", "bulgarian leva",),
    "BHD": ("bahraini dinar", "bahraini dinars",),
    "BMD": ("bermudan dollar", "bermudan dollars",),
    "BRL": ("brazilian real", "brazilian reals",),
    "BSD": ("bahamian dollar", "bahamian dollars",),
    "BYN": ("belarusian ruble", "belarusian rubles",),
    "CAD": ("canadian dollar", "canadian dollars",),
    "CHF": ("swiss franc", "swiss francs",),
    "CLP": ("chilean peso", "chilean pesos",),
    "CNY": ("chinese yuan",),
    "COP": ("colombian peso", "colombian pesos",),
    "CRC": ("costa rican colón", "costa rican colóns",),
    "CUP": ("cuban peso", "cuban pesos",),
    "CZK": ("czech koruna", "czech korunas",),
    "DKK": ("danish krone", "danish kroner",),
    "DOP": ("dominican peso", "dominican pesos",),
    "DZD": ("algerian dinar", "algerian dinars",),
    "EGP": ("egyptian pound", "egyptian pounds",),
    "EUR": ("euro", "euros",),
    "GBP": ("british pound", "british pounds",),
    "GEL": ("georgian lari", "georgian laris",),
    "HKD": ("hong kong dollar", "hong kong dollars",),
    "HUF": ("hungarian forint", "hungarian forints",),
    "IDR": ("indonesian rupiah", "indonesian rupiahs",),
    "ILS": ("israeli new shekel", "israeli new shekels",),
    "INR": ("indian rupee", "indian rupees",),
    "IRR": ("iranian rial", "iranian rials",),
    "ISK": ("icelandic króna", "icelandic krónur",),
    "JMD": ("jamaican dollar", "jamaican dollars",),
    "JOD": ("jordanian dinar", "jordanian dinars",),
    "JPY": ("japanese yen",),
    "KRW": ("south korean won",),
    "KWD": ("kuwaiti dinar", "kuwaiti dinars",),
    "KZT": ("kazakhstani tenge", "kazakhstani tenges",),
    "LBP": ("lebanese pound", "lebanese pounds",),
    "MAD": ("moroccan dirham", "moroccan dirhams",),
    "MDL": ("moldovan leu", "moldovan lei",),
    "MKD": ("macedonian denar", "macedonian denari",),
    "MXN": ("mexican peso", "mexican pesos",),
    "MYR": ("malaysian ringgit", "malaysian ringgits",),
    "NOK": ("norwegian krone", "norwegian kroner",),
    "NZD": ("new zealand dollar", "new zealand dollars",),
    "OMR": ("omani rial", "omani rials",),
    "PAB": ("panamanian balboa", "panamanian balboas",),
    "PEN": ("peruvian sol", "peruvian soles",),
    "PHP": ("philippine peso", "philippine pesos",),
    "PKR": ("pakistani rupee", "pakistani rupees",),
    "PLN": ("polish zloty", "polish zlotys",),
    "QAR": ("qatari riyal", "qatari riyals",),
    "RON": ("romanian leu", "romanian lei",),
    "RSD": ("serbian dinar", "serbian dinars",),
    "RUB": ("russian ruble", "russian rubles",),
    "SAR": ("saudi riyal", "saudi riyals",),
    "SEK": ("swedish krona", "swedish kronor",),
    "SGD": ("singapore dollar", "singapore dollars",),
    "THB": ("thai baht",),
    "TRY": ("turkish lira",),
    "TWD": ("new taiwan dollar", "new taiwan dollars",),
    "UAH": ("ukrainian hryvnia", "ukrainian hryvnias",),
    "USD": ("us dollar", "us dollars",),
    "VND": ("vietnamese dong",),
    "XPF": ("cfp franc", "cfp francs",),
    "ZAR": ("south african rand",),
}


def check_quote_currency(token, currency):
    """Reject a conflict when Google embeds a currency in the itinerary summary."""
    if isinstance(token, str):
        try:
            raw = token.replace("-", "+").replace("_", "/")
            wire = b64decode(raw + "=" * (-len(raw) % 4), validate=True)
            summary = ItinerarySummary.FromString(wire)
        except (ValueError, DecodeError):
            return
        if summary.price.currency and summary.price.currency != currency:
            raise ResponseError("Google returned a different currency than requested")


def matches_currency(label, currency):
    """Match an English fare's ISO code or singular/plural display name."""
    name = " ".join(label.lower().split())
    return name == currency.lower() or name in _LABELS[currency]


def format_price(amount, currency):
    """Show an explicit code outside USD. The amount comes directly from Google."""
    if amount is None:
        return None
    if (isinstance(amount, bool) or not isinstance(amount, (int, float))
            or amount < 0 or isinstance(amount, float) and not math.isfinite(amount)):
        raise ResponseError("Google Flights returned an invalid fare amount")
    prefix = "$" if currency == "USD" else currency + " "
    return f"{prefix}{amount:,}"
