import re
import os
from flask import Flask, render_template, request, jsonify
from amadeus import Client, ResponseError

app = Flask(__name__)
app.config["JSON_SORT_KEYS"] = False


@app.after_request
def set_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; "
        "connect-src 'self'; "
        "frame-ancestors 'none'"
    )
    return response

AMADEUS_CLIENT_ID = os.environ.get("AMADEUS_CLIENT_ID", "")
AMADEUS_CLIENT_SECRET = os.environ.get("AMADEUS_CLIENT_SECRET", "")

AIRLINE_NAMES = {
    "AA": "American Airlines", "UA": "United Airlines", "DL": "Delta",
    "BA": "British Airways", "QF": "Qantas", "EK": "Emirates",
    "SQ": "Singapore Airlines", "CX": "Cathay Pacific", "LH": "Lufthansa",
    "AF": "Air France", "KL": "KLM", "TK": "Turkish Airlines",
    "QR": "Qatar Airways", "EY": "Etihad", "VS": "Virgin Atlantic",
    "JL": "Japan Airlines", "NH": "ANA", "MH": "Malaysia Airlines",
    "TG": "Thai Airways", "AI": "Air India", "FR": "Ryanair",
    "U2": "easyJet", "W6": "Wizz Air", "VY": "Vueling",
}

_IATA_RE = re.compile(r'^[A-Z]{3}$')
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_CURRENCY_RE = re.compile(r'^[A-Z]{3}$')

SUPPORTED_CURRENCIES = {
    "AUD", "USD", "EUR", "GBP", "CAD", "NZD", "JPY", "SGD",
    "HKD", "THB", "INR", "AED", "CHF", "CNY", "MYR",
}


def validate_iata(code):
    if not code or not _IATA_RE.match(code):
        raise ValueError(f"Invalid IATA code: {code!r} — must be 3 uppercase letters (e.g. BNE, SYD)")


def validate_date(date_str):
    if not date_str or not _DATE_RE.match(date_str):
        raise ValueError(f"Invalid date: {date_str!r} — must be YYYY-MM-DD")


def validate_currency(code):
    if not code or not _CURRENCY_RE.match(code) or code not in SUPPORTED_CURRENCIES:
        raise ValueError(f"Unsupported currency: {code!r}")
    return code


def validate_int(value, name, lo=1, hi=9999):
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be an integer")
    if not (lo <= n <= hi):
        raise ValueError(f"{name} must be between {lo} and {hi}")
    return n


def get_amadeus():
    if not AMADEUS_CLIENT_ID or not AMADEUS_CLIENT_SECRET:
        return None
    return Client(client_id=AMADEUS_CLIENT_ID, client_secret=AMADEUS_CLIENT_SECRET)


def _ymd(date_str):
    return date_str.replace("-", "")


def build_booking_links(origin, destination, departure_date, return_date=None, adults=1, currency="AUD"):
    o, d, dep, ret, n, cur = origin, destination, departure_date, return_date, adults, currency
    links = {}

    # Google Flights
    q = f"Flights+from+{o}+to+{d}+on+{dep}"
    if ret:
        q += f"+returning+{ret}"
    links["Google Flights"] = f"https://www.google.com/travel/flights?q={q}&curr={cur}&hl=en"

    # Skyscanner
    if ret:
        links["Skyscanner"] = (
            f"https://www.skyscanner.com/transport/flights/{o.lower()}/{d.lower()}"
            f"/{_ymd(dep)}/{_ymd(ret)}/?adults={n}&currency={cur}"
        )
    else:
        links["Skyscanner"] = (
            f"https://www.skyscanner.com/transport/flights/{o.lower()}/{d.lower()}"
            f"/{_ymd(dep)}/?adults={n}&currency={cur}"
        )

    # Kayak
    if ret:
        links["Kayak"] = f"https://www.kayak.com/flights/{o}-{d}/{dep}/{ret}/{n}adults?sort=price_a"
    else:
        links["Kayak"] = f"https://www.kayak.com/flights/{o}-{d}/{dep}/{n}adults?sort=price_a"

    # Momondo
    if ret:
        links["Momondo"] = f"https://www.momondo.com/flight-search/{o}-{d}/{dep}/{ret}?adults={n}&sort=price_a"
    else:
        links["Momondo"] = f"https://www.momondo.com/flight-search/{o}-{d}/{dep}?adults={n}&sort=price_a"

    # Expedia
    if ret:
        links["Expedia"] = (
            f"https://www.expedia.com/Flights-Search?trip=roundtrip"
            f"&leg1=from:{o},to:{d},departure:{dep}"
            f"&leg2=from:{d},to:{o},departure:{ret}"
            f"&passengers=adults:{n},children:0&mode=search"
        )
    else:
        links["Expedia"] = (
            f"https://www.expedia.com/Flights-Search?trip=oneway"
            f"&leg1=from:{o},to:{d},departure:{dep}"
            f"&passengers=adults:{n},children:0&mode=search"
        )

    # Cheapflights
    if ret:
        links["Cheapflights"] = f"https://www.cheapflights.com/flight-search/{o}-{d}/{dep}/{ret}?adults={n}"
    else:
        links["Cheapflights"] = f"https://www.cheapflights.com/flight-search/{o}-{d}/{dep}?adults={n}"

    return links


def build_anywhere_links(origin, currency="AUD"):
    o = origin.lower()
    return {
        "Google Explore": f"https://www.google.com/travel/explore?q=Explore+flights+from+{origin}&curr={currency}&hl=en",
        "Skyscanner Anywhere": f"https://www.skyscanner.com/transport/flights/{o}/anywhere/?adults=1&currency={currency}",
        "Kayak Explore": f"https://www.kayak.com/explore/{origin}",
        "Momondo Explore": f"https://www.momondo.com/flight-search/{origin}-anywhere",
    }


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/cheapest-destinations", methods=["POST"])
def cheapest_destinations():
    data = request.get_json(silent=True) or {}

    try:
        origin = str(data.get("origin", "")).strip().upper()
        validate_iata(origin)
        departure_date = str(data.get("departure_date", "")).strip()
        validate_date(departure_date)
        currency = validate_currency(str(data.get("currency", "AUD")).strip().upper())
        max_price = validate_int(data["max_price"], "max_price", lo=1, hi=100000) if data.get("max_price") else None
        duration = validate_int(data["duration"], "duration", lo=1, hi=365) if data.get("duration") else None
    except ValueError as e:
        return jsonify({"error": "validation", "message": str(e)}), 400

    amadeus = get_amadeus()
    if not amadeus:
        return jsonify({
            "error": "no_api_key",
            "anywhere_links": build_anywhere_links(origin, currency),
            "origin": origin,
        })

    try:
        params = {"origin": origin, "departureDate": departure_date, "currency": currency, "max": 20}
        if max_price:
            params["maxPrice"] = max_price
        if duration:
            params["duration"] = duration

        response = amadeus.shopping.flight_destinations.get(**params)
        results = []
        for offer in response.data:
            dest = offer.get("destination", "")
            try:
                validate_iata(dest)
            except ValueError:
                continue
            price = offer.get("price", {}).get("total", "N/A")
            dep = offer.get("departureDate", departure_date)
            ret = offer.get("returnDate") or None
            results.append({
                "destination": dest,
                "price": price,
                "currency": currency,
                "departure_date": dep,
                "return_date": ret or "",
                "booking_links": build_booking_links(origin, dest, dep, ret, currency=currency),
            })
        results.sort(key=lambda x: float(x["price"]) if x["price"] != "N/A" else 9999)
        return jsonify({"results": results, "origin": origin})

    except ResponseError:
        return jsonify({"error": "api_error", "message": "Amadeus API error — check your keys and try again"}), 502


@app.route("/api/search-flights", methods=["POST"])
def search_flights():
    data = request.get_json(silent=True) or {}

    try:
        origin = str(data.get("origin", "")).strip().upper()
        validate_iata(origin)
        destination = str(data.get("destination", "")).strip().upper()
        validate_iata(destination)
        departure_date = str(data.get("departure_date", "")).strip()
        validate_date(departure_date)
        return_date = str(data.get("return_date", "")).strip() or None
        if return_date:
            validate_date(return_date)
        adults = validate_int(data.get("adults", 1), "adults", lo=1, hi=9)
        currency = validate_currency(str(data.get("currency", "AUD")).strip().upper())
    except ValueError as e:
        return jsonify({"error": "validation", "message": str(e)}), 400

    links = build_booking_links(origin, destination, departure_date, return_date, adults, currency)
    amadeus = get_amadeus()

    if not amadeus:
        return jsonify({
            "results": [],
            "booking_links": links,
            "no_api": True,
            "message": "No Amadeus API key — click the links below to search live prices.",
        })

    try:
        params = {
            "originLocationCode": origin,
            "destinationLocationCode": destination,
            "departureDate": departure_date,
            "adults": adults,
            "currencyCode": currency,
            "max": 10,
        }
        if return_date:
            params["returnDate"] = return_date

        response = amadeus.shopping.flight_offers_search.get(**params)
        results = []
        for offer in response.data:
            price = offer["price"]["grandTotal"]
            currency = offer["price"]["currency"]
            itineraries = []
            for itin in offer["itineraries"]:
                segments = []
                for seg in itin["segments"]:
                    segments.append({
                        "from": seg["departure"]["iataCode"],
                        "to": seg["arrival"]["iataCode"],
                        "dep_time": seg["departure"]["at"],
                        "arr_time": seg["arrival"]["at"],
                        "carrier": AIRLINE_NAMES.get(seg["carrierCode"], seg["carrierCode"]),
                        "flight": seg["carrierCode"] + seg["number"],
                        "duration": seg.get("duration", ""),
                        "stops": len(itin["segments"]) - 1,
                    })
                itineraries.append({"duration": itin["duration"], "segments": segments})
            results.append({"price": price, "currency": currency, "itineraries": itineraries})
        results.sort(key=lambda x: float(x["price"]))
        return jsonify({"results": results, "booking_links": links})

    except ResponseError:
        return jsonify({
            "results": [],
            "booking_links": links,
            "no_api": True,
            "message": "Amadeus API error — use the booking links below.",
        })


if __name__ == "__main__":
    print("\n  Flight Comparer → http://localhost:5050\n")
    app.run(debug=False, port=5050)
