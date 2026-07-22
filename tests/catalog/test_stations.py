from swler.catalog.repositories import StationRepository


def test_create_and_get(conn):
    repo = StationRepository(conn)
    station = repo.create("WWV", "user", country="USA", notes="hi")
    got = repo.get(station.id)
    assert got == station
    assert got.notes == "hi"
    assert got.country == "USA"
    assert got.detached is False
    assert got.hidden is False


def test_list_excludes_hidden(conn):
    repo = StationRepository(conn)
    repo.create("A", "eibi", source_key="a")
    hidden = repo.create("B", "eibi", source_key="b")
    repo.set_hidden(hidden.id, True)
    assert [s.name for s in repo.list_all()] == ["A"]
    assert len(repo.list_all(include_hidden=True)) == 2


def test_get_by_source_key(conn):
    repo = StationRepository(conn)
    station = repo.create("Radio", "eibi", source_key="k")
    assert repo.get_by_source_key("eibi", "k") == station
    assert repo.get_by_source_key("eibi", "missing") is None


def test_rename_detaches_source_station(conn):
    repo = StationRepository(conn)
    station = repo.create("Old", "eibi", source_key="k")
    repo.rename(station.id, "New")
    assert repo.get(station.id).detached is True


def test_rename_user_station_does_not_detach(conn):
    repo = StationRepository(conn)
    station = repo.create("Mine", "user")
    repo.rename(station.id, "Mine 2")
    assert repo.get(station.id).detached is False


def test_delete_custom_hard_deletes(conn):
    repo = StationRepository(conn)
    station = repo.create("Mine", "user")
    assert repo.delete(station.id) is True
    assert repo.get(station.id) is None


def test_set_country_detaches_source_station(conn):
    repo = StationRepository(conn)
    source = repo.create("Src", "eibi", source_key="k", country="A")
    repo.set_country(source.id, "B")
    got = repo.get(source.id)
    assert got.country == "B"
    assert got.detached is True


def test_set_country_does_not_detach_custom(conn):
    repo = StationRepository(conn)
    custom = repo.create("Mine", "user", country="A")
    repo.set_country(custom.id, "B")
    assert repo.get(custom.id).detached is False


def test_update_source_fields_noop_for_custom_station(conn):
    repo = StationRepository(conn)
    station = repo.create("Mine", "user")
    applied = repo.update_source_fields(
        station.id, name="Overwritten", country=None, source_url=None
    )
    assert applied is False
    assert repo.get(station.id).name == "Mine"


def test_delete_source_hides(conn):
    repo = StationRepository(conn)
    station = repo.create("Src", "eibi", source_key="k")
    assert repo.delete(station.id) is False
    got = repo.get(station.id)
    assert got is not None
    assert got.hidden is True
