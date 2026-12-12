"""Pastel name badges for the Principal's teacher history tables."""

from collections import defaultdict
from colorsys import hls_to_rgb
from functools import lru_cache
from itertools import combinations, product
from math import atan2, degrees, dist, hypot


PASTELS = (
    "#dcebfa",  # Blue
    "#ddf2e5",  # Mint
    "#fce5d6",  # Peach
    "#f7f0c8",  # Yellow
    "#e8ddf7",  # Lavender
    "#f7dde8",  # Pink
    "#d7f0ef",  # Aqua
    "#e5ebd5",  # Sage
    "#e8e0d6",  # Sand
    "#f3d0c8",  # Coral
    "#d9dde5",  # Slate
)


def perceptual_colour(colour):
    """Return OKLab coordinates with less weight on differences in lightness."""
    rgb = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in rgb)
    l = (.4122214708 * r + .5363325363 * g + .0514459929 * b) ** (1 / 3)
    m = (.2119034982 * r + .6806995451 * g + .1073969566 * b) ** (1 / 3)
    s = (.0883024619 * r + .2817188376 * g + .6299787005 * b) ** (1 / 3)
    return (
        .5 * (.2104542553 * l + .7936177850 * m - .0040720468 * s),
        1.9779984951 * l - 2.4285922050 * m + .4505937099 * s,
        .0259040371 * l + .7827717662 * m - .8086757660 * s,
    )


def pastel_options(size):
    # Sample the hue wheel while keeping lightness and saturation in a narrow
    # pastel range. Deduplicate after conversion to displayable RGB.
    colours = dict.fromkeys(PASTELS)
    hue_steps = max(72, size // 4)
    for lightness, saturation in product((.85, .93, .89, .87, .91), (.40, .63, .52)):
        for hue in range(hue_steps):
            rgb = hls_to_rgb(hue / hue_steps, lightness, saturation)
            colours["#" + "".join(f"{round(channel * 255):02x}" for channel in rgb)] = None
        if len(colours) >= max(360, size * 2):
            break
    return tuple(colours)


@lru_cache(maxsize=8)
def assign_teacher_colours(groups, recent_groups, default_class_groups):
    neighbours = defaultdict(dict)
    for group in groups:
        for teacher in group:
            neighbours.setdefault(teacher, {})
        # The smallest view shared by two teachers determines how much room
        # there is to give them distinct families. Dense views still contribute.
        # Give the latest five-year views priority independently of which year
        # the principal opens, so historical navigation keeps the same mapping.
        weight = (32 if group in recent_groups else 1) / max(8, len(group)) ** 3
        if group in default_class_groups:
            weight *= 32
        for first, second in combinations(group, 2):
            weight_for_pair = max(neighbours[first].get(second, 0), weight)
            neighbours[first][second] = neighbours[second][first] = weight_for_pair

    options = pastel_options(len(neighbours))
    points = tuple(map(perceptual_colour, options))
    hues = tuple(degrees(atan2(b, a)) % 360 if hypot(a, b) >= .012 else None for _, a, b in points)
    chosen = {}
    available = set(range(len(options)))

    @lru_cache(maxsize=None)
    def penalty(first, second):
        separation = dist(points[first], points[second])
        first_hue, second_hue = hues[first], hues[second]
        hue_penalty = 0
        if first_hue is not None and second_hue is not None:
            difference = abs(first_hue - second_hue)
            hue_gap = min(difference, 360 - difference)
            hue_penalty = (.090 * max(0, 1 - hue_gap / 40)) ** 4
        return max(0, .075 - separation) ** 4 + hue_penalty

    def choose(teacher):
        nearby = [
            (chosen[other], weight)
            for other, weight in neighbours[teacher].items() if other in chosen
        ]
        return min(available, key=lambda colour: (
            sum(weight * penalty(min(colour, other), max(colour, other)) for other, weight in nearby),
            colour,
        ))

    def swap_cost(teacher, colour, excluded):
        return sum(
            weight * penalty(min(colour, chosen[other]), max(colour, chosen[other]))
            for other, weight in neighbours[teacher].items() if other != excluded
        )

    # Start with teachers already constrained by the most assigned neighbours.
    remaining = set(neighbours)
    while remaining:
        teacher = min(remaining, key=lambda pk: (
            -len(neighbours[pk].keys() & chosen.keys()), -len(neighbours[pk]), pk,
        ))
        chosen[teacher] = choose(teacher)
        available.remove(chosen[teacher])
        remaining.remove(teacher)

    # Revisit early choices once the colours of all their neighbours are known.
    for _ in range(3):
        for teacher in reversed(chosen):
            available.add(chosen[teacher])
            chosen[teacher] = choose(teacher)
            available.remove(chosen[teacher])
        # Swaps let a teacher take a better hue already in use while keeping
        # every teacher's RGB value unique.
        for first, second in combinations(chosen, 2):
            a, b = chosen[first], chosen[second]
            before = swap_cost(first, a, second) + swap_cost(second, b, first)
            after = swap_cost(first, b, second) + swap_cost(second, a, first)
            if after + 1e-12 < before:
                chosen[first], chosen[second] = b, a
    return {teacher: options[colour] for teacher, colour in chosen.items()}
