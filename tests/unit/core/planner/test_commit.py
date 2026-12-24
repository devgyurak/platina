"""The order, the statements and the errors of a commit plan (#15, design 8.3, 10.7)."""

from operator import itemgetter

import pytest

from platina import CommitCycle, UsageError, chain, insert
from platina.core.snapshot.moves import step_scope
from tests.support.commits import (
    Case,
    Club,
    Hall,
    Member,
    Node,
    Place,
    Team,
    add_badges,
    date_the_first,
    drop,
    key,
    new,
    plan,
    rename,
    row,
    shifted_slots,
    shown,
    with_a_test_id,
)
from tests.support.usecases import untyped

# --------------------------------------------------------------------------- statements


def test_no_changes_need_no_statement():
    # when / then
    assert shown(plan()) == []


def test_rows_written_with_the_same_columns_are_one_statement():
    # given
    a, b, c = row(Node, 1), row(Node, 2), row(Node, 3)
    # when
    planned = plan(
        a.set(Node.note.to(5)),
        b.set(Node.note.add(1)),
        c.set(Node.note.to(6)),
        insert(new(lambda: Node(slot=1), 4)),
        insert(new(lambda: Node(slot=2), 5)),
    )
    # then
    assert shown(planned) == [
        "update nodes(note) (#1,5) (#3,6)",
        "update nodes(note+) (#2,1)",
        "insert nodes(id,parent_id,slot,note) (#4,None,1,0) (#5,None,2,0)",
    ]


def test_columns_are_written_in_the_order_of_the_table():
    # given
    a, b = row(Node, 1), row(Node, 2)
    # when
    planned = plan(a.set(Node.note.to(5), Node.slot.to(1)), b.set(Node.slot.to(2), Node.note.to(6)))
    # then
    assert shown(planned) == ["update nodes(slot,note) (#1,1,5) (#2,2,6)"]


def test_an_embedded_value_is_written_column_by_column():
    # given
    club, other = row(Club, 1), row(Club, 2)
    made = new(lambda: Club(place=Place(x=7, y=8)), 3)
    # when
    planned = plan(
        club.set(Club.place.to(Place(x=3, y=4))),
        other.set(Club.place.path(Place.y).add(1)),
        insert(made),
    )
    # then
    assert shown(planned) == [
        "update clubs(place_x,place_y) (#1,3,4)",
        "update clubs(place_y+) (#2,1)",
        "insert clubs(id,member_id,number,place_x,place_y) (#3,None,None,7,8)",
    ]


def test_a_new_root_starts_at_version_one_and_comes_before_its_children():
    # given
    team, member = new(lambda: Team(), 1), new(lambda: Member(), 2)
    # when
    planned = plan(insert(team, Team.members.add(member)))
    # then
    assert shown(planned) == [
        "insert teams(id,node_id,captain_id,club_id,version) (#1,None,None,None,1)",
        "insert members(id,team_id,node_id,buddy_id,code) (#2,#1,None,None,None)",
    ]


def test_a_child_write_increments_the_version_of_its_root():
    # given
    team, member = row(Team, 1), row(Member, 2, team_id=key(1))
    # when
    planned = plan(team.set(Team.members.update(member, Member.code.to(4))))
    # then
    assert shown(planned) == ["update teams() bump (#1)", "update members(code) (#2,4)"]


@pytest.mark.parametrize(
    ("write", "expected"),
    [
        (
            lambda team, _: team.set(Team.members.add(new(lambda: Member(), 3))),
            "insert members(id,team_id,node_id,buddy_id,code) (#3,#1,None,None,None)",
        ),
        (lambda team, member: team.set(Team.members.remove(member)), "delete members.id (#2)"),
    ],
    ids=["added", "removed"],
)
def test_a_child_that_joins_or_leaves_increments_the_version_of_its_root(write, expected):
    # given
    team, member = row(Team, 1), row(Member, 2, team_id=key(1))
    # when
    planned = plan(write(team, member))
    # then
    assert shown(planned) == ["update teams() bump (#1)", expected]


def test_new_rows_that_give_other_columns_are_statements_of_their_own():
    # given
    case = Case.stub(id=key(1), badges=[])
    # when: the second step gives one of the badges the column that the database fills
    with step_scope(), chain(case) as (c, case):
        c.run(add_badges, case)
        c.run(date_the_first, case)
    # then
    assert shown(plan(c.changes)) == [
        "insert badges(id,case_id,made_at) (#3,#1,2026-01-01 00:00:00+00:00)",
        "insert badges(id,case_id) (#4,#1)",
    ]


def test_a_child_write_of_a_root_without_a_version_writes_the_child_alone():
    # given
    club, hall = row(Club, 1), row(Hall, 2, club_id=key(1))
    # when
    planned = plan(club.set(Club.halls.update(hall, Hall.code.to(4))))
    # then
    assert shown(planned) == ["update halls(code) (#2,4)"]


# --------------------------------------------------------------------------- order


def test_a_row_is_inserted_before_what_points_to_it_and_deleted_after():
    # given
    old, leaf = row(Node, 1), row(Node, 2, parent_id=key(1))
    parent = new(lambda: Node(), 3)
    child = new(lambda: Node(parent_id=parent.id), 4)
    # when
    planned = plan(insert(child), insert(parent), old.delete(), leaf.delete())
    # then
    assert shown(planned) == [
        "insert nodes(id,parent_id,slot,note) (#3,None,None,0)",
        "insert nodes(id,parent_id,slot,note) (#4,#3,None,0)",
        "delete nodes.id (#2)",
        "delete nodes.id (#1)",
    ]


def test_a_key_is_set_after_its_row_is_inserted_and_cleared_before_it_is_deleted():
    # given: the profile edit of spike 0002, whose tables point at each other
    team = row(Team, 1, captain_id=key(2))
    old, made = row(Member, 2, team_id=key(1)), new(lambda: Member(), 3)
    # when
    planned = plan(
        team.set(Team.members.remove(old), Team.members.add(made), Team.captain_id.to(made.id))
    )
    # then
    assert shown(planned) == [
        "insert members(id,team_id,node_id,buddy_id,code) (#3,#1,None,None,None)",
        "update teams(captain_id) bump (#1,#3)",
        "delete members.id (#2)",
    ]


def test_a_unique_value_is_freed_before_it_is_taken():
    # given
    a, b, c = row(Node, 1, slot=1), row(Node, 2, slot=2), row(Node, 3, slot=3)
    # when
    planned = plan(
        insert(new(lambda: Node(slot=1), 4)),
        a.set(Node.slot.to(2)),
        b.set(Node.slot.to(3)),
        c.delete(),
    )
    # then
    assert shown(planned) == [
        "delete nodes.id (#3)",
        "update nodes(slot) (#2,3)",
        "update nodes(slot) (#1,2)",
        "insert nodes(id,parent_id,slot,note) (#4,None,1,0)",
    ]


def test_a_unique_value_of_a_deleted_row_is_taken_after_the_delete():
    # given
    made, old = new(lambda: Node(slot=1), 2), row(Node, 1, slot=1)
    # when
    planned = plan(insert(made), old.delete())
    # then
    assert shown(planned) == [
        "delete nodes.id (#1)",
        "insert nodes(id,parent_id,slot,note) (#2,None,1,0)",
    ]


def test_a_value_that_does_not_change_orders_nothing():
    # given
    a, b = row(Node, 1, slot=1, parent_id=key(9)), row(Node, 9)
    # when
    planned = plan(a.set(Node.slot.to(1), Node.parent_id.to(b.id)), b.set(Node.note.to(1)))
    # then
    assert shown(planned) == [
        "update nodes(parent_id,slot) (#1,#9,1)",
        "update nodes(note) (#9,1)",
    ]


# --------------------------------------------------------------------------- deletes of roots


def test_roots_are_deleted_with_what_they_own_in_one_statement():
    # when
    planned = plan(row(Club, 1).delete(), row(Club, 2).delete())
    # then
    assert shown(planned) == ["delete halls.club_id (#1,#2) + clubs.id (#1,#2)"]


def test_roots_whose_rows_may_point_at_each_other_are_deleted_together():
    # given: a hall may point at a member, and a team points at the club
    team, club = row(Team, 1, club_id=key(2)), row(Club, 2)
    # when
    planned = plan(club.delete(), team.delete())
    # then
    assert shown(planned) == [
        "delete halls.club_id (#2) + members.team_id (#1) + seats.team_id (#1) + clubs.id (#2)"
        " + teams.id (#1)"
    ]


def test_a_reference_to_a_row_that_a_deleted_root_may_own_is_cleared_first():
    # given
    team, club = row(Team, 1), row(Club, 2, member_id=key(7))
    # when
    planned = plan(team.delete(), club.set(Club.member_id.to(None)))
    # then
    assert shown(planned) == [
        "update clubs(member_id) (#2,None)",
        "delete members.team_id (#1) + seats.team_id (#1) + teams.id (#1)",
    ]


def test_a_row_that_unloaded_children_may_point_to_is_deleted_after_their_root():
    # given
    node, team = row(Node, 1), row(Team, 2)
    # when
    planned = plan(node.delete(), team.delete())
    # then
    assert shown(planned) == [
        "delete members.team_id (#2) + seats.team_id (#2) + teams.id (#2)",
        "delete nodes.id (#1)",
    ]


def test_a_unique_value_that_unloaded_children_may_hold_is_taken_after_their_root_is_deleted():
    # given
    gone, kept = row(Club, 1), row(Club, 2)
    hall = new(lambda: Hall(code=4), 3)
    # when
    planned = plan(kept.set(Club.halls.add(hall)), gone.delete())
    # then
    assert shown(planned) == [
        "delete halls.club_id (#1) + clubs.id (#1)",
        "insert halls(id,club_id,member_id,code) (#3,#2,None,4)",
    ]


def test_a_child_of_another_root_does_not_wait_for_a_deleted_root():
    # given: member 7 belongs to team 5, so clearing the reference to it is free
    team, other = row(Team, 1), row(Team, 5)
    member, club = row(Member, 7, team_id=key(5)), row(Club, 2, member_id=key(7))
    # when
    planned = plan(
        team.delete(),
        other.set(Team.members.update(member, Member.code.to(1))),
        club.set(Club.member_id.to(None)),
    )
    # then
    assert shown(planned)[0] == "delete members.team_id (#1) + seats.team_id (#1) + teams.id (#1)"


def test_a_child_written_before_its_root_is_deleted_in_a_later_step_is_not_planned():
    # given
    team, member = row(Team, 1), row(Member, 2, team_id=key(1))
    # when
    with step_scope(), chain(team, member) as (c, team, member):
        c.run(rename, team, member)
        c.run(drop, team)
    # then
    assert shown(plan(c.changes)) == [
        "delete members.team_id (#1) + seats.team_id (#1) + teams.id (#1)"
    ]


def test_a_unique_value_that_a_written_row_frees_does_not_wait_for_a_deleted_root():
    # given: hall 3 holds code 4, so no hall of the deleted club can
    kept, gone = row(Club, 1), row(Club, 2)
    old, made = row(Hall, 3, club_id=key(1), code=4), new(lambda: Hall(code=4), 5)
    # when
    planned = plan(
        kept.set(Club.halls.update(old, Hall.code.to(None)), Club.halls.add(made)), gone.delete()
    )
    # then
    assert shown(planned) == [
        "update halls(code) (#3,None)",
        "insert halls(id,club_id,member_id,code) (#5,#1,None,4)",
        "delete halls.club_id (#2) + clubs.id (#2)",
    ]


@pytest.mark.parametrize(
    ("write", "expected"),
    [
        (
            lambda: row(Club, 1).set(
                Club.halls.update(row(Hall, 3, club_id=key(1), code=4), Hall.member_id.to(None))
            ),
            "update halls(member_id) (#3,None)",
        ),
        (
            lambda: row(Club, 1, number=4).set(Club.member_id.to(None)),
            "update clubs(member_id) (#1,None)",
        ),
    ],
    ids=["of-a-child", "of-a-root"],
)
def test_a_unique_value_that_stays_does_not_wait_for_a_deleted_root(write, expected):
    # when
    planned = plan(write(), row(Club, 2, number=5).delete())
    # then
    assert shown(planned) == [expected, "delete halls.club_id (#2) + clubs.id (#2)"]


def test_a_reference_that_stays_does_not_hold_back_the_delete_of_a_root():
    # given: the club points at member 7, which no operation names
    team, club = row(Team, 1), row(Club, 2, member_id=key(7))
    # when
    planned = plan(team.delete(), club.set(Club.number.to(3)))
    # then
    assert shown(planned) == [
        "delete members.team_id (#1) + seats.team_id (#1) + teams.id (#1)",
        "update clubs(number) (#2,3)",
    ]


def test_two_deleted_roots_are_apart_when_a_write_lies_between_them():
    # given: the new club takes the number of club 1, and the team moves from club 2 to it
    team, made = row(Team, 9, club_id=key(2)), new(lambda: Club(number=1, place=Place(x=0, y=0)), 3)
    # when
    planned = plan(
        row(Club, 1, number=1).delete(),
        row(Club, 2).delete(),
        insert(made),
        team.set(Team.club_id.to(made.id)),
    )
    # then
    assert shown(planned) == [
        "delete halls.club_id (#1) + clubs.id (#1)",
        "insert clubs(id,member_id,number,place_x,place_y) (#3,None,1,0,0)",
        "update teams(club_id) bump (#9,#3)",
        "delete halls.club_id (#2) + clubs.id (#2)",
    ]


# --------------------------------------------------------------------------- refused


def test_two_new_rows_that_point_at_each_other_are_a_cycle():
    # given
    first = new(lambda: Node(parent_id=row(Node, 2).id), 1)
    second = new(lambda: Node(parent_id=row(Node, 1).id), 2)
    # when / then
    with pytest.raises(CommitCycle, match=r"foreign key Node\.parent_id"):
        plan(insert(first), insert(second))


def test_two_rows_that_swap_a_unique_value_are_a_cycle_that_names_them():
    # given
    a, b = row(Node, 1, slot=1), row(Node, 2, slot=2)
    # when
    with pytest.raises(CommitCycle) as raised:
        plan(a.set(Node.slot.to(2)), b.set(Node.slot.to(1)))
    # then
    message = str(raised.value)
    assert f"Waits: update Node {key(2)} for update Node {key(1)}  (unique Node.slot)" in message
    assert f"Waits: update Node {key(1)} for update Node {key(2)}  (unique Node.slot)" in message
    assert "DEFERRABLE INITIALLY DEFERRED" in message
    assert raised.value.entity is Node


def test_a_cycle_names_only_the_rows_on_it():
    # given
    a, b, c = row(Node, 1, slot=1), row(Node, 2, slot=2), row(Node, 3, slot=3)
    # when
    with pytest.raises(CommitCycle) as raised:
        plan(c.set(Node.slot.to(None)), a.set(Node.slot.to(2)), b.set(Node.slot.to(1)))
    # then
    assert len(raised.value.details) == 2


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 1, 0)], ids=["first", "last"])
def test_a_cycle_through_rows_that_are_not_loaded_names_the_deleted_root(order):
    # given: the captain may be one of the deleted team's members, and so may the holder of code 4
    gone, kept, captained = row(Team, 1), row(Team, 5), row(Team, 6, captain_id=key(7))
    made = new(lambda: Member(code=4), 8)
    writes = (
        gone.delete(),
        kept.set(Team.members.add(made)),
        captained.set(Team.captain_id.to(made.id)),
    )
    # when
    with pytest.raises(CommitCycle) as raised:
        plan(*itemgetter(*order)(writes))
    # then
    message = str(raised.value)
    maybe = "; possible: the rows that a deleted root owns are not loaded)"
    assert f"insert Member {key(8)} for delete Team {key(1)}  (unique Member.code{maybe}" in message
    assert (
        f"delete Team {key(1)} for update Team {key(6)}  (foreign key Team.captain_id{maybe}"
        in message
    )
    assert f"update Team {key(6)} for insert Member {key(8)}  (foreign key Team.captain_id)" in (
        message
    )


@pytest.mark.parametrize(
    "write",
    [
        lambda: Node.stub(note=1, slot=None).set(Node.note.to(2)),
        lambda: Node.stub(parent_id=None).delete(),
        lambda: insert(with_a_test_id(Node)),
    ],
    ids=["set", "delete", "insert"],
)
def test_a_test_id_does_not_reach_a_commit(write):
    # when / then
    with pytest.raises(UsageError, match=r"a test-only ID reached a commit: Node\.id"):
        plan(write())


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("note", 1.9, "Node.note takes a value of type int, not float"),
        ("note", "12", "Node.note takes a value of type int, not str"),
        ("note", True, "Node.note takes a value of type int, not bool"),
        ("parent_id", "x", "Node.parent_id takes a value of type UUID, not str"),
        ("parent_id", Node.stub().id, "a test-only ID reached a commit: Node.parent_id"),
    ],
)
def test_a_value_of_another_type_does_not_reach_a_commit(field, value, message):
    # given: the constructor takes any value at run time
    made = new(lambda: untyped(Node)(**{field: value}), 1)
    # when
    with pytest.raises(UsageError) as raised:
        plan(insert(made))
    # then
    assert message in str(raised.value)
    assert (raised.value.entity, raised.value.field) == (Node, field)


@pytest.mark.parametrize("write", ["insert", "set"])
def test_a_wrong_part_of_a_value_is_named_by_its_path(write):
    # given
    wrong = Place(x=1, y=untyped("2"))
    changes = {
        "insert": lambda: insert(new(lambda: Club(place=wrong), 1)),
        "set": lambda: row(Club, 1).set(Club.place.to(wrong)),
    }[write]
    # when
    with pytest.raises(UsageError, match=r"Club\.place\.y takes a value of type int") as raised:
        plan(changes())
    # then
    assert raised.value.field == "place.y"


@pytest.mark.parametrize("wrong", [5, None, Node.stub()])
def test_something_else_than_the_embedded_value_is_refused(wrong):
    # given
    made = new(lambda: Club(place=untyped(wrong)), 1)
    # when
    with pytest.raises(UsageError, match=r"Club\.place takes a value of type Place, not") as raised:
        plan(insert(made))
    # then
    assert raised.value.field == "place"


def test_a_missing_value_is_left_to_the_database():
    # given
    made = new(lambda: Node(note=untyped(None)), 1)
    # when / then
    assert shown(plan(insert(made))) == ["insert nodes(id,parent_id,slot,note) (#1,None,None,None)"]


def test_a_test_id_in_a_foreign_key_does_not_reach_a_commit():
    # given
    stub, node = Node.stub(), row(Node, 1)
    # when / then
    with pytest.raises(UsageError, match=r"a test-only ID reached a commit: Node\.parent_id"):
        plan(node.set(Node.parent_id.to(stub.id)))


def test_a_long_chain_of_rows_is_ordered():
    # given
    count = 1200
    rows = shifted_slots(count)
    # when
    planned = plan(*rows)
    # then
    assert len(planned.statements) == count
