from decimal import Decimal
from itertools import product
from unittest import TestCase

import numpy as np

from scoring import fuzzy


class MembershipTests(TestCase):
    def test_triangle(self):
        np.testing.assert_array_equal(
            fuzzy.membership([-1, 0, 1, 2, 3, 4, 5], (0, 2, 4)),
            [0, 0, 0.5, 1, 0.5, 0, 0],
        )

    def test_trapezoid(self):
        np.testing.assert_array_equal(
            fuzzy.membership([-1, 0, 1, 2, 3, 4, 5, 6, 7], (0, 2, 4, 6)),
            [0, 0, 0.5, 1, 1, 1, 0.5, 0, 0],
        )
        self.assertEqual(fuzzy.membership(0, (0, 0, 0, 1)), 1)
        self.assertEqual(fuzzy.membership(10, (2, 4, 10, 10)), 1)
        self.assertEqual(fuzzy.membership(10.01, (2, 4, 10, 10)), 0)

    def test_zero_area(self):
        with self.assertRaisesRegex(fuzzy.ModelError, "площадь"):
            fuzzy.centroid(np.zeros_like(fuzzy.GRID))

    def test_thresholds(self):
        for score, expected in zip(
            ("39.99", "40.00", "69.99", "70.00"),
            ("reject", "review", "review", "approve"),
        ):
            with self.subTest(score=score):
                self.assertEqual(
                    fuzzy.recommendation(Decimal(score), 40, 70), expected
                )

    def test_coverage_checks_knots_and_midpoints(self):
        variables = {}
        for code, (name, unit, maximum) in fuzzy.SCALES.items():
            variables[code] = {
                "name": name,
                "unit": unit,
                "min": 0,
                "max": maximum,
                "output": code == "score",
                "terms": {
                    i: {
                        "name": str(i),
                        "shape": "P",
                        "points": (0, 0, maximum, maximum),
                    }
                    for i in range(3)
                },
            }
        model = {
            "variables": variables,
            "thresholds": (40, 70),
            "rules": list(
                (n, key, 0)
                for n, key in enumerate(product(range(3), repeat=4), 1)
            ),
        }
        self.assertEqual(fuzzy.validate(model), [])
        for i in range(3):
            variables["income"]["terms"][i]["points"] = (
                (0, 0, 100, 150) if i == 0 else (150, 200, 300, 300)
            )
        self.assertTrue(any("150" in error for error in fuzzy.validate(model)))
