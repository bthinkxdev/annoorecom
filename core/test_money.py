"""Decimal precision and AED rounding (PRD clarification: proper decimal precision)."""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase

from core.money import (
    percent_of,
    price_lines,
    quantize_aed,
    split_vat_inclusive,
    to_decimal,
    vat_on_net,
)


class QuantizeTests(SimpleTestCase):
    def test_rounds_half_up_to_two_places(self):
        self.assertEqual(quantize_aed("1.005"), Decimal("1.01"))
        self.assertEqual(quantize_aed("1.004"), Decimal("1.00"))
        self.assertEqual(quantize_aed("2.675"), Decimal("2.68"))  # float math would give 2.67

    def test_never_uses_float_representation(self):
        self.assertEqual(to_decimal(0.1) + to_decimal(0.2), Decimal("0.3"))

    def test_none_and_blank_are_zero(self):
        self.assertEqual(quantize_aed(None), Decimal("0.00"))
        self.assertEqual(quantize_aed(""), Decimal("0.00"))

    def test_percent_of(self):
        self.assertEqual(percent_of("199.99", "10"), Decimal("20.00"))
        self.assertEqual(percent_of("33.33", "7.5"), Decimal("2.50"))


class VatTests(SimpleTestCase):
    def test_vat_on_net(self):
        self.assertEqual(vat_on_net("100.00", "5"), Decimal("5.00"))
        self.assertEqual(vat_on_net("19.99", "5"), Decimal("1.00"))

    def test_inclusive_split_always_adds_back_to_gross(self):
        for gross in ("105.00", "10.00", "0.99", "1234.56", "9.99"):
            net, vat = split_vat_inclusive(gross, "5")
            self.assertEqual(net + vat, Decimal(gross), gross)

    def test_inclusive_split_values(self):
        self.assertEqual(split_vat_inclusive("105.00", "5"), (Decimal("100.00"), Decimal("5.00")))

    def test_zero_rate_has_no_vat(self):
        self.assertEqual(split_vat_inclusive("50.00", "0"), (Decimal("50.00"), Decimal("0.00")))

    def test_price_lines_exclusive(self):
        net, vat, gross = price_lines(unit_price="100.00", quantity=3, vat_rate_percent="5", prices_include_vat=False)
        self.assertEqual((net, vat, gross), (Decimal("300.00"), Decimal("15.00"), Decimal("315.00")))

    def test_price_lines_inclusive(self):
        net, vat, gross = price_lines(unit_price="105.00", quantity=2, vat_rate_percent="5", prices_include_vat=True)
        self.assertEqual((net, vat, gross), (Decimal("200.00"), Decimal("10.00"), Decimal("210.00")))

    def test_price_lines_net_plus_vat_equals_gross_for_awkward_amounts(self):
        for unit in ("0.33", "7.77", "19.99", "123.45"):
            for qty in (1, 3, 7):
                for inclusive in (True, False):
                    net, vat, gross = price_lines(unit_price=unit, quantity=qty, vat_rate_percent="5", prices_include_vat=inclusive)
                    self.assertEqual(net + vat, gross)
                    self.assertEqual(gross.as_tuple().exponent, -2)
