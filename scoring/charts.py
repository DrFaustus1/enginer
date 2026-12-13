import numpy as np

from .fuzzy import SCALES, membership


def charts(variables, inputs=None, snapshot=None):
    result = []
    for code in SCALES:
        if code not in variables:
            continue
        variable = variables[code]
        terms = sorted(
            variable["terms"].items(), key=lambda item: int(item[0])
        )
        if len(terms) != 3:
            continue
        maximum = variable["max"]
        grid = np.linspace(0, maximum, 301)
        chart = {
            "name": variable["name"],
            "unit": variable["unit"],
            "max": maximum,
            "lines": [],
        }
        chart["ticks"] = [
            {"x": 44 + i * 87, "label": f"{maximum * i / 4:g}"}
            for i in range(5)
        ]

        def points(xs, ys):
            return " ".join(
                f"{44 + x * 348 / maximum:.2f},{133 - y * 105:.2f}"
                for x, y in zip(xs, ys)
            )

        for index, term in terms:
            params = term["points"]
            if any(p is None for p in params):
                continue
            nodes = np.unique(np.concatenate(([0, maximum], params)))
            nodes = nodes[(nodes >= 0) & (nodes <= maximum)]
            values = membership(nodes, params)
            # Duplicate interior support edges to draw vertical shoulders.
            left, right = params[0], params[-1]
            coordinates = list(zip(nodes, values))
            if left == params[1] and 0 < left < maximum:
                coordinates.insert(1, (left, 0))
            if right == params[-2] and 0 < right < maximum:
                coordinates.insert(-1, (right, 0))
            xs, ys = zip(*coordinates)
            chart["lines"].append(
                {
                    "name": term["name"],
                    "color": ("#b54a32", "#875718", "#007669")[int(index)],
                    "points": points(xs, ys),
                }
            )
        if snapshot and code == "score":
            heights = snapshot["heights"]
            values = np.maximum.reduce(
                [
                    np.minimum(
                        heights[int(index)], membership(grid, term["points"])
                    )
                    for index, term in terms
                ]
            )
            chart["fill"] = "44,133 " + points(grid, values) + " 392,133"
            chart["marker"] = 44 + snapshot["center"] * 348 / maximum
        elif inputs and code in inputs:
            chart["marker"] = 44 + inputs[code] * 348 / maximum
        result.append(chart)
    return result
