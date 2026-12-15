"""Billing engine: period dates, fleet average, table row, invoice amounts and km flags."""
import datetime as dt
from decimal import Decimal

from django.test import SimpleTestCase

from billing import engine as E

TERMS = {"scheme": "standard", "softwarePct": 20, "vatRate": 19, "kmFrom": 2000, "kmTo": 8000, "kmStep": 1000,
         "maxKmPerDay": 900, "deviationPct": 40, "noSignalDays": 3, "withholdingPct": 4, "icaPerMille": "9.66",
         "vatWithholdingPct": 0}
LINES = [
    {"id": 1, "label": "295/80R22.5 · Original", "tires": 0, "kmPerMonth": 5000,
     "rates": {"2000": "40", "3000": "30", "4000": "25", "5000": "20", "6000": "18", "7000": "16", "8000": "15"}},
    {"id": 2, "label": "295/80R22.5 · Reencauche", "tires": 0, "kmPerMonth": 5000,
     "rates": {"2000": "20", "3000": "15", "4000": "12", "5000": "10", "6000": "9", "7000": "8", "8000": "7"}},
]
PERIOD = {"period": "2026-11", "days": 30}


def vehicle(plate, original=2, retread=8):
    return {"plate": plate, "type": "Tractocamión", "tires": {"1": original, "2": retread}}


def analyze(vehicles, readings, terms=None, history=(), previous=None, source="gps"):
    return E.analyze(period=PERIOD, source=source, terms=terms or TERMS, lines=LINES, vehicles=vehicles,
                     readings=readings, history=list(history), previous=previous)


class Periods(SimpleTestCase):
    def test_month_end_cutoff(self):
        p = E.period_dates("2026-11", "end", None, 10, 30)
        self.assertEqual((p["from"], p["to"], p["days"]), (dt.date(2026, 11, 1), dt.date(2026, 11, 30), 30))
        self.assertEqual((p["issue"], p["due"]), (dt.date(2026, 12, 10), dt.date(2027, 1, 9)))

    def test_day_25_cutoff_crosses_months(self):
        p = E.period_dates("2026-11", "25", None, 10, 45)
        self.assertEqual((p["from"], p["to"], p["days"]), (dt.date(2026, 10, 26), dt.date(2026, 11, 25), 31))

    def test_january_takes_december_of_the_previous_year(self):
        p = E.period_dates("2027-01", "end", None, 0, 0)
        self.assertEqual((p["from"], p["to"]), (dt.date(2027, 1, 1), dt.date(2027, 1, 31)))
        p = E.period_dates("2027-01", "20", None, 0, 0)
        self.assertEqual((p["from"], p["to"]), (dt.date(2026, 12, 21), dt.date(2027, 1, 20)))

    def test_first_month_starts_on_service_start(self):
        p = E.period_dates("2026-11", "end", dt.date(2026, 11, 12), 10, 30)
        self.assertEqual((p["from"], p["days"], p["first"]), (dt.date(2026, 11, 12), 19, True))

    def test_period_of_a_day(self):
        self.assertEqual(E.period_of(dt.date(2026, 11, 26), "25"), "2026-12")
        self.assertEqual(E.period_of(dt.date(2026, 11, 25), "25"), "2026-11")
        self.assertEqual(E.period_of(dt.date(2026, 12, 31), "end"), "2026-12")
        self.assertEqual(E.shift_period("2027-01", -1), "2026-12")


class TableRow(SimpleTestCase):
    def test_largest_step_not_above_the_average(self):
        steps = E.km_steps(2000, 8000, 1000)
        self.assertEqual(steps, [2000, 3000, 4000, 5000, 6000, 7000, 8000])
        self.assertEqual(E.table_row(steps, 4999.9), 4000)
        self.assertEqual(E.table_row(steps, 5000), 5000)
        self.assertEqual(E.table_row(steps, 900), 2000)     # below the table: first row
        self.assertEqual(E.table_row(steps, 12000), 8000)   # above the table: last row


class FleetAverage(SimpleTestCase):
    def test_single_row_from_the_fleet_average_including_vehicles_that_did_not_travel(self):
        vehicles = [vehicle("AAA111", 2, 8), vehicle("BBB222", 4, 16), vehicle("CCC333", 2, 8)]
        readings = [{"plate": "AAA111", "km": 6000}, {"plate": "BBB222", "km": 5000}, {"plate": "CCC333", "km": 0}]
        a = analyze(vehicles, readings)
        # tire-km: 6000×10 + 5000×20 + 0×10 = 160 000; tires: 40 -> 4 000 km per tire -> row 4000
        self.assertEqual(a["fleetTires"], 40)
        self.assertEqual(a["fleetTireKm"], 160000)
        self.assertEqual(a["fleetAvgKm"], 4000)
        self.assertEqual(a["tableRow"], 4000)
        original, retread = a["lines"]
        # Each line uses ITS rate at the fleet row, even though its own average is different.
        self.assertEqual((original["tireKm"], original["rate"], original["subtotal"]), (32000, Decimal(25), Decimal(800000)))
        self.assertEqual((retread["tireKm"], retread["rate"], retread["subtotal"]), (128000, Decimal(12), Decimal(1536000)))
        self.assertEqual(a["subtotal"], 2336000)

    def test_each_vehicle_bills_its_own_km_not_the_fleet_average(self):
        # The average only picks the row; a vehicle that ran 10 km bills 10 km × its tires at that row's rate.
        vs = [vehicle("AAA001"), vehicle("AAA002"), vehicle("AAA003"), vehicle("LOW010")]
        full = [{"plate": "AAA001", "km": 10000}, {"plate": "AAA002", "km": 10000}, {"plate": "AAA003", "km": 10000}]
        a = analyze(vs, full + [{"plate": "LOW010", "km": 10}])
        self.assertEqual(a["fleetAvgKm"], Decimal("7502.5"))  # (3 × 10 000 + 10) × 10 tires / 40 tires
        self.assertEqual(a["tableRow"], 7000)
        original, retread = a["lines"]
        self.assertEqual(original["tireKm"], 2 * (30000 + 10))
        self.assertEqual(retread["tireKm"], 8 * (30000 + 10))
        self.assertEqual(a["subtotal"], 2 * 30010 * 16 + 8 * 30010 * 8)
        # LOW010 adds 2 × 10 × 16 + 8 × 10 × 8 = $960, not 7 502.5 km per tire.
        without = analyze(vs[:3], full, terms={**TERMS, "kmTo": 7000})  # same row 7000 without LOW010
        self.assertEqual(without["tableRow"], 7000)
        self.assertEqual(a["subtotal"] - without["subtotal"], 960)

    def test_excluded_vehicle_counts_its_tires_with_zero_km(self):
        vehicles = [vehicle("AAA111"), vehicle("BBB222")]
        readings = [{"plate": "AAA111", "km": 8000},
                    {"plate": "BBB222", "km": 9000, "action": "excluded", "reason": "Vehículo en taller"}]
        a = analyze(vehicles, readings)
        self.assertEqual((a["fleetAvgKm"], a["tableRow"]), (4000, 4000))
        self.assertEqual(a["billedVehicles"], 1)

    def test_adjusted_km_replaces_the_measured(self):
        a = analyze([vehicle("AAA111")], [{"plate": "AAA111", "km": 30000, "action": "adjusted", "adjustedKm": 6000, "reason": "Error de digitación"}])
        self.assertEqual((a["totalKm"], a["tableRow"]), (6000, 6000))

    def test_missing_rate_for_the_applied_row(self):
        lines = [dict(LINES[0]), {**LINES[1], "rates": {"2000": "20"}}]
        a = E.analyze(period=PERIOD, source="gps", terms=TERMS, lines=lines, vehicles=[vehicle("AAA111")],
                      readings=[{"plate": "AAA111", "km": 5000}], history=[], previous=None)
        self.assertEqual(a["missingRates"], 1)


class TakeOrPay(SimpleTestCase):
    # 4 vehicles x (2 original + 8 retread) = 40 tires; two ran 6 000 km and two did not move: average 3 000.
    VEHICLES = [vehicle("AAA001"), vehicle("AAA002"), vehicle("AAA003"), vehicle("AAA004")]
    READINGS = [{"plate": "AAA001", "km": 6000}, {"plate": "AAA002", "km": 6000},
                {"plate": "AAA003", "km": 0}, {"plate": "AAA004", "km": 0}]

    def test_fleet_below_the_minimum_bills_the_minimum_at_its_row(self):
        a = analyze(self.VEHICLES, self.READINGS, terms={**TERMS, "takeOrPayKm": 4000})
        self.assertEqual(a["fleetAvgKm"], 3000)
        self.assertTrue(a["takeOrPay"])
        self.assertEqual(a["tableRow"], 4000)
        original, retread = a["lines"]
        self.assertEqual((original["tireKm"], original["measuredTireKm"]), (8 * 4000, 2 * 12000))
        self.assertEqual((retread["tireKm"], retread["measuredTireKm"]), (32 * 4000, 8 * 12000))
        self.assertEqual(a["subtotal"], 8 * 4000 * 25 + 32 * 4000 * 12)
        self.assertEqual(a["billedTireKm"], 40 * 4000)

    def test_fleet_at_or_above_the_minimum_bills_what_each_vehicle_ran(self):
        a = analyze(self.VEHICLES, self.READINGS, terms={**TERMS, "takeOrPayKm": 3000})
        self.assertFalse(a["takeOrPay"])
        self.assertEqual(a["tableRow"], 3000)
        self.assertEqual(a["subtotal"], 2 * 12000 * 30 + 8 * 12000 * 15)  # vehicles without km add nothing
        self.assertEqual(analyze(self.VEHICLES, self.READINGS)["subtotal"], a["subtotal"])  # no minimum

    def test_estimate_applies_the_minimum_to_the_contracted_fleet(self):
        lines = [{**LINES[0], "tires": 8, "kmPerMonth": 3000}, {**LINES[1], "tires": 32, "kmPerMonth": 3000}]
        e = E.estimate({**TERMS, "takeOrPayKm": 4000}, lines)
        self.assertTrue(e["takeOrPay"])
        self.assertEqual(e["tableRow"], 4000)
        self.assertEqual(e["subtotal"], 8 * 4000 * 25 + 32 * 4000 * 12)


class InvoiceAmounts(SimpleTestCase):
    def test_standard_scheme(self):
        x = E.invoice_amounts(Decimal(1000000), TERMS)
        self.assertEqual((x["cpk"], x["software"], x["vat"], x["total"]), (1000000, 0, 190000, 1190000))
        self.assertEqual((x["withholding"], x["ica"]), (40000, Decimal("9660")))
        self.assertEqual(x["net"], 1190000 - 40000 - Decimal("9660"))

    def test_preferential_scheme_bills_software_without_vat(self):
        x = E.invoice_amounts(Decimal(1000000), {**TERMS, "scheme": "preferential", "vatWithholdingPct": 15})
        self.assertEqual((x["software"], x["cpk"], x["vat"], x["total"]), (200000, 800000, 152000, 1152000))
        self.assertEqual(x["vatWithholding"], Decimal("22800"))

    def test_estimate_uses_the_fleet_average_of_the_contracted_fleet(self):
        lines = [{**LINES[0], "tires": 100, "kmPerMonth": 6000}, {**LINES[1], "tires": 300, "kmPerMonth": 4000}]
        e = E.estimate(TERMS, lines)
        # (100×6000 + 300×4000) / 400 = 4 500 -> row 4000 for both lines
        self.assertEqual((e["fleetAvgKm"], e["tableRow"]), (4500, 4000))
        self.assertEqual(e["subtotal"], 25 * 600000 + 12 * 1200000)


class Flags(SimpleTestCase):
    def codes(self, a, plate):
        return {f["code"] for r in a["rows"] if r["plate"] == plate for f in r["flags"]}

    def test_critical_and_warning_flags(self):
        vehicles = [vehicle(p) for p in ("NODATA", "BACK01", "ZERO01", "FAST01", "PEAK01", "SIGN01", "HIGH01")]
        readings = [{"plate": "BACK01", "km": -1200}, {"plate": "ZERO01", "km": 0}, {"plate": "FAST01", "km": 31000},
                    {"plate": "PEAK01", "km": 5000, "maxDayKm": 1900}, {"plate": "SIGN01", "km": 5000, "noSignalDays": 6},
                    {"plate": "HIGH01", "km": 9000}, {"plate": "TMP123", "km": 4000}]
        a = analyze(vehicles, readings)
        self.assertEqual(self.codes(a, "NODATA"), {"no_data"})
        self.assertEqual(self.codes(a, "BACK01"), {"odometer_back"})
        self.assertEqual(self.codes(a, "ZERO01"), {"no_movement"})
        self.assertIn("daily_average", self.codes(a, "FAST01"))
        self.assertEqual(self.codes(a, "PEAK01"), {"daily_peak"})
        self.assertEqual(self.codes(a, "SIGN01"), {"no_signal"})
        self.assertEqual(self.codes(a, "HIGH01"), {"deviation"})  # +80% vs the 5 000 km of the contract
        self.assertEqual([r["plate"] for r in a["outside"]], ["TMP123"])
        self.assertEqual(a["count"]["pending"], 4)

    def test_review_resolves_a_critical_flag_only_with_a_reason(self):
        v = [vehicle("BACK01")]
        self.assertTrue(analyze(v, [{"plate": "BACK01", "km": -5, "action": "excluded"}])["rows"][0]["pending"])
        self.assertFalse(analyze(v, [{"plate": "BACK01", "km": -5, "action": "excluded", "reason": "Cambio de odómetro"}])["rows"][0]["pending"])
        self.assertTrue(analyze(v, [{"plate": "BACK01", "km": -5, "action": "adjusted", "reason": "x"}])["rows"][0]["pending"])

    def test_expected_km_comes_from_history_when_there_is_one(self):
        history = [[{"plate": "AAA111", "km": 2000}], [{"plate": "AAA111", "km": 2200}]]
        a = analyze([vehicle("AAA111")], [{"plate": "AAA111", "km": 2100}], history=history)
        row = a["rows"][0]
        self.assertEqual((row["expectedKm"], row["expectedSource"], row["flags"]), (2100, "histórico", []))

    def test_manual_starting_odometer_must_match_previous_closing(self):
        a = analyze([vehicle("AAA111")], [{"plate": "AAA111", "km": 5000, "odometerStart": 120850, "odometerEnd": 125850}],
                    previous=[{"plate": "AAA111", "odometerEnd": 120000}], source="manual")
        self.assertEqual(self.codes(a, "AAA111"), {"odometer_gap"})
