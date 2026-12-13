from decimal import ROUND_HALF_UP, Decimal
from itertools import product
from math import isfinite

import numpy as np

SCALES = {
    "income": ("Доход", "тыс. руб.", 300),
    "load": ("Нагрузка", "%", 100),
    "experience": ("Стаж", "лет", 20),
    "delays": ("Просрочки", "шт.", 10),
    "score": ("Балл", "баллов", 100),
}
INPUTS = tuple(SCALES)[:-1]
GRID = np.linspace(0, 100, 10001)


class ModelError(ValueError):
    pass


def membership(x, points):
    a, b, c = points[:3]
    if len(points) == 3:
        c, d = b, c
    else:
        d = points[3]
    x = np.asarray(x, dtype=float)
    left = np.clip((x - a) / (b - a), 0, 1) if b > a else (x >= a)
    right = np.clip((d - x) / (d - c), 0, 1) if d > c else (x <= d)
    return np.minimum(left, right).astype(float)


def validate(model):
    variables = model["variables"]
    errors = []
    if set(variables) != set(SCALES):
        errors.append(
            "Ожидаются четыре входа и один выход с заданными кодами."
        )
    for code, (name, unit, maximum) in SCALES.items():
        if code not in variables:
            continue
        variable = variables[code]
        if (
            variable["min"],
            variable["max"],
            variable["unit"],
            variable["output"],
        ) != (0, maximum, unit, code == "score"):
            errors.append(f"{name}: изменена физическая шкала.")
        terms = variable["terms"]
        if set(terms) != {0, 1, 2}:
            errors.append(f"{name}: нужны термы с индексами 0–2.")
            continue
        nodes = {0, maximum}
        valid = True
        for term in terms.values():
            points = term["points"]
            finite = all(
                p is not None and isfinite(p) and 0 <= p <= maximum
                for p in points
            )
            ordered = finite and (
                (
                    term["shape"] == "T"
                    and len(points) == 3
                    and points[0] < points[1] < points[2]
                )
                or (
                    term["shape"] == "P"
                    and len(points) == 4
                    and sorted(points) == list(points)
                    and points[0] < points[-1]
                )
            )
            if not ordered:
                errors.append(f"{name}, «{term['name']}»: неверные параметры.")
                valid = False
            else:
                nodes.update(points)
        if valid:
            ordered_nodes = sorted(nodes)
            probes = sorted(
                nodes
                | {
                    (a + b) / 2
                    for a, b in zip(ordered_nodes, ordered_nodes[1:])
                }
            )
            coverage = np.maximum.reduce(
                [membership(probes, term["points"]) for term in terms.values()]
            )
            gaps = np.flatnonzero(coverage == 0)
            if gaps.size:
                errors.append(
                    f"{name}: отсутствует покрытие "
                    f"в точке {probes[gaps[0]]:g}."
                )
    lower, upper = model["thresholds"]
    if not (isfinite(lower) and isfinite(upper) and 0 < lower < upper < 100):
        errors.append(
            "Пороги должны удовлетворять 0 < нижний < верхний < 100."
        )
    seen = {}
    for number, conditions, output in model["rules"]:
        if (
            conditions is None
            or len(conditions) != 4
            or any(i not in range(3) for i in conditions)
            or output not in range(3)
        ):
            errors.append(
                f"Правило № {number}: нужны четыре условия "
                "и одно заключение своей версии."
            )
            continue
        if conditions in seen:
            errors.append(
                f"Правила № {seen[conditions]} и № {number} повторяют условия."
            )
        seen[conditions] = number
    if set(seen) != set(product(range(3), repeat=4)):
        errors.append("База правил не покрывает все 81 сочетание условий.")
    return errors


def recommendation(score, lower, upper):
    if score < lower:
        return "reject"
    if score < upper:
        return "review"
    return "approve"


def centroid(aggregated):
    area = np.trapezoid(aggregated, GRID)
    if not isfinite(area) or area <= 0:
        raise ModelError("Нулевая или некорректная площадь выходной фигуры.")
    center = float(np.trapezoid(GRID * aggregated, GRID) / area)
    if not isfinite(center):
        raise ModelError("Центр тяжести не является конечным числом.")
    return center


def evaluate(model, inputs):
    errors = validate(model)
    if errors:
        raise ModelError(" ".join(errors))
    variables = model["variables"]
    degrees = {}
    for code in INPUTS:
        value = inputs[code]
        if not isfinite(value) or not 0 <= value <= variables[code]["max"]:
            raise ModelError(
                f"{variables[code]['name']}: значение вне области модели."
            )
        degrees[code] = [
            float(membership(value, variables[code]["terms"][i]["points"]))
            for i in range(3)
        ]
    outputs = variables["score"]["terms"]
    heights = [0.0] * 3
    protocol = []
    for number, conditions, output in model["rules"]:
        alpha = min(degrees[code][i] for code, i in zip(INPUTS, conditions))
        if alpha > 0:
            heights[output] = max(heights[output], alpha)
            parts = [
                f"{variables[code]['name']} — "
                f"{variables[code]['terms'][i]['name']}"
                for code, i in zip(INPUTS, conditions)
            ]
            protocol.append(
                {
                    "number": number,
                    "alpha": alpha,
                    "text": "ЕСЛИ "
                    + " И ".join(parts)
                    + " ТО балл — "
                    + outputs[output]["name"],
                }
            )
    aggregate = np.maximum.reduce(
        [
            np.minimum(membership(GRID, outputs[i]["points"]), heights[i])
            for i in range(3)
        ]
    )
    center = centroid(aggregate)
    score = Decimal(str(center)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    degrees["score"] = [
        float(membership(float(score), outputs[i]["points"])) for i in range(3)
    ]
    level = max(range(3), key=degrees["score"].__getitem__)
    protocol.sort(key=lambda row: (-row["alpha"], row["number"]))
    return {
        "score": score,
        "center": center,
        "memberships": degrees,
        "level": outputs[level]["name"],
        "recommendation": recommendation(score, *model["thresholds"]),
        "protocol": protocol,
        "heights": heights,
    }
