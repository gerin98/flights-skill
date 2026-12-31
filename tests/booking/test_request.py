"""Compare offline request generation with Google Flights selected-itinerary forms."""

# pylint: disable=missing-function-docstring

from base64 import b64decode
from dataclasses import replace
import json
import unittest
from urllib.parse import parse_qs, quote, urlsplit

# protoc creates the message class at import time.
from fast_flights.pb.flights_pb2 import Info  # pylint: disable=no-name-in-module

from flights_skill.booking import BookingRequest, prepare_booking_request
from flights_skill.search.options import SearchRequest
from flights_skill.search.selection import encode_selection, selected_query


# Only public itinerary data. No request headers, cookies, or browser session IDs.
AA_TFS = (
    "GjoSCjIwMjctMDQtMTlqBRIDSkZLcgUSA0NERyIeCgNKRksSCjIwMjctMDQtMTkaA0NERyoCQUEyAjQy"
    "GjoSCjIwMjctMDQtMjdqBRIDQ0RHcgUSA0pGSyIeCgNDREcSCjIwMjctMDQtMjcaA0pGSyoCQUEyAjQz"
    "QgIBAUgBagQQARgBmAEB"
)
AA_MESSAGE = (
    '[[],[null,null,1,null,[],1,[2,0,0,0],null,null,null,[1,1],null,null,'
    '[[[[["JFK",0]]],[[["CDG",0]]],null,0,null,null,"2027-04-19",null,'
    '[["JFK","2027-04-19","CDG",null,"AA","42"]],null,null,null,null,null,3],'
    '[[[["CDG",0]]],[[["JFK",0]]],null,0,null,null,"2027-04-27",null,'
    '[["CDG","2027-04-27","JFK",null,"AA","43"]],null,null,null,null,null,3]],'
    'null,null,null,1],null,0]'
)


def segment(origin, destination, date, number, airline="AA"):
    return {
        "origin": origin, "destination": destination, "date": date,
        "airline": airline, "flight_number": number,
    }


def filters_for(trip, selections):
    body = prepare_booking_request(encode_selection(trip, selections)).body
    form = parse_qs(body.decode("ascii").removesuffix("&"), strict_parsing=True)
    return json.loads(json.loads(form["f.req"][0])[1])[1]


class BookingRequestTests(unittest.TestCase):
    """Verify the protobuf link, RPC envelope and distinct query options."""

    def setUp(self):
        self.trip = SearchRequest(
            origin="JFK", destination="CDG", date="2027-04-19", return_date="2027-04-27",
            adults=2, carry_on_bags=1, checked_bags=1,
        )
        self.flights = [
            [segment("JFK", "CDG", self.trip.date, "42")],
            [segment("CDG", "JFK", self.trip.return_date, "43")],
        ]

    def test_round_trip_matches_browser_bytes(self):
        prepared = prepare_booking_request(encode_selection(self.trip, self.flights))
        self.assertIsInstance(prepared, BookingRequest)
        params = parse_qs(urlsplit(prepared.itinerary_url).query)
        self.assertEqual(params["tfs"], [AA_TFS])
        self.assertEqual(params["curr"], ["USD"])
        self.assertEqual(params["hl"], ["en"])
        self.assertTrue(prepared.rpc_path.endswith("/GetBookingResults"))
        info = Info.FromString(b64decode(params["tfs"][0], validate=True))
        self.assertEqual([leg.date for leg in info.data], ["2027-04-19", "2027-04-27"])
        self.assertEqual(list(info.passengers), [1, 1])
        self.assertEqual(info.SerializeToString(), b64decode(AA_TFS))
        envelope = '[null,' + json.dumps(AA_MESSAGE) + ']'
        expected = "f.req=" + quote(envelope, safe="") + "&"
        self.assertEqual(prepared.body, expected.encode("ascii"))
        self.assertEqual(len(prepared.body), 787)

    def test_one_way_without_bag_filter(self):
        trip = replace(self.trip, return_date=None, adults=1, carry_on_bags=0, checked_bags=0)
        filters = filters_for(trip, self.flights[:1])
        self.assertEqual(filters[2], 2)
        self.assertEqual(filters[6], [1, 0, 0, 0])
        self.assertIsNone(filters[10])
        self.assertEqual(len(filters[13]), 1)

    def test_business_class_checked_bags_only(self):
        trip = replace(
            self.trip, return_date=None, adults=3, children=2, infants_in_seat=1,
            infants_on_lap=1, cabin="business", carry_on_bags=0, checked_bags=2,
        )
        filters = filters_for(trip, self.flights[:1])
        self.assertEqual(filters[5:7], [3, [3, 2, 1, 1]])
        self.assertEqual(filters[10], [0, 2])

    def test_connections_use_each_segments_local_date(self):
        trip = replace(
            self.trip, cabin="premium-economy", children=1, infants_in_seat=1, checked_bags=0,
        )
        flights = [
            [segment("JFK", "KEF", trip.date, "614", "FI"),
             segment("KEF", "CDG", "2027-04-20", "542", "FI")],
            [segment("CDG", "KEF", trip.return_date, "543", "FI"),
             segment("KEF", "JFK", trip.return_date, "615", "FI")],
        ]
        filters = filters_for(trip, flights)
        self.assertEqual(filters[5:7], [2, [2, 1, 1, 0]])
        self.assertEqual(filters[10], [1, 0])
        outbound, inbound = filters[13]
        self.assertEqual([outbound[14], inbound[14]], [3, 3])
        self.assertEqual(outbound[8], [
            ["JFK", "2027-04-19", "KEF", None, "FI", "614"],
            ["KEF", "2027-04-20", "CDG", None, "FI", "542"],
        ])
        self.assertEqual([leg[5] for leg in inbound[8]], ["543", "615"])

    def test_metro_filters_preserve_concrete_airports_and_lap_infant(self):
        trip = replace(
            self.trip, origin="NYC", destination="PAR", cabin="first", infants_on_lap=1,
            checked_bags=2,
        )
        filters = filters_for(trip, self.flights)
        self.assertEqual(filters[5:7], [4, [2, 0, 0, 1]])
        self.assertEqual(filters[10], [1, 2])
        outbound, inbound = filters[13]
        self.assertEqual(outbound[0], [[["/m/02_286", 4]]])
        self.assertEqual(outbound[1], [[["/m/05qtj", 4]]])
        self.assertEqual(inbound[:2], outbound[1::-1])
        self.assertEqual(inbound[8][0], ["CDG", "2027-04-27", "JFK", None, "AA", "43"])

    def test_link_with_base64_plus_survives_url_decoding(self):
        day = self.trip.return_date
        flights = [
            [segment("JFK", "CDG", self.trip.date, "123")],
            [segment("CDG", "LHR", day, "43"), segment("LHR", "ORD", day, "1234"),
             segment("ORD", "JFK", day, "5678")],
        ]
        request = prepare_booking_request(encode_selection(self.trip, flights))
        self.assertIn("%2B", request.itinerary_url)
        tfs = parse_qs(urlsplit(request.itinerary_url).query)["tfs"][0]
        expected = selected_query(self.trip, flights).to_bytes()
        self.assertEqual(b64decode(tfs, validate=True), expected)

    def test_rejects_partial_and_invalid_tokens(self):
        with self.assertRaisesRegex(ValueError, "Select a return flight"):
            prepare_booking_request(encode_selection(self.trip, self.flights[:1]))
        with self.assertRaisesRegex(ValueError, "Invalid flight selection token"):
            prepare_booking_request("https://example.invalid/")
