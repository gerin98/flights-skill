"""Validate encoded options, continuation compatibility, and local journey filters."""

# pylint: disable=missing-function-docstring

from base64 import b64decode, urlsafe_b64encode
import json
import unittest
from urllib.parse import parse_qs, urlsplit

from fast_flights.pb.flights_pb2 import Info  # pylint: disable=no-name-in-module

from flights_skill.search import search_flights, search_return_flights
from flights_skill.search.filters import filter_flights, filter_quotes
from flights_skill.search.options import SEARCH_PROPERTIES, SearchRequest
from flights_skill.search.selection import decode_selection, encode_selection, selected_query
from tests.fixtures import itinerary, leg, mock_search_pages, response


OUTBOUND = {"origin": "JFK", "destination": "SFO", "date": "2027-04-19"}
SELECTION = [[{**OUTBOUND, "airline": "AA", "flight_number": "123"}]]


def request(**options):
    return SearchRequest(**OUTBOUND, **options)


def flight(*airlines, price=250, departure="10:00", duration=350):
    return {
        "price_amount": price, "duration_minutes": duration,
        "departure": "2027-04-19T" + departure, "arrival": "2027-04-19T13:00",
        "segments": [{"airline": airline, "duration_minutes": 120} for airline in airlines],
        "stops": len(airlines) - 1,
    }


class SearchFilterTests(unittest.TestCase):
    """Keep search inputs and protobuf options consistent in both directions."""

    def test_filters_survive_return_token_and_native_query(self):
        original = request(
            return_date="2027-04-27", airlines=["aa", "6e", "AA"], alliances=["SkyTeam"],
            exclude_airlines=["af"], exclude_alliances=["star_alliance"], max_stops=0,
            min_layover_minutes=45, max_layover_minutes=200, max_duration_minutes=360,
            departure_window="06:15-09:30", return_departure_window="15-21",
            max_price=510, sort_by="duration", currency="cad",
        )
        restored, selections = decode_selection(encode_selection(original, SELECTION))
        self.assertEqual(original, restored)
        self.assertEqual(restored.metadata()["airlines"], ["AA", "6E"])
        self.assertEqual(restored.metadata()["exclude_airlines"], ["AF"])
        self.assertEqual(restored.metadata()["currency"], "CAD")
        query = selected_query(restored, selections)
        self.assertEqual(query.params()["curr"], "CAD")
        self.assertEqual(query.pb().max_price, 510)
        outbound, inbound = query.flight_data
        for data in query.flight_data:
            self.assertTrue(data.HasField("max_stops"))
            self.assertEqual(data.max_stops, 0)
            self.assertEqual(list(data.airlines), ["AA", "6E", "SKYTEAM"])
            self.assertEqual(data.min_layover_minutes, 45)
            self.assertEqual(data.max_layover_minutes, 200)
            self.assertEqual(data.max_duration_minutes, 360)
        for journey, expected in ((outbound, (6, 9)), (inbound, (15, 20))):
            self.assertEqual(
                (journey.earliest_departure_hour, journey.latest_departure_hour), expected,
            )

    @mock_search_pages
    def test_over_budget_quotes_are_empty_without_retrying_missing_groups(self, fetch):
        def page(query, _client):
            if query.pb().HasField("max_price"):
                return response()
            return response(best=[itinerary(price=144)])

        fetch.side_effect = page
        result = search_flights("JFK", "SFO", "2026-12-01", max_price=125)
        fetch.assert_called_once()
        self.assertFalse(result["partial"])
        self.assertEqual(result["flights"], [])
        self.assertEqual(result["search"]["max_price"], 125)
        encoded = parse_qs(urlsplit(result["search_url"]).query)["tfs"][0]
        self.assertEqual(Info.FromString(b64decode(encoded)).max_price, 125)

    @mock_search_pages
    def test_limits_come_after_filtering_and_sorting_on_both_directions(self, fetch):
        outbound = itinerary(price=505)
        morning = leg(origin="SFO", destination="JFK", departure_date=[2026, 12, 2],
                      departure_time=[8])
        evening = leg(origin="SFO", destination="JFK", departure_date=[2026, 12, 2])
        fetch.side_effect = [
            response(best=[itinerary(price=701), itinerary(price=650), outbound]),
            response(selected=outbound[0], best=[
                itinerary([evening], price=299), itinerary([morning], price=589),
                itinerary([morning], price=515),
            ]),
        ]
        results = search_flights(
            "JFK", "SFO", "2026-12-01", return_date="2026-12-02", departure_window="20-23",
            return_departure_window="06-10", sort_by="price", max_price=700,
            currency="CAD", limit=1,
        )
        selected, = results["flights"]
        self.assertEqual(selected["price_amount"], 505)
        returns = search_return_flights(selected["return_search_token"], limit=1)
        returning, = returns["flights"]
        self.assertEqual(returning["price_amount"], 515)
        self.assertEqual(returns["currency"], "CAD")
        self.assertEqual(returns["search"], results["search"])
        self.assertIn("curr=CAD", returning["booking_url"])
        for call in fetch.call_args_list:
            self.assertFalse(call.args[0].pb().HasField("max_price"))
        for url in (selected["return_search_url"], returns["search_url"], returning["booking_url"]):
            encoded = parse_qs(urlsplit(url).query)["tfs"][0]
            self.assertEqual(Info.FromString(b64decode(encoded)).max_price, 700)

    @mock_search_pages
    def test_rank_aa_pairs_with_bags_and_basic_economy_excluded_without_fare_lookup(self, fetch):
        first = itinerary(price=310)
        other_leg = leg()
        other_leg[22] = ["AA", "245", None, "American"]
        second = itinerary([other_leg], price=330)
        inbound = leg(origin="SFO", destination="JFK", departure_date=[2026, 12, 2],
                      arrival_date=[2026, 12, 3])
        non_aa = list(inbound)
        non_aa[22] = ["B6", "111", None, "JetBlue"]
        fetch.side_effect = [
            response(best=[second, first]),
            response(selected=first[0], best=[itinerary([non_aa], 199), itinerary([inbound], 480)]),
            response(selected=second[0], best=[itinerary([inbound], 360)]),
        ]
        result = search_flights(
            "JFK", "SFO", "2026-12-01", return_date="2026-12-02", top_n=2, sort_by="price",
            airlines=["AA"], carry_on_bags=1, checked_bags=1, exclude_basic_economy=True,
        )
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual([p["price_amount"] for p in result["pairs"]], [360, 480])
        best = result["pairs"][0]
        self.assertEqual(best["outbound"]["segments"][0]["flight_number"], "245")
        self.assertRegex(" ".join(result["notes"]).lower(), "seat[- ]selection")
        self.assertIs(result["search"]["exclude_basic_economy"], True)
        for token in (result["flights"][0]["return_search_token"], best["booking_token"]):
            self.assertEqual(decode_selection(token)[0].metadata(), result["search"])
        encoded = parse_qs(urlsplit(best["booking_url"]).query)["tfs"][0]
        queries = [call.args[0].pb() for call in fetch.call_args_list]
        for info in [*queries, Info.FromString(b64decode(encoded, validate=True))]:
            self.assertTrue(info.exclude_basic_economy)
            self.assertEqual((info.baggage.carry_on_bags, info.baggage.checked_bags), (1, 1))
            self.assertEqual([list(journey.airlines) for journey in info.data], [["AA"], ["AA"]])

    def test_stop_and_hour_fields_distinguish_zero_from_omitted(self):
        for window, expected in (
            ("00:00-00:01", (0, 0)), ("08-10", (8, 9)), ("23:45-24:00", (23, 23)),
        ):
            query = request(max_stops=1, departure_window=window).query()
            data = query.flight_data[0]
            self.assertEqual(data.max_stops, 1)
            self.assertTrue(data.HasField("earliest_departure_hour"))
            self.assertTrue(data.HasField("latest_departure_hour"))
            self.assertEqual((data.earliest_departure_hour, data.latest_departure_hour), expected)

    def test_old_tokens_keep_unfiltered_defaults(self):
        legacy = {"version": 1, "search": OUTBOUND, "selections": SELECTION}
        token = urlsafe_b64encode(json.dumps(legacy).encode()).decode()
        restored, _ = decode_selection(token)
        self.assertEqual(restored, request())
        self.assertEqual(restored.currency, "USD")
        self.assertNotIn("sort_by", restored.metadata())
        self.assertFalse(restored.query().pb().HasField("max_price"))
        self.assertFalse(restored.query().flight_data[0].HasField("max_stops"))
        self.assertIs(restored.exclude_basic_economy, False)
        self.assertEqual(restored, request(exclude_basic_economy=False))
        self.assertNotIn("exclude_basic_economy", restored.metadata())
        self.assertFalse(restored.query().pb().HasField("exclude_basic_economy"))
        bags_only = request(carry_on_bags=1, checked_bags=1).query().pb()
        self.assertFalse(bags_only.HasField("exclude_basic_economy"))

    def test_excluding_basic_economy_requires_a_boolean_and_economy_cabin(self):
        for value in (0, 1, "false", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                request(exclude_basic_economy=value)
        for cabin in ("premium-economy", "business", "first"):
            with self.subTest(cabin=cabin), self.assertRaises(ValueError):
                request(cabin=cabin, exclude_basic_economy=True)

    def test_invalid_filters_are_rejected_before_search(self):
        for options in (
            {"max_stops": False}, {"max_stops": -1}, {"max_price": 0},
            {"max_price": 2**31}, {"max_duration_minutes": 1.5},
            {"min_layover_minutes": -1}, {"min_layover_minutes": 90, "max_layover_minutes": 40},
            {"departure_window": "22:00-04:60"}, {"departure_window": "24-06"},
            {"departure_window": "07-07"}, {"return_departure_window": "17-20"},
            {"airlines": "AA"}, {"airlines": ["AAL"]}, {"exclude_airlines": [""]},
            {"exclude_airlines": [True]}, {"alliances": []}, {"alliances": ["bad"]},
            {"airlines": ["AA"] * 51}, {"exclude_alliances": ["skyteam"] * 4},
            {"airlines": ["AA"], "exclude_alliances": ["oneworld"]},
            {"currency": "XYZ"}, {"currency": 42}, {"sort_by": "fast"}, {"sort_by": []},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                request(**options)

    def test_exposed_filter_types(self):
        self.assertEqual(SEARCH_PROPERTIES["airlines"]["type"], "array")
        self.assertEqual(SEARCH_PROPERTIES["exclude_airlines"]["maxItems"], 50)
        self.assertEqual(SEARCH_PROPERTIES["alliances"]["maxItems"], 3)
        self.assertIn("star_alliance", SEARCH_PROPERTIES["alliances"]["items"]["enum"])
        self.assertIn("EUR", SEARCH_PROPERTIES["currency"]["enum"])
        self.assertEqual(SEARCH_PROPERTIES["max_stops"]["minimum"], 0)


class LocalFilterTests(unittest.TestCase):
    """Check per-segment eligibility and ranking even if Google ignores a filter."""

    def test_inclusion_union_and_exclusions_apply_to_each_marketing_segment(self):
        mix = flight("AA", "B6")
        rejected = [flight("AA", "BA"), flight("AA", "DL"), flight("AA", None)]
        filters = request(airlines=["B6"], alliances=["oneworld"], exclude_airlines=["BA"])
        self.assertEqual(filter_flights([mix, *rejected], filters), [mix])
        self.assertEqual(filter_flights([mix, *rejected], request(
            exclude_alliances=["skyteam", "oneworld"],
        )), [])
        self.assertEqual(filter_flights([mix, *rejected], request(exclude_airlines=["AA"])), [])

    def test_uncertain_carriers_are_distinct_from_known_exclusions(self):
        filters = request(airlines=["AA"], max_price=300)
        self.assertEqual(filter_quotes([flight(None, "AA")], filters), ([], 0, True))
        rejected = [flight(None, "DL"), flight("DL", None), flight(None, price=301)]
        self.assertEqual(filter_quotes(rejected, filters), ([], 0, False))

    def test_updated_alliance_members(self):
        carriers = [flight(code) for code in ("AA", "HA", "SK", "AZ", "OZ", "SU", "UA", "DL")]
        for alliance, expected in (
            ("oneworld", ["AA", "HA"]), ("skyteam", ["SK", "DL"]),
            ("star_alliance", ["AZ", "UA"]),
        ):
            matches = filter_flights(carriers, request(alliances=[alliance]))
            self.assertEqual([f["segments"][0]["airline"] for f in matches], expected)

    def test_price_total_duration_and_nonstop_limits_are_inclusive(self):
        valid = flight("AA")
        flights = [
            flight("AA", price=None), flight("AA", price=251), flight("AA", duration=351),
            flight("AA", "AA"), valid,
        ]
        filters = request(adults=2, max_stops=0, max_price=250, max_duration_minutes=350)
        self.assertEqual(filter_flights(flights, filters), [valid])
        self.assertEqual(filter_quotes(flights, filters), ([valid], 1, False))

    def test_departure_windows_are_independent_and_half_open(self):
        times = ["00:00", "04:59", "05:00", "06:15", "09:44", "09:45", "23:59"]
        flights = [flight("AA", departure=t) for t in times]
        filters = request(
            departure_window="06:15-09:45", return_departure_window="22-05",
            return_date="2027-04-20",
        )
        inbound = filters.query().flight_data[1]
        self.assertFalse(inbound.HasField("earliest_departure_hour"))
        self.assertFalse(inbound.HasField("latest_departure_hour"))
        self.assertEqual(filter_flights(flights, filters), flights[3:5])
        expected = flights[:2] + flights[-1:]
        self.assertEqual(filter_flights(flights, filters, returning=True), expected)
        self.assertEqual(filter_flights(flights, request(departure_window="23-24")), flights[-1:])
        self.assertEqual(filter_flights(flights, request(departure_window="00-24")), flights)
        outbound_only = request(departure_window="22-05")
        self.assertEqual(filter_flights(flights, outbound_only, returning=True), flights)

    def test_elapsed_single_layover_and_nonstop(self):
        # Total elapsed time minus both segments also works through a clock change.
        nonstop, short, valid = flight("AA"), flight("AA", "AA", duration=299), flight("AA", "AA")
        filters = request(min_layover_minutes=60, max_layover_minutes=110)
        self.assertEqual(filter_flights([nonstop, short, valid], filters), [nonstop, valid])

    def test_multi_stop_layovers_are_checked_individually_across_midnight(self):
        data = flight("AA", "AA", "AA", duration=570)
        first, second, third = data["segments"]
        first.update(destination="BOS", arrival="2027-04-19T23:15")
        second.update(origin="BOS", departure="2027-04-20T00:15",
                      destination="ORD", arrival="2027-04-20T01:15")
        third.update(origin="ORD", departure="2027-04-20T03:45")
        self.assertEqual(filter_flights([data], request(max_layover_minutes=150)), [data])
        self.assertEqual(filter_flights([data], request(min_layover_minutes=61)), [])
        self.assertEqual(filter_flights([data], request(max_layover_minutes=149)), [])
        third["origin"] = "MDW"
        self.assertEqual(filter_quotes([data], request(max_layover_minutes=150)), ([], 0, True))

    def test_orders_are_stable_and_unknown_prices_sort_last(self):
        one = flight("UA", price=None, departure="12:00", duration=300)
        two = flight("DL", price=1200, departure="09:00", duration=200)
        three = flight("AA", price=800, departure="08:00", duration=400)
        three["arrival"] = "2027-04-19T12:59"
        flights = [one, two, three]
        self.assertEqual(filter_flights(flights, request()), [one, two, three])
        for sort_by, expected in (
            ("price", [three, two, one]), ("duration", [two, one, three]),
            ("departure", [three, two, one]), ("arrival", [three, one, two]),
        ):
            self.assertEqual(filter_flights(flights, request(sort_by=sort_by)), expected)
        self.assertEqual(flights, [one, two, three])
