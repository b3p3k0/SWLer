"""Theme palette contrast and flat-style guardrails."""

import re


def _variables(css: str, selector: str) -> dict[str, str]:
    match = re.search(
        rf"{re.escape(selector)}\s*\{{(?P<body>.*?)\}}",
        css,
        flags=re.DOTALL,
    )
    assert match, selector
    return dict(
        re.findall(r"--([a-z-]+):\s*(#[0-9a-fA-F]{6})\s*;", match.group("body"))
    )


def _luminance(color: str) -> float:
    values = [int(color[index : index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [
        value / 12.92
        if value <= 0.04045
        else ((value + 0.055) / 1.055) ** 2.4
        for value in values
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(first: str, second: str) -> float:
    lighter, darker = sorted(
        (_luminance(first), _luminance(second)), reverse=True
    )
    return (lighter + 0.05) / (darker + 0.05)


def test_all_six_theme_palettes_meet_wcag_aa(app_client):
    client, _app = app_client
    app_css = client.get("/static/css/app.css").text
    themes_css = client.get("/static/css/themes.css").text
    palettes = [_variables(app_css, ":root")]
    for selector in (
        'html[data-theme="logbook"][data-mode="light"]',
        'html[data-theme="blue-dial"][data-mode="dark"]',
        'html[data-theme="blue-dial"][data-mode="light"]',
        'html[data-theme="archive"][data-mode="dark"]',
        'html[data-theme="archive"][data-mode="light"]',
    ):
        palettes.append(_variables(themes_css, selector))

    for palette in palettes:
        for foreground, background in (
            ("text", "bg"),
            ("muted", "bg"),
            ("amber", "bg"),
            ("amber-ink", "amber"),
        ):
            ratio = _contrast(palette[foreground], palette[background])
            assert ratio >= 4.5, (foreground, background, ratio)


def test_theme_styles_remain_flat(app_client):
    client, _app = app_client
    css = (
        client.get("/static/css/app.css").text
        + client.get("/static/css/themes.css").text
    ).lower()
    assert "gradient" not in css
    assert "box-shadow" not in css
    assert "border-radius: 999" not in css
