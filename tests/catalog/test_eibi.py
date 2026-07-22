"""EiBi refresh: season, parser (two-tier), staging, merge, zero-write proof."""

import hashlib
import math
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from swler.catalog.db import initialize_database
from swler.catalog.eibi import (
    _URL_RE,
    EibiError,
    Row,
    _classify,
    _load_selectors,
    _parse_date_state,
    _parse_days,
    _parse_time,
    default_fetch,
    parse_rows,
    refresh,
    season_for,
    season_url,
    stage,
)
from swler.catalog.seed import apply_seed
from swler.config import Settings

_SAMPLE = Path(__file__).parent / "fixtures" / "sked-a26-sample.csv"

# Crafted 11-field rows for threshold tests. "WWV Colorado (m.ann.)" with
# Lng=-TS and Target=USA matches the wwv selector; "Nobody Radio" matches none.
_GOOD_WWV = "5000;0000-2400;;USA;WWV Colorado (m.ann.);-TS;USA;;1;;"
_BAD_WWV = "5000;XXXX-YYYY;;USA;WWV Colorado (m.ann.);-TS;USA;;1;;"
_BAD_NOBODY = "5000;XXXX-YYYY;;USA;Nobody Radio;E;NAm;;1;;"


@pytest.fixture
def db(tmp_path):
    handle = initialize_database(Settings(db_path=str(tmp_path / "swler.db")))
    with closing(handle.connect()) as conn:
        apply_seed(conn)
    return handle


def _sample_text():
    return _SAMPLE.read_text(encoding="latin-1")


def _fetch_sample(_url):
    return _sample_text()


def _dump(conn):
    return "\n".join(conn.iterdump())


def _db_fingerprint(handle):
    with closing(handle.connect()) as conn:
        return hashlib.sha256(_dump(conn).encode()).hexdigest()


def _append_rows(*rows):
    """Fetcher returning the official sample plus crafted data rows."""
    text = _sample_text().rstrip("\r\n") + "\r\n" + "\r\n".join(rows) + "\r\n"
    return lambda _url: text


def _subtree_dump(conn, station_id):
    """Every stored value under one station: the station row, its channels,
    their schedules, and its tag associations."""
    rows = [
        tuple(r)
        for r in conn.execute(
            "SELECT * FROM stations WHERE id = ?", (station_id,)
        ).fetchall()
    ]
    rows += [
        tuple(r)
        for r in conn.execute(
            "SELECT * FROM channels WHERE station_id = ? ORDER BY id", (station_id,)
        ).fetchall()
    ]
    rows += [
        tuple(r)
        for r in conn.execute(
            "SELECT * FROM schedules WHERE channel_id IN "
            "(SELECT id FROM channels WHERE station_id = ?) ORDER BY id",
            (station_id,),
        ).fetchall()
    ]
    rows += [
        tuple(r)
        for r in conn.execute(
            "SELECT * FROM station_tags WHERE station_id = ? ORDER BY tag_id",
            (station_id,),
        ).fetchall()
    ]
    return rows


def _wtww_mutated_sample():
    """The official sample with WTWW's 9930 rows removed and its 9475 row's
    time changed — the source material a merge would normally apply."""
    lines = []
    for line in _sample_text().splitlines():
        if "WTWW" in line and line.startswith("9930;"):
            continue  # removed source channel
        if "WTWW" in line and line.startswith("9475;"):
            line = line.replace("2000-2400", "2100-2400", 1)  # changed schedule
        lines.append(line)
    return "\r\n".join(lines) + "\r\n"


# -- season ----------------------------------------------------------------


def test_season_boundaries():
    # A26 runs 2026-03-29 .. 2026-10-24; B26 begins 2026-10-25.
    assert season_for(date(2026, 3, 28))[0] == "b25"
    assert season_for(date(2026, 3, 29)) == ("a26", date(2026, 3, 29), date(2026, 10, 24))
    assert season_for(date(2026, 7, 22))[0] == "a26"
    assert season_for(date(2026, 10, 24))[0] == "a26"
    assert season_for(date(2026, 10, 25))[0] == "b26"
    assert season_for(date(2027, 1, 1))[0] == "b26"  # winter carries the year
    assert season_url("a26") == "http://www.eibispace.de/dx/sked-a26.csv"


# -- parser grammar --------------------------------------------------------


def test_parse_days_grammar():
    assert _parse_days("") == 0b1111111  # daily
    assert _parse_days("USB") == 0b1111111  # sideband marker, not a day
    assert _parse_days("Mo") == 0b0000001
    assert _parse_days("SaSu") == 0b1100000  # concatenated pair
    assert _parse_days("Mo-Fr") == 0b0011111
    assert _parse_days("Su-Mo") == 0b1000001  # week wrap
    assert _parse_days("We,Sa") == 0b0100100
    assert _parse_days("1245") == 0b0011011  # digit form
    # Unsupported markers -> None (skipped).
    for token in ("irr", "alt", "test", "1.Sa", "Last7", "MF-15", "15Sep"):
        assert _parse_days(token) is None


def test_parse_time():
    assert _parse_time("0000-2400") == (0, 1440)
    assert _parse_time("1300-0130") == (780, 90)  # cross-midnight
    assert _parse_time("0600-0600") is None  # zero length
    assert _parse_time("bad") is None


def test_parse_time_strict_components():
    """RA regression: raw HHMM components validate before conversion, so an
    impossible minute (1260) can never normalize into a real time (1300)."""
    assert _parse_time("2359-2400") == (1439, 1440)
    assert _parse_time("0000-0001") == (0, 1)
    for token in (
        "1260-1400",  # start minute 60 (previously normalized to 1300)
        "0060-0200",  # start minute 60 (previously normalized to 0100)
        "1300-0060",  # end minute 60
        "2360-2400",  # start minute 60 at hour 23
        "2400-0100",  # start hour 24
        "1200-2401",  # end past 2400
        "1200-2460",  # end minute 60
        "1200-0000",  # end 0000 (must be written 2400)
        "0000-0000",  # zero length at midnight
        "12a0-1300",  # non-digit
        "+130-0200",  # signed number
    ):
        assert _parse_time(token) is None, token


def test_parse_date_state_leap_and_year_wrap():
    """RA regression: every season year is tried, so a leap day in a cross-year
    B season resolves through the one year of the pair in which it exists."""
    code, b27_from, b27_to = season_for(date(2027, 12, 1))
    assert code == "b27"
    assert (b27_from, b27_to) == (date(2027, 10, 31), date(2028, 3, 25))
    # 29 Feb exists only in 2028; previously the 2027 ValueError returned bad.
    assert _parse_date_state("2902", b27_from, b27_to) == ("ok", date(2028, 2, 29))
    # B-year wrap: pre-new-year dates keep the from-year, post-wrap the to-year.
    assert _parse_date_state("1512", b27_from, b27_to) == ("ok", date(2027, 12, 15))
    assert _parse_date_state("1501", b27_from, b27_to) == ("ok", date(2028, 1, 15))
    # No season year has a 29 Feb in B26 -> bad, not a synthesized year.
    _, b26_from, b26_to = season_for(date(2026, 12, 1))
    assert _parse_date_state("2902", b26_from, b26_to) == ("bad", None)
    _, a26_from, a26_to = season_for(date(2026, 7, 22))
    # A nonexistent calendar date in every season year stays bad.
    assert _parse_date_state("9999", a26_from, a26_to) == ("bad", None)
    assert _parse_date_state("3002", a26_from, a26_to) == ("bad", None)
    # An out-of-season P=1 window date resolves to the nearest season year —
    # only ever a year of the pair, never a fabricated one (official A26 files
    # carry November..February rotations; see _parse_date_state docstring).
    assert _parse_date_state("1512", a26_from, a26_to) == ("ok", date(2026, 12, 15))
    assert _parse_date_state("1504", b27_from, b27_to) == ("ok", date(2028, 4, 15))
    assert _parse_date_state("", a26_from, a26_to) == ("absent", None)
    assert _parse_date_state("[0726]", a26_from, a26_to) == ("absent", None)


# -- tier 1 fatal ----------------------------------------------------------


def test_parse_rejects_bad_header():
    with pytest.raises(EibiError, match="header"):
        parse_rows("wrong;header;line\n" + "10000;0000-2400;;USA;X;-TS;USA;a;1;;\n" * 1200)


def test_parse_rejects_control_chars():
    text = _sample_text().replace("WWV", "WW\x00V", 1)
    with pytest.raises(EibiError, match="control"):
        parse_rows(text)


def test_parse_rejects_wrong_column_count():
    header = _sample_text().splitlines()[0]
    with pytest.raises(EibiError, match="column"):
        parse_rows(header + "\n10000;0000-2400;too;few;columns\n" * 1200)


def test_parse_rejects_tiny_file():
    header = _sample_text().splitlines()[0]
    with pytest.raises(EibiError, match="small"):
        parse_rows(header + "\n10000;0000-2400;;USA;X;-TS;USA;a;1;;\n")


def test_official_sample_parses():
    rows = parse_rows(_sample_text())
    assert len(rows) > 9000  # the real file is usable despite isolated bad rows


# -- fetch URL allowlist (no network is ever touched) -----------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://www.eibispace.de/dx/sked-a26.csv",  # wrong scheme
        "http://eibispace.de/dx/sked-a26.csv",  # wrong host
        "http://evil.example/dx/sked-a26.csv",  # other host
        "http://www.eibispace.de:8080/dx/sked-a26.csv",  # explicit port
        "http://www.eibispace.de/dx/sked-a26.csv?x=1",  # query
        "http://www.eibispace.de/dx/sked-a26.csv#frag",  # fragment
        "http://www.eibispace.de/other/sked-a26.csv",  # wrong path
        "http://www.eibispace.de/dx/../dx/sked-a26.csv",  # traversal
        "http://www.eibispace.de/dx/sked-c26.csv",  # bad season letter
        "http://www.eibispace.de/dx/sked-a26.csv.exe",  # trailing junk
        "file:///etc/passwd",  # non-HTTP scheme
        "",
    ],
)
def test_default_fetch_rejects_off_contract_urls(url):
    # The allowlist check precedes opener construction, so no network I/O can
    # occur for any of these.
    with pytest.raises(EibiError, match="off-contract"):
        default_fetch(url)


def test_generated_season_urls_are_on_contract():
    for code in ("a26", "b26", "a00", "b99"):
        assert _URL_RE.fullmatch(season_url(code)) is not None


# -- candidate classification (deliberate vs invalid) -----------------------


def _row(**overrides):
    base = {
        "khz": "5000", "time": "0000-2400", "days": "", "itu": "USA",
        "station": "WWV Colorado (m.ann.)", "lng": "-TS", "target": "USA",
        "remarks": "", "persistence": "1", "start": "", "stop": "",
    }
    base.update(overrides)
    return Row(**base)


_SEASON_A26 = ("a26", date(2026, 3, 29), date(2026, 10, 24))


def _classify_a26(row):
    return _classify(row, "AM", *_SEASON_A26)[0]


def test_classify_deliberate_exclusions():
    # Inactive and season-inactive persistence codes.
    assert _classify_a26(_row(persistence="8")) == "deliberate"  # inactive
    assert _classify_a26(_row(persistence="4")) == "deliberate"  # winter-only in A
    assert _classify(_row(persistence="5"), "AM", "b26", date(2026, 10, 25),
                     date(2027, 3, 27))[0] == "deliberate"  # summer-only in B
    # Known day markers we cannot represent.
    for token in ("alt", "altFr", "harm", "imod", "irr", "tent", "test",
                  "Haj", "Ram", "1.Sa", "Last7", "MF-15", "15Sep"):
        assert _classify_a26(_row(days=token)) == "deliberate"
    # Digital / teletype language markers.
    for lng in ("-HF", "-TY", "-FX"):
        assert _classify_a26(_row(lng=lng)) == "deliberate"


def test_classify_invalid_rows():
    assert _classify_a26(_row(time="XXXX-YYYY")) == "invalid"
    assert _classify_a26(_row(time="0600-0600")) == "invalid"  # zero length
    assert _classify_a26(_row(khz="not-a-freq")) == "invalid"
    assert _classify_a26(_row(persistence="what")) == "invalid"
    assert _classify_a26(_row(start="9999")) == "invalid"  # impossible DDMM
    assert _classify_a26(_row(days="Xx")) == "invalid"  # not a known marker
    assert _classify_a26(_row(persistence="6")) == "invalid"  # p=6 needs dates


def test_classify_staged_rows():
    assert _classify_a26(_row()) == "staged"
    assert _classify(_row(days="USB"), "AM", *_SEASON_A26)[1].mode == "USB"
    assert _classify(_row(lng="-CW"), "AM", *_SEASON_A26)[1].mode == "CW"
    # Summer-only p=5 is active during an A season.
    assert _classify_a26(_row(persistence="5")) == "staged"


def test_classify_p6_leap_day_in_cross_year_b_season():
    """RA reproduction: P6 start=2902 stop=0103 in B27 must stage."""
    season = season_for(date(2027, 12, 1))
    category, staged = _classify(
        _row(persistence="6", start="2902", stop="0103"), "AM", *season
    )
    assert category == "staged"
    assert staged.valid_from == "2028-02-29"
    assert staged.valid_to == "2028-03-01"


def test_classify_frequency_band_and_overflow():
    """RA regression: any frequency outside 100 kHz..30 MHz — or a non-finite
    or overflowing form — is invalid before the merge, never a sqlite error."""
    assert _classify_a26(_row(khz="100")) == "staged"  # 100 kHz lower bound
    assert _classify_a26(_row(khz="30000")) == "staged"  # 30 MHz upper bound
    for khz in ("-1", "0", "99.999", "30000.001", "1e400", "-1e400",
                "inf", "-inf", "nan"):
        assert _classify_a26(_row(khz=khz)) == "invalid", khz


def test_classify_day_token_families():
    """RA regression: only the explicit unsupported token families are
    deliberate; malformed numeric/mixed tokens count as invalid."""
    deliberate = (
        "1.Sa", "2.Su", "5.Fr",  # nth weekday
        "Last7", "LastSu",  # last week / last weekday
        "MF-15",  # Mo-Fr bounded by a day of month
        "15Sep", "5Apr", "24Dec", "31May",  # single calendar date
        "Test", "Tests", "spur",  # markers observed in the official file
    )
    for token in deliberate:
        assert _classify_a26(_row(days=token)) == "deliberate", token
    invalid = (
        "0", "8", "9",  # digits outside the 1..7 day grammar
        "garbage9", "9garbage",  # mixed junk (previously deliberate via digit)
        "1289",  # numeric with out-of-grammar digits
        "6.Sa", "0.Sa", "9.Xx",  # nth weekday out of range / unknown day
        "Last0", "Last8", "Last",  # last-week out of range / bare
        "MF-0", "MF-32", "MF-",  # day of month out of range / bare
        "0Sep", "32Sep", "15Xyz",  # calendar date out of range / unknown month
    )
    for token in invalid:
        assert _classify_a26(_row(days=token)) == "invalid", token


# -- merge against the official sample -------------------------------------


def test_refresh_against_official_sample_and_idempotent(db):
    now = datetime(2026, 7, 22, tzinfo=UTC)
    with closing(db.connect()) as conn:
        run = refresh(conn, now=now, fetch_text=_fetch_sample)
    assert run.status == "success"
    assert run.season == "a26"
    assert run.hidden == 0  # no seeded row is churned
    assert run.skipped > 0  # isolated unusable candidate rows counted, not fatal
    # No seeded channel or schedule was hidden by the refresh.
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM channels WHERE hidden = 1").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM schedules WHERE hidden = 1").fetchone()[0] == 0
    # A second identical refresh changes nothing.
    with closing(db.connect()) as conn:
        again = refresh(conn, now=now, fetch_text=_fetch_sample)
    assert (again.added, again.updated, again.hidden) == (0, 0, 0)


def test_refresh_preserves_user_state(db):
    now = datetime(2026, 7, 22, tzinfo=UTC)
    with closing(db.connect()) as conn:
        # User edits on a source station: notes, a user tag, a hidden flag.
        station_id = conn.execute(
            "SELECT id FROM stations WHERE source_key = 'wwv'"
        ).fetchone()[0]
        conn.execute("UPDATE stations SET notes = 'mine', hidden = 1 WHERE id = ?", (station_id,))
        conn.execute(
            "INSERT OR IGNORE INTO tags (name, created_at) VALUES ('Music', 't')"
        )
        tag_id = conn.execute("SELECT id FROM tags WHERE name = 'Music'").fetchone()[0]
        conn.execute(
            "INSERT INTO station_tags (station_id, tag_id, source) VALUES (?, ?, 'user')",
            (station_id, tag_id),
        )
    with closing(db.connect()) as conn:
        refresh(conn, now=now, fetch_text=_fetch_sample)
        row = conn.execute(
            "SELECT notes, hidden FROM stations WHERE id = ?", (station_id,)
        ).fetchone()
        assert row["notes"] == "mine"  # user notes preserved
        assert row["hidden"] == 1  # user hidden flag preserved
        assert conn.execute(
            "SELECT COUNT(*) FROM station_tags WHERE station_id = ? AND source = 'user'",
            (station_id,),
        ).fetchone()[0] == 1  # user tag preserved


# -- detached stations: the whole subtree is skipped ------------------------


def test_detached_station_subtree_is_never_touched(db):
    """RA regression: WTWW detached=1 plus changed/removed WTWW source rows.

    Detachment must stop ALL source changes — additions, updates, and hides —
    anywhere in that station's subtree. Proven by a logical dump of the whole
    subtree being identical before and after the refresh.
    """
    fetcher = lambda _url: _wtww_mutated_sample()  # noqa: E731
    with closing(db.connect()) as conn:
        station_id = conn.execute(
            "SELECT id FROM stations WHERE source_key = 'wtww'"
        ).fetchone()[0]
        conn.execute("UPDATE stations SET detached = 1 WHERE id = ?", (station_id,))
        before = _subtree_dump(conn, station_id)
    with closing(db.connect()) as conn:
        run = refresh(conn, now=datetime(2026, 7, 22, tzinfo=UTC), fetch_text=fetcher)
        assert _subtree_dump(conn, station_id) == before  # bit-for-bit identical
        assert run.hidden == 0  # nothing under WTWW (or elsewhere) was hidden


def test_undetached_station_absorbs_the_same_source_changes(db):
    """Companion proof that the mutated sample is effective: without detachment
    the removed 9930 channel is hidden and the changed 9475 schedule churns."""
    fetcher = lambda _url: _wtww_mutated_sample()  # noqa: E731
    with closing(db.connect()) as conn:
        run = refresh(conn, now=datetime(2026, 7, 22, tzinfo=UTC), fetch_text=fetcher)
        hidden_9930 = conn.execute(
            "SELECT c.hidden FROM channels c JOIN stations s ON s.id = c.station_id "
            "WHERE s.source_key = 'wtww' AND c.frequency_hz = 9930000"
        ).fetchone()[0]
    assert hidden_9930 == 1  # vanished source channel hides (never deletes)
    assert run.hidden >= 1


# -- selector with no candidates in the season file -------------------------


def test_vanished_station_channels_hide_and_user_hidden_is_preserved(db):
    """A canonical station absent from the season file (tolerated by the ≥60%
    selector floor) has its remaining visible source channels hidden — the same
    reversible hide as any vanished channel. Already-hidden children stay
    hidden and are not recounted; user notes and the station row survive."""
    text = "\r\n".join(
        line for line in _sample_text().splitlines() if "WTWW" not in line
    ) + "\r\n"
    with closing(db.connect()) as conn:
        station_id = conn.execute(
            "SELECT id FROM stations WHERE source_key = 'wtww'"
        ).fetchone()[0]
        conn.execute("UPDATE stations SET notes = 'mine' WHERE id = ?", (station_id,))
        # The user has already hidden one channel; that transition is theirs.
        conn.execute(
            "UPDATE channels SET hidden = 1 WHERE station_id = ? AND "
            "frequency_hz = 9930000",
            (station_id,),
        )
        visible_before = conn.execute(
            "SELECT COUNT(*) FROM channels WHERE station_id = ? AND hidden = 0",
            (station_id,),
        ).fetchone()[0]
    with closing(db.connect()) as conn:
        run = refresh(
            conn,
            now=datetime(2026, 7, 22, tzinfo=UTC),
            fetch_text=lambda _url: text,
        )
        station = conn.execute(
            "SELECT hidden, notes FROM stations WHERE id = ?", (station_id,)
        ).fetchone()
        unhidden = conn.execute(
            "SELECT COUNT(*) FROM channels WHERE station_id = ? AND hidden = 0",
            (station_id,),
        ).fetchone()[0]
    assert unhidden == 0  # every source channel is now hidden
    assert station["hidden"] == 0  # the station row itself is untouched
    assert station["notes"] == "mine"
    assert run.hidden >= visible_before  # true transitions only, no recount


# -- >20% semantic-invalid candidate threshold ------------------------------


def _boundary_padding():
    """Compute (bad, good) row counts that put the official sample exactly at
    the 20% invalid-candidate boundary: 5·(I+bad) == C+bad+good."""
    staging = stage(
        parse_rows(_sample_text()), _load_selectors(), season_for(date(2026, 7, 22))
    )
    c, i = staging.candidates, staging.invalid
    bad = max(0, math.ceil((c - 5 * i) / 4))
    good = 4 * bad + 5 * i - c
    assert good >= 0
    return bad, good


def test_exactly_twenty_percent_invalid_is_allowed(db):
    bad, good = _boundary_padding()
    fetcher = _append_rows(*([_BAD_WWV] * bad + [_GOOD_WWV] * good))
    with closing(db.connect()) as conn:
        run = refresh(conn, now=datetime(2026, 7, 22, tzinfo=UTC), fetch_text=fetcher)
    assert run.status == "success"
    assert run.skipped >= bad  # the invalid rows were counted, not merged


def test_over_twenty_percent_invalid_is_fatal_and_writes_nothing(db):
    bad, good = _boundary_padding()
    fetcher = _append_rows(*([_BAD_WWV] * (bad + 1) + [_GOOD_WWV] * good))
    before = _db_fingerprint(db)
    with closing(db.connect()) as conn, pytest.raises(EibiError, match="malformed"):
        refresh(conn, now=datetime(2026, 7, 22, tzinfo=UTC), fetch_text=fetcher)
    assert _db_fingerprint(db) == before  # zero writes, including sync_runs


def test_mass_invalid_candidates_are_fatal(db):
    """RA regression: 2,000 selector-matched WWV rows with a bad time must be
    fatal (previously succeeded with skipped=2023), and must write nothing."""
    fetcher = _append_rows(*[_BAD_WWV] * 2000)
    before = _db_fingerprint(db)
    with closing(db.connect()) as conn, pytest.raises(EibiError, match="malformed"):
        refresh(conn, now=datetime(2026, 7, 22, tzinfo=UTC), fetch_text=fetcher)
    assert _db_fingerprint(db) == before


def test_out_of_band_frequency_never_reaches_sqlite(db):
    """RA reproduction: WTWW 9930 mutated to -1 kHz previously raised a raw
    sqlite3.IntegrityError from the CHECK constraint. The rows now classify
    invalid and are skipped; the vanished channel hides via the normal merge."""
    text = "\r\n".join(
        ("-1" + line[4:]) if line.startswith("9930;") and "WTWW" in line else line
        for line in _sample_text().splitlines()
    ) + "\r\n"
    with closing(db.connect()) as conn:
        run = refresh(
            conn, now=datetime(2026, 7, 22, tzinfo=UTC), fetch_text=lambda _u: text
        )
        hidden_9930 = conn.execute(
            "SELECT c.hidden FROM channels c JOIN stations s ON s.id = c.station_id "
            "WHERE s.source_key = 'wtww' AND c.frequency_hz = 9930000"
        ).fetchone()[0]
    assert run.status == "success"  # controlled path, no raw sqlite error
    assert hidden_9930 == 1


def test_mass_out_of_band_frequencies_fail_controlled_and_write_nothing(db):
    """Poisoning every row's frequency fails through the plausibility gates as
    a controlled EibiError with zero writes — never a sqlite exception."""
    lines = _sample_text().splitlines()
    poisoned = [lines[0]] + [
        "-1;" + line.split(";", 1)[1] for line in lines[1:] if line.strip()
    ]
    text = "\r\n".join(poisoned) + "\r\n"
    before = _db_fingerprint(db)
    with closing(db.connect()) as conn, pytest.raises(EibiError):
        refresh(conn, now=datetime(2026, 7, 22, tzinfo=UTC), fetch_text=lambda _u: text)
    assert _db_fingerprint(db) == before


def test_mass_malformed_day_tokens_are_fatal(db):
    """RA regression: selector-matched rows with days='9' are invalid (not
    deliberate), so a flood of them trips the >20% gate and writes nothing."""
    bad = "5000;0000-2400;9;USA;WWV Colorado (m.ann.);-TS;USA;;1;;"
    before = _db_fingerprint(db)
    with closing(db.connect()) as conn, pytest.raises(EibiError, match="malformed"):
        refresh(
            conn,
            now=datetime(2026, 7, 22, tzinfo=UTC),
            fetch_text=_append_rows(*[bad] * 2000),
        )
    assert _db_fingerprint(db) == before


def test_unmatched_rows_are_not_candidates(db):
    """Rows excluded by alias/language/target never enter the denominator or
    the invalid count, so a flood of unmatched garbage cannot trip the gate."""
    staging = stage(
        parse_rows(_append_rows(*[_BAD_NOBODY] * 2000)("")),
        _load_selectors(),
        season_for(date(2026, 7, 22)),
    )
    baseline = stage(
        parse_rows(_sample_text()), _load_selectors(), season_for(date(2026, 7, 22))
    )
    assert staging.candidates == baseline.candidates
    assert staging.invalid == baseline.invalid
    with closing(db.connect()) as conn:
        run = refresh(
            conn,
            now=datetime(2026, 7, 22, tzinfo=UTC),
            fetch_text=_append_rows(*[_BAD_NOBODY] * 2000),
        )
    assert run.status == "success"


# -- zero writes on failure (byte/dump equality) ---------------------------


@pytest.mark.parametrize(
    "fetcher",
    [
        pytest.param(lambda _u: (_ for _ in ()).throw(EibiError("network down")), id="fetch"),
        pytest.param(lambda _u: "not a valid eibi file at all\n", id="parse"),
        pytest.param(
            lambda _u: _SAMPLE.read_text(encoding="latin-1").splitlines()[0]
            + "\n"
            + "10000;0000-2400;;USA;Nobody;-TS;USA;a;1;;\n" * 2000,
            id="plausibility",
        ),
    ],
)
def test_failed_refresh_writes_nothing(db, fetcher):
    before = _db_fingerprint(db)
    with closing(db.connect()) as conn, pytest.raises(EibiError):
        refresh(conn, now=datetime(2026, 7, 22, tzinfo=UTC), fetch_text=fetcher)
    assert _db_fingerprint(db) == before  # every table byte-identical, incl. sync_runs
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0] == 0
