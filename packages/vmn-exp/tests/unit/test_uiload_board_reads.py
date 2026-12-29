"""Which list reads the UI load harness's filter check takes for the runs
board's own (uiload/browser.py): the board also prefetches the other views'
first pages, about when the check types its filter."""
from uiload.browser import board_read

LISTS = "/api/v1/workspaces/ws/apps/app/experiments"
URL = f"http://127.0.0.1:8265{LISTS}"


def test_the_boards_own_read_gives_its_parameters():
    assert board_read(f"{URL}?sort=idx&status=failed", LISTS) == {"sort": ["idx"], "status": ["failed"]}


def test_a_prefetch_of_another_view_is_not_the_boards_read():
    assert board_read(f"{URL}?sort=idx&top=singles", LISTS) is None


def test_another_route_is_not_the_boards_read():
    assert board_read(f"{URL}/facets?sort=idx", LISTS) is None
