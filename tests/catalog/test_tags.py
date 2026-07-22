from swler.catalog.repositories import StationRepository, TagRepository


def test_get_or_create_is_idempotent(conn):
    repo = TagRepository(conn)
    first = repo.get_or_create("Music")
    second = repo.get_or_create("Music")
    assert first.id == second.id
    assert len(repo.list_all()) == 1


def test_dedup_and_user_tag_survives_source_removal(conn):
    stations = StationRepository(conn)
    tags = TagRepository(conn)
    station = stations.create("S", "eibi", source_key="s")
    music = tags.get_or_create("Music")
    tags.add_association(station.id, music.id, "user")
    tags.add_association(station.id, music.id, "eibi")

    assert len(tags.associations_for_station(station.id)) == 2
    assert tags.tag_ids_for_station(station.id) == [music.id]
    assert [t.name for t in tags.tags_for_station(station.id)] == ["Music"]

    tags.remove_source_associations(station.id, "eibi")
    assert tags.tag_ids_for_station(station.id) == [music.id]
    assert [a.source for a in tags.associations_for_station(station.id)] == ["user"]
